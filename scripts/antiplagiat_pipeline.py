#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Антиплагиат.ру / Антиплагиат.ВУЗ (2026) — детерминированный пайплайн-гейт v3.0
для научных статей в авторском стиле д.э.н., проф. Г. А. Щербакова.

Проверяет 4 контура Антиплагиат.ру:
  1. Безопасность документа (отсутствие подмен символов, невидимых знаков, бот-тегов).
  2. Точные и лемматизированные заимствования:
     - surface 5/6-граммы против корпуса Р1-Р10 и досье;
     - lemma 5/6-граммы без стоп-слов (pymorphy3 с graceful fallback на regex).
  3. Модуль поиска перефразирований (абзацная схожесть surface 3/4-грамм и lemma 3-грамм
     против досье/корпуса + вывод топ-3 совпадающих лемма-фрагментов).
  4. Детектор ИИ «Сгенерированный текст» (симметрия зачинов, скользящие окна 200 слов,
     Outline-тест, запрет не-X-а-Y и публицистических LLM-калек при сохранении
     подлинных академических скреп Г. А. Щербакова).

Использование:
    python3 scripts/antiplagiat_pipeline.py article/article_shcherbakov_final.md \
        --corpus corpus/shcherbakov_corpus_336p.docx \
        --dossiers dossiers/fact_dossier.md dossiers/theory_dossier.md \
        --baseline article/article_pre_humanize_backup.md \
        --show-outline --json-out /tmp/gate_report.json
"""
import argparse
import functools
import json
import math
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import pymorphy3
    _MORPH = pymorphy3.MorphAnalyzer()
except ImportError:
    _MORPH = None

# Русские служебные стоп-слова (предлоги, союзы, частицы, местоимения-связки)
RU_STOPWORDS = frozenset({
    "и", "в", "во", "не", "что", "он", "на", "я", "с", "со", "как", "а", "то",
    "все", "она", "так", "его", "но", "да", "ты", "к", "у", "же", "вы", "за",
    "бы", "по", "только", "ее", "мне", "было", "вот", "от", "о", "об", "обо",
    "из", "или", "ни", "быть", "был", "была", "были", "до", "для", "при",
    "без", "под", "над", "про", "через", "между", "перед", "после", "если",
    "чтобы", "чтоб", "хотя", "пока", "лишь", "даже", "уже", "еще", "либо",
    "тоже", "также", "где", "когда", "чем", "как", "либо", "их", "им", "ими",
    "них", "ним", "ней", "него", "нее", "этом", "этот", "эта", "это", "эти",
    "этих", "этим", "этой", "этого", "того", "том", "тот", "та", "те", "тех",
    "тем", "той", "которые", "который", "которая", "которое", "которых",
    "которого", "которой", "которым", "ли", "же", "ведь", "ибо", "раз",
    "г", "гг", "т", "д", "п", "др", "пр", "ст", "см", "с",
})

AI_ARTIFACTS = [
    ("oaicite", re.compile(r":contentReference\[oaicite:\d+\]|oai_citation:\d+‡|\boaicite:\d+")),
    ("turn-tag", re.compile(r"\bturn\d+(?:search|file|fetch|image|news|video|ref)\d+|citeturn")),
    ("utm-bot", re.compile(r"utm_source=(?:chatgpt|copilot)\.com|referrer=grok\.com")),
    ("gemini-cite", re.compile(r"vertexaisearch\S*grounding-api-redirect|\[cite_start\]|\[cite:\s*\d+|\[span_\d+\]")),
    ("zero-width", re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")),
    ("think-tag", re.compile(r"</?think>")),
]

# Жёсткие запреты (вне прямых цитат): LLM-паттерны и мёртвые клише.
# Фирменные академические анафоры Щербакова (данн*/указанн*/подобн*) НЕ банятся,
# так как на калибровке в корпусе они дают Human 100%.
STRICT_PATTERNS = [
    ("not-X-but-Y (ru)", re.compile(
        r"[Нн]е только\b[^.!?\n]{1,80}?\b(?:но|а)\s+\S|"
        r"[Нн]е просто (?!так\b)[^.!?\n]{1,80}?(?:,\s*(?:а|но)\s+\S|(?:,|--?|—|–)\s*это\s+\S)|"
        r"[Рр]ечь ид[её]т не только|"
        r"\bне [^,.;:!?\n]{2,40}, а \b"
    )),
    ("math-in-prose", re.compile(r"(?:[≈≥≤≠±⇒←→]|\s[=&+]\s|\d\+(?!\d)|\bvs\.?\b)")),
    ("choppy-drama", re.compile(r"(?:Без|Ноль) [^.!?\n]{1,35}[.!] (?:Без|Ноль) ")),
    ("banned-llm-cliche", re.compile(
        r"\b(?:следует отметить|таким образом|в рамках|необходимо подчеркнуть|"
        r"важно понимать|в заключение|подводя итог|резюмируя|"
        r"явля(?:ется|ются|лся|лась|лось|лись|ться)|"
        r"осуществл(?:ять|яет|яют|яется|яются|ение|ения))\b", re.I
    )),
]

# Мягкие маркеры LLM-словаря и англоязычных калек (исключены подлинные скрепы Щербакова:
# «в свою очередь», «вместе с тем», «тем не менее», «указанным соображением»).
SOFT_AI_WORDS = [
    "представляет собой", "выступает в роли", "служит основой", "знаменует собой",
    "ключев", "важнейш", "знаменует", "демонстрир", "способств", "подчеркива", "подчёркива",
    "свидетельств", "неуклонно", "по мнению экспертов", "аналитики отмечают",
    "важно отметить", "следует подчеркнуть", "необходимо учитывать", "стоит обратить внимание",
    "в современном мире", "на сегодняшний день", "в настоящее время", "как известно",
    "по сути", "если копнуть глубже", "глубинная проблема", "в конечном счете", "в конечном счёте",
    "кроме того", "более того", "в этой связи", "неудивительно", "показательн",
    "закрывает разрыв", "вошли в орбиту", "оставлена за скобками",
]

# Симметричные перечислительные зачины абзацев (сильный маркер детектора ИИ Антиплагиат.ру)
ENUM_OPENER_GROUPS = [
    ("ordinal-group", [
        re.compile(r"^Перв(?:ую|ая|ый|ое)\b"),
        re.compile(r"^Втор(?:ую|ая|ой|ое)\b"),
        re.compile(r"^Треть(?:ю|я|ий|е)\b"),
    ]),
    ("adverb-enum", [
        re.compile(r"^Во-первых\b"),
        re.compile(r"^Во-вторых\b"),
        re.compile(r"^В-третьих\b"),
    ]),
    ("one-hand", [
        re.compile(r"^С одной стороны\b"),
        re.compile(r"^С другой стороны\b"),
    ]),
]

HOMOGLYPH_MIX = re.compile(r"(?:[А-Яа-яЁё]+[A-Za-z]+[А-Яа-яЁё]*|[A-Za-z]+[А-Яа-яЁё]+)")
KNOWN_MIXED_TERMS = frozenset({"mBridge", "eNaira"})


def read_docx_text(path: Path, max_uncompressed_bytes: int = 50 * 1024 * 1024) -> str:
    with zipfile.ZipFile(path) as z:
        total_size = sum(info.file_size for info in z.infolist())
        if total_size > max_uncompressed_bytes:
            raise ValueError(f"DOCX exceeds safe uncompressed limit ({total_size} bytes): {path}")
        xml_bytes = z.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    paras = []
    for p in root.iter():
        if not p.tag.endswith("}p"):
            continue
        parts = []
        for el in p.iter():
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "t" and el.text:
                parts.append(el.text)
            elif tag == "tab":
                parts.append("\t")
            elif tag in ("br", "cr"):
                parts.append("\n")
        line = "".join(parts).strip()
        if line:
            paras.append(line)
    return "\n\n".join(paras)


def tokenize(text: str):
    return re.findall(r"[а-яёa-z0-9]+", text.lower().replace("ё", "е"))


@functools.lru_cache(maxsize=65536)
def lemmatize_word(word: str) -> str:
    if _MORPH is None or not re.fullmatch(r"[а-я]+", word):
        return word
    return _MORPH.parse(word)[0].normal_form.replace("ё", "е")


def lemmatize_tokens(tokens, drop_stopwords: bool = True, use_lemma: bool = True):
    out = []
    for tok in tokens:
        if drop_stopwords and tok in RU_STOPWORDS:
            continue
        if len(tok) <= 1 and not tok.isdigit():
            continue
        lw = lemmatize_word(tok) if (use_lemma and _MORPH is not None) else tok
        if drop_stopwords and lw in RU_STOPWORDS:
            continue
        out.append(lw)
    return out


def ngrams_set(tokens, n: int):
    return {tuple(tokens[i:i + n]) for i in range(max(0, len(tokens) - n + 1))}


def unordered_lemma_windows(lemmas, window: int = 6):
    """Модель опции «Искать с учётом редактирования» (перестановка слов в окне лемм)."""
    out = set()
    for i in range(max(0, len(lemmas) - window + 1)):
        fs = frozenset(lemmas[i:i + window])
        if len(fs) == window:
            out.add(fs)
    return out


def split_body_and_bib(md: str):
    m = re.search(r"^##\s+Список (?:источников|литературы|использованных источников)\b", md, re.M)
    if not m:
        return md, ""
    return md[:m.start()], md[m.start():]


def extract_prose_paragraphs(body: str):
    out = []
    for idx, line in enumerate(body.splitlines(), 1):
        s = line.strip()
        if (
            not s
            or s.startswith("#")
            or s.startswith("|")
            or s.startswith("---")
            or s.startswith("**Таблица")
            or s.startswith("*Источник")
            or s.startswith("Ключевые слова")
            or s.startswith("Keywords:")
            or s.startswith("УДК ")
            or s.startswith("DOI:")
        ):
            continue
        out.append((idx, s))
    return out


def split_sentences(text: str):
    prot = re.sub(r"\b(г|гг|млрд|млн|тыс|долл|руб|т|н|п|др|пр|ст|в|вв|б|окт|сент|е|ок)\.", r"\1<D>", text)
    prot = re.sub(r"\b([А-ЯЁA-Z])\.", r"\1<D>", prot)
    prot = re.sub(r"(\d+)\.(\d+)", r"\1<D>\2", prot).replace("...", "<E>")
    return [
        s.strip().replace("<D>", ".").replace("<E>", "...")
        for s in re.split(r"(?<=[.!?])\s+", prot)
        if len(s.strip()) > 3
    ]


def first_sentence(para: str) -> str:
    sents = split_sentences(para)
    return sents[0] if sents else para


def normalize_num(token: str) -> str:
    return token.replace("–", "-").replace("—", "-")


def run_gate(
    article_path: Path,
    corpus_path: Path = None,
    dossier_paths=None,
    baseline_path: Path = None,
    show_outline: bool = False,
    use_lemma: bool = True,
    strict_lemma: bool = False,
    quiet: bool = False,
):
    dossier_paths = dossier_paths or []
    lemma_active = bool(use_lemma and _MORPH is not None)
    log_lines = []

    def log(msg: str = ""):
        log_lines.append(msg)
        if not quiet:
            print(msg)

    md = article_path.read_text(encoding="utf-8")
    body, bib = split_body_and_bib(md)
    paras = extract_prose_paragraphs(body)
    body_no_quotes = re.sub(r"«[^»]+»", " ", body)

    # Исключаем таблицы, заголовки и подписи из лемма-шингла (как структурный парсер Антиплагиата)
    prose_no_quotes = "\n".join(re.sub(r"«[^»]+»", " ", p) for _, p in paras)

    log("=" * 76)
    log(f"ANTIPLAGIAT.RU / VUZ + SHCHERBAKOV GATE v3.1: {article_path.name}")
    log(f"Morphology mode: {'pymorphy3 (lemmatization ON)' if lemma_active else 'FALLBACK (surface only — install pymorphy3)'}")
    log("=" * 76)

    if use_lemma and _MORPH is None:
        log("  WARN: pymorphy3 не установлен — запущен fallback без лемматизации.")

    errors = 0
    report = {
        "version": "3.1",
        "article": str(article_path),
        "lemma_active": lemma_active,
        "errors": 0,
        "warnings": 0,
        "result": "PASS",
        "safety": {"artifacts": [], "homoglyphs": []},
        "strict_violations": [],
        "soft_ai_words": {},
        "shcherbakov_anaphors_1k": 0.0,
        "rhythm": {},
        "citations": {},
        "numbers_diff": {},
        "shingles": [],
        "paraphrase_risks": [],
        "symmetry_violations": [],
        "monotone_windows": [],
        "official_heuristics": {},
    }

    # 1. Unicode / Suspicious document check
    log("\n[1] UNICODE & ARTIFACT SAFETY (Антиплагиат.ру «Подозрительный документ»)")
    for name, pat in AI_ARTIFACTS:
        hits = pat.findall(md)
        if hits:
            log(f"  ERROR artifact [{name}]: {len(hits)}")
            report["safety"]["artifacts"].append({"type": name, "count": len(hits)})
            errors += len(hits)
    mixed = [m.group(0) for m in HOMOGLYPH_MIX.finditer(body) if m.group(0) not in KNOWN_MIXED_TERMS]
    if mixed:
        log(f"  ERROR mixed cyrillic/latin words: {mixed[:10]}")
        report["safety"]["homoglyphs"] = mixed[:20]
        errors += len(mixed)
    else:
        log("  OK: 0 bot artifacts, 0 zero-width chars, 0 mixed-script homoglyphs.")

    # 2. Strict AI patterns (outside direct quotes)
    log("\n[2] STRICT AI & CLICHE CHECK (outside direct quotes)")
    strict_hits = 0
    for ln, p in paras:
        clean_p = re.sub(r"«[^»]+»", " ", p)
        for name, pat in STRICT_PATTERNS:
            for m in pat.finditer(clean_p):
                log(f"  ERROR L{ln} [{name}]: ...{m.group(0)}...")
                report["strict_violations"].append({"line": ln, "rule": name, "match": m.group(0)})
                strict_hits += 1
                errors += 1
    if strict_hits == 0:
        log("  OK: 0 strict AI/cliche violations.")

    # 3. Soft AI vocabulary & Shcherbakov academic signature
    log("\n[3] SOFT AI VOCABULARY & SHCHERBAKOV ACADEMIC MARKERS")
    soft_counts = {}
    low_nq = " ".join(re.sub(r"«[^»]+»", " ", p) for _, p in paras).lower()
    for w in SOFT_AI_WORDS:
        c = len(re.findall(w, low_nq))
        if c:
            soft_counts[w] = c
    shch_anaphors = len(re.findall(r"\b(?:данн\w+|указанн\w+|подобн\w+)\b", low_nq))
    body_w_count = max(1, len(tokenize(body)))
    anaph_1k = 1000 * shch_anaphors / body_w_count
    em_dashes = sum(p.count("—") for _, p in paras)
    hr_count = sum(1 for l in body.splitlines() if l.strip() == "---")
    bold_prose = sum(len(re.findall(r"\*\*[^*]+\*\*", p)) for _, p in paras)
    report["soft_ai_words"] = soft_counts
    report["shcherbakov_anaphors_1k"] = round(anaph_1k, 2)
    log(f"  Em-dashes (—): {em_dashes} | HR (---): {hr_count} | Bold in prose: {bold_prose}")
    log(f"  Shcherbakov anaphors (данн*/указанн*/подобн*): {shch_anaphors} ({anaph_1k:.2f}/1k; target 5-10/1k)")
    log(f"  Soft AI word hits: {soft_counts if soft_counts else 'NONE'}")

    # 4. Rhythm & Burstiness
    log("\n[4] RHYTHM, BURSTINESS & OUTLINE")
    p_lens = [len(tokenize(p)) for _, p in paras]
    p_mean = sum(p_lens) / max(1, len(p_lens))
    p_std = math.sqrt(sum((x - p_mean) ** 2 for x in p_lens) / max(1, len(p_lens)))
    p_min = min(p_lens) if p_lens else 0
    p_max = max(p_lens) if p_lens else 0
    log(f"  Paragraphs: {len(p_lens)} | Min: {p_min}w | Max: {p_max}w | Mean: {p_mean:.1f}w | StdDev: {p_std:.1f}w")

    all_prose = " ".join(p for _, p in paras)
    sents = split_sentences(all_prose)
    s_lens = [len(tokenize(s)) for s in sents]
    s_mean = sum(s_lens) / max(1, len(s_lens))
    s_std = math.sqrt(sum((x - s_mean) ** 2 for x in s_lens) / max(1, len(s_lens)))
    s_min = min(s_lens) if s_lens else 0
    s_max = max(s_lens) if s_lens else 0
    short_s = sum(1 for x in s_lens if x <= 12)
    long_s = sum(1 for x in s_lens if x >= 24)
    n_sents = max(1, len(s_lens))
    log(f"  Sentences: {len(s_lens)} | Min: {s_min}w | Max: {s_max}w | Mean: {s_mean:.1f}w | StdDev: {s_std:.1f}w")
    log(f"  Short (<=12w): {short_s} ({100*short_s/n_sents:.1f}%) | Long (>=24w): {long_s} ({100*long_s/n_sents:.1f}%)")
    report["rhythm"] = {
        "paragraphs": len(p_lens), "p_mean": round(p_mean, 1), "p_std": round(p_std, 1),
        "sentences": len(s_lens), "s_mean": round(s_mean, 1), "s_std": round(s_std, 1),
        "short_pct": round(100 * short_s / n_sents, 1), "long_pct": round(100 * long_s / n_sents, 1),
    }

    if show_outline:
        log("\n  --- OUTLINE TEST (first sentence of each paragraph) ---")
        for ln, p in paras:
            log(f"  L{ln:3d}: {first_sentence(p)}")

    # 5. Citations & direct quote share
    log("\n[5] CITATIONS & DIRECT QUOTE SHARE (норма вузов <=15-20%)")
    seen_cites = []
    for m in re.finditer(r"\[([\d;\s]+)\]", body):
        for n in re.findall(r"\d+", m.group(1)):
            ni = int(n)
            if ni not in seen_cites:
                seen_cites.append(ni)
    bib_nums = [int(m.group(1)) for m in re.finditer(r"^(\d+)\.\s+", bib, re.M)]
    ok_order = (seen_cites == list(range(1, len(bib_nums) + 1))) if (seen_cites or bib_nums) else True
    log(f"  Cited: {len(seen_cites)} | Bib entries: {len(bib_nums)} | Strict 1..N order: {ok_order}")
    if not ok_order:
        log(f"  ERROR citation order mismatch: {seen_cites}")
        errors += 1

    dquotes = [m.group(0) for m in re.finditer(r"«[^»]{20,}»", body)]
    dq_words = sum(len(tokenize(q)) for q in dquotes)
    dq_pct = 100 * dq_words / body_w_count
    log(f"  Direct quotes (>=20 chars): {len(dquotes)} ({dq_words} words = {dq_pct:.2f}% of body)")
    report["citations"] = {
        "cited": len(seen_cites), "bib_entries": len(bib_nums),
        "strict_order": ok_order, "direct_quotes": len(dquotes), "quote_pct": round(dq_pct, 2),
    }

    # 6. Baseline numbers diff (normalized dashes so 2020–2026 == 2020-2026)
    if baseline_path and baseline_path.exists():
        log("\n[6] FACTUAL NUMBERS DIFF VS BASELINE (dash-normalized)")
        old_body, _ = split_body_and_bib(baseline_path.read_text(encoding="utf-8"))
        n_old = {normalize_num(x) for x in re.findall(r"\b\d+(?:[.,–-]\d+)?\b", old_body)}
        n_new = {normalize_num(x) for x in re.findall(r"\b\d+(?:[.,–-]\d+)?\b", body)}
        miss = set()
        for num in (n_old - n_new):
            if "-" in num and all(p in n_new for p in num.split("-")):
                continue
            miss.add(num)
        extra = n_new - n_old
        log(f"  Missing numbers: {sorted(miss) if miss else 'NONE'} | Added numbers: {sorted(extra) if extra else 'NONE'}")
        report["numbers_diff"] = {"missing": sorted(miss), "added": sorted(extra)}
        if miss:
            errors += len(miss)

    # 7. Exact (surface) + Lemma shingle overlap
    body_nq_toks = tokenize(body_no_quotes)
    prose_nq_lemmas = lemmatize_tokens(tokenize(prose_no_quotes), drop_stopwords=True, use_lemma=lemma_active)

    log("\n[7] TWO-LAYER SHINGLE OVERLAP (surface + леммы без стоп-слов + учёт перестановок)")
    ref_indexes = []

    def index_reference(label: str, raw_text: str):
        toks = tokenize(raw_text)
        lemmas = lemmatize_tokens(toks, drop_stopwords=True, use_lemma=lemma_active)
        ref_indexes.append((
            label,
            ngrams_set(toks, 3),
            ngrams_set(toks, 4),
            ngrams_set(toks, 5),
            ngrams_set(toks, 6),
            ngrams_set(lemmas, 3),
            ngrams_set(lemmas, 5),
            ngrams_set(lemmas, 6),
            unordered_lemma_windows(lemmas, 6) if lemma_active else set(),
        ))

    if corpus_path:
        if corpus_path.exists():
            c_text = read_docx_text(corpus_path) if corpus_path.suffix.lower() == ".docx" else corpus_path.read_text(encoding="utf-8")
            index_reference("CORPUS", c_text)
        else:
            log(f"  WARN: corpus file not found: {corpus_path}")
            report["warnings"] += 1

    for d in dossier_paths:
        if d.exists():
            index_reference(d.name, d.read_text(encoding="utf-8"))
        else:
            log(f"  WARN: dossier file not found: {d}")
            report["warnings"] += 1

    body_s5 = ngrams_set(body_nq_toks, 5)
    body_s6 = ngrams_set(body_nq_toks, 6)
    body_l5 = ngrams_set(prose_nq_lemmas, 5)
    body_l6 = ngrams_set(prose_nq_lemmas, 6)
    body_u6 = unordered_lemma_windows(prose_nq_lemmas, 6) if lemma_active else set()

    for label, r_s3, r_s4, r_s5, r_s6, r_l3, r_l5, r_l6, r_u6 in ref_indexes:
        ov_s5 = body_s5 & r_s5
        ov_s6 = body_s6 & r_s6
        ov_l5 = body_l5 & r_l5 if lemma_active else set()
        ov_l6 = body_l6 & r_l6 if lemma_active else set()
        ov_u6 = (body_u6 & r_u6) - {frozenset(g) for g in ov_l6} if lemma_active else set()
        pct_s6 = 100 * len(ov_s6) / max(1, len(body_s6))
        if lemma_active:
            log(
                f"  vs {label}: surface 5g={len(ov_s5)}, 6g={len(ov_s6)} ({pct_s6:.2f}%) | "
                f"lemma 5g={len(ov_l5)}, 6g={len(ov_l6)} | reordered-6={len(ov_u6)}"
            )
        else:
            log(f"  vs {label}: surface 5g={len(ov_s5)}, 6g={len(ov_s6)} ({pct_s6:.2f}%)")

        entry = {
            "source": label,
            "surface_5g": len(ov_s5), "surface_6g": len(ov_s6),
            "lemma_5g": len(ov_l5), "lemma_6g": len(ov_l6),
            "reordered_lemma_6": len(ov_u6),
            "surface_6g_samples": [" ".join(g) for g in sorted(ov_s6)[:8]],
            "lemma_5g_samples": [" ".join(g) for g in sorted(ov_l5)[:8]],
            "lemma_6g_samples": [" ".join(g) for g in sorted(ov_l6)[:8]],
            "reordered_lemma_6_samples": [" ".join(sorted(g)) for g in sorted(ov_u6, key=lambda x: sorted(x))[:8]],
        }
        report["shingles"].append(entry)

        if ov_s6:
            for g in sorted(ov_s6)[:8]:
                log(f"    ERROR SURFACE 6-GRAM [{label}]: {' '.join(g)}")
            errors += len(ov_s6)
        if ov_l6:
            for g in sorted(ov_l6)[:8]:
                log(f"    ERROR LEMMA 6-GRAM [{label}]: {' '.join(g)}")
            errors += len(ov_l6)
        if ov_u6:
            lvl = "ERROR" if strict_lemma else "WARN"
            for g in sorted(ov_u6, key=lambda x: sorted(x))[:5]:
                log(f"    {lvl} REORDERED LEMMA 6-SET [{label}]: {' '.join(sorted(g))}")
            if strict_lemma:
                errors += len(ov_u6)
            else:
                report["warnings"] += len(ov_u6)
        if ov_l5:
            lvl = "ERROR" if strict_lemma else "WARN"
            for g in sorted(ov_l5)[:5]:
                log(f"    {lvl} LEMMA 5-GRAM [{label}]: {' '.join(g)}")
            if strict_lemma:
                errors += len(ov_l5)
            else:
                report["warnings"] += len(ov_l5)

    # 8. Paraphrase-module risk (paragraph-level surface 3/4-gram + lemma 3-gram containment)
    log("\n[8] PARAPHRASE-MODULE RISK (Антиплагиат.ру — Модуль перефразирований)")
    para_risks = 0
    for ln, p in paras:
        p_nq = re.sub(r"«[^»]+»", " ", p)
        ptoks = tokenize(p_nq)
        if len(ptoks) < 25:
            continue
        pg3 = ngrams_set(ptoks, 3)
        pg4 = ngrams_set(ptoks, 4)
        pl3 = ngrams_set(lemmatize_tokens(ptoks, drop_stopwords=True, use_lemma=lemma_active), 3) if lemma_active else set()
        for label, r_s3, r_s4, _, _, r_l3, _, _, _ in ref_indexes:
            c3 = 100 * len(pg3 & r_s3) / max(1, len(pg3))
            c4 = 100 * len(pg4 & r_s4) / max(1, len(pg4))
            cl3 = (100 * len(pl3 & r_l3) / max(1, len(pl3))) if (lemma_active and pl3) else 0.0
            if c4 >= 12.0 or c3 >= 22.0 or (lemma_active and cl3 >= 18.0):
                top_l = [" ".join(g) for g in sorted(pl3 & r_l3)[:3]]
                log(
                    f"  WARN L{ln} vs {label}: surface 3g={c3:.1f}%, 4g={c4:.1f}%"
                    + (f", lemma 3g={cl3:.1f}% | top: {top_l}" if lemma_active else "")
                )
                report["paraphrase_risks"].append({
                    "line": ln, "source": label,
                    "surface_3g_pct": round(c3, 1), "surface_4g_pct": round(c4, 1),
                    "lemma_3g_pct": round(cl3, 1), "top_lemma_matches": top_l,
                })
                para_risks += 1
                report["warnings"] += 1
    if para_risks == 0:
        log("  OK: 0 paragraphs with elevated paraphrase-module overlap (all <12% s4g, <22% s3g, <18% l3g).")

    # 9. Antiplagiat.ru AI-detector window & symmetry scan
    log("\n[9] AI-DETECTOR WINDOW & SYMMETRY SCAN (Антиплагиат.ру «Сгенерированный текст»)")
    sym_hits = 0
    for i in range(len(paras) - 1):
        for gname, pats in ENUM_OPENER_GROUPS:
            if pats[0].search(paras[i][1]) and pats[1].search(paras[i + 1][1]):
                log(f"  ERROR L{paras[i][0]}-L{paras[i+1][0]} [{gname}]: симметричные перечислительные зачины подряд")
                report["symmetry_violations"].append({"lines": [paras[i][0], paras[i + 1][0]], "group": gname})
                sym_hits += 1
                errors += 1

    low_var_windows = 0
    w_buf = []
    w_words = 0
    win_idx = 0
    for s in sents:
        wl = len(tokenize(s))
        w_buf.append((s, wl))
        w_words += wl
        if w_words >= 200:
            win_idx += 1
            lens = [x[1] for x in w_buf]
            wm = sum(lens) / len(lens)
            wstd = math.sqrt(sum((x - wm) ** 2 for x in lens) / len(lens))
            wtxt = " ".join(x[0] for x in w_buf).lower()
            wsoft = sum(len(re.findall(sw, wtxt)) for sw in SOFT_AI_WORDS)
            if wstd < 5.5 or wsoft >= 3:
                log(f"  WARN Window #{win_idx} ({w_words}w): sent_std={wstd:.1f}w, soft_ai={wsoft}")
                report["monotone_windows"].append({"window": win_idx, "words": w_words, "sent_std": round(wstd, 1), "soft_ai": wsoft})
                low_var_windows += 1
                report["warnings"] += 1
            w_buf = w_buf[len(w_buf) // 2:]
            w_words = sum(x[1] for x in w_buf)
    if sym_hits == 0 and low_var_windows == 0:
        log(f"  OK: 0 symmetric enumeration chains, 0 monotone 200-word windows (checked {win_idx} windows).")

    # 10. Official Antiplagiat.ru heuristics (Памятка по ИИ 09.2025 + Чехович и др. 2025)
    log("\n[10] OFFICIAL ANTIPLAGIAT.RU HEURISTICS (Памятка по ИИ 09.2025 + Чехович 2025)")
    colon_caps = []
    # Заглавная русская буква после двоеточия (вне кавычек, исключая аббревиатуры типа США/РФ/ЕС и имена из 2 заглавных подряд)
    colon_cap_re = re.compile(r":\s+([А-ЯЁ][а-яё]{2,})")
    pompous_re = re.compile(
        r"\b(?:высочайш\w+|уникальнейш\w+|беспрецедентн\w+|величайш\w+|колоссальн\w+|"
        r"невероятн\w+|ошеломляющ\w+|триумфальн\w+|грандиозн\w+)\b",
        re.I,
    )
    pompous_hits = []
    low_spec_paras = []
    for ln, p in paras:
        p_nq = re.sub(r"«[^»]+»", " ", p)
        for m in colon_cap_re.finditer(p_nq):
            word = m.group(1)
            if lemma_active and _MORPH is not None:
                parses = _MORPH.parse(word)[:3]
                if any(g in pr.tag for pr in parses for g in ("Geox", "Name", "Surn", "Patr", "Orgn", "Trad")):
                    continue
            colon_caps.append({"line": ln, "match": m.group(0)})
        for m in pompous_re.finditer(p_nq):
            pompous_hits.append({"line": ln, "word": m.group(0)})
        pw = len(tokenize(p_nq))
        if pw >= 120 and not re.search(r"\d|\[\d|«", p):
            low_spec_paras.append({"line": ln, "words": pw})

    body_lines = [l.strip() for l in body.splitlines() if l.strip()]
    list_lines = sum(1 for l in body_lines if re.match(r"^(?:[-*•]\s|\d+[.)]\s)", l))
    list_ratio = 100.0 * list_lines / max(1, len(body_lines))

    # MATTR по 200-словным окнам (лексическое разнообразие по леммам)
    mattr_toks = prose_nq_lemmas if lemma_active else tokenize(prose_no_quotes)
    mattr_win = 150
    ttrs = []
    if len(mattr_toks) >= mattr_win:
        for i in range(0, len(mattr_toks) - mattr_win + 1, 50):
            chunk = mattr_toks[i:i + mattr_win]
            ttrs.append(len(set(chunk)) / mattr_win)
    elif mattr_toks:
        ttrs.append(len(set(mattr_toks)) / len(mattr_toks))
    mean_ttr = sum(ttrs) / max(1, len(ttrs))
    min_ttr = min(ttrs) if ttrs else 1.0

    doc_chars = len(md)
    report["official_heuristics"] = {
        "doc_chars": doc_chars,
        "below_2_pages_ai_threshold": doc_chars < 3600,
        "colon_caps": colon_caps[:15],
        "pompous_superlatives": pompous_hits[:15],
        "list_lines": list_lines,
        "list_ratio_pct": round(list_ratio, 1),
        "mattr_mean": round(mean_ttr, 3),
        "mattr_min": round(min_ttr, 3),
        "low_specificity_paras": low_spec_paras,
    }
    if doc_chars < 3600:
        log(f"  INFO: объём {doc_chars} симв. (<3600 ≈ 2 стр.) — детектор ИИ Антиплагиата работает от 2 листов.")
    if colon_caps:
        log(f"  WARN заглавная буква после двоеточия ({len(colon_caps)}): {[(x['line'], x['match']) for x in colon_caps[:5]]}")
        report["warnings"] += len(colon_caps)
    if pompous_hits:
        log(f"  WARN «пышные»/превосходные формы ({len(pompous_hits)}): {[(x['line'], x['word']) for x in pompous_hits[:5]]}")
        report["warnings"] += len(pompous_hits)
    if list_lines >= 15 or list_ratio > 25.0:
        log(f"  WARN излишняя структурированность: {list_lines} строк-списков ({list_ratio:.1f}% от текста)")
        report["warnings"] += 1
    if len(mattr_toks) >= mattr_win and min_ttr < 0.55:
        log(f"  WARN низкое лексическое разнообразие (MATTR min={min_ttr:.3f}, mean={mean_ttr:.3f}; норма >=0.55)")
        report["warnings"] += 1
    else:
        log(f"  Lexical diversity (MATTR-{mattr_win}): mean={mean_ttr:.3f}, min={min_ttr:.3f} | Lists: {list_lines} ({list_ratio:.1f}%)")
    if low_spec_paras:
        log(f"  INFO длинные абзацы (>=120 сл.) без цифр/ссылок/цитат: {low_spec_paras[:5]}")
    elif not colon_caps and not pompous_hits and list_lines < 15 and list_ratio <= 25.0:
        log("  OK: 0 заглавных после двоеточия, 0 «пышных» превосходных форм, 0 длинных абзацев без конкретики.")

    report["errors"] = errors
    report["result"] = "PASS" if errors == 0 else "FAIL"

    log("\n" + "=" * 76)
    log(f"GATE RESULT: {'PASS' if errors == 0 else f'FAIL ({errors} errors)'} | warnings={report['warnings']}")
    log("=" * 76)
    return report


def main():
    ap = argparse.ArgumentParser(description="Antiplagiat.ru / VUZ + Shcherbakov Gate v3.1")
    ap.add_argument("article", type=Path)
    ap.add_argument("--corpus", type=Path, default=None)
    ap.add_argument("--dossiers", type=Path, nargs="*", default=[])
    ap.add_argument("--baseline", type=Path, default=None)
    ap.add_argument("--show-outline", action="store_true")
    ap.add_argument("--no-lemma", action="store_true", help="Disable pymorphy3 lemmatization (surface only)")
    ap.add_argument("--strict-lemma", action="store_true", help="Treat lemma 5-grams as ERROR instead of WARN")
    ap.add_argument("--json-out", type=Path, default=None, help="Save machine-readable JSON report")
    args = ap.parse_args()

    rep = run_gate(
        article_path=args.article,
        corpus_path=args.corpus,
        dossier_paths=args.dossiers,
        baseline_path=args.baseline,
        show_outline=args.show_outline,
        use_lemma=not args.no_lemma,
        strict_lemma=args.strict_lemma,
    )
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(0 if rep["errors"] == 0 else 1)


if __name__ == "__main__":
    main()
