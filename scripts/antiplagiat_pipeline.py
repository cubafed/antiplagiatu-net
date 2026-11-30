#!/usr/bin/env python3
"""
Детерминированный пайплайн-гейт подготовки научной статьи к проверке
в «Антиплагиат.ВУЗ» (оригинальность + снятие сигналов модуля «Сгенерированный текст»).

Использование:
    python3 antiplagiat_pipeline.py <article.md> [--corpus <file.docx>] [--dossiers <f1.md> <f2.md>] [--baseline <orig.md>]
"""
import argparse
import math
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

# Подключаем паттерны из установленного скилла smixs/humanizer-ru (если доступен)
HUMANIZER_RU_LINT = Path.home() / ".agents/skills/humanizer-ru/scripts/lint.py"

AI_ARTIFACTS = [
    ("oaicite", re.compile(r":contentReference\[oaicite:\d+\]|oai_citation:\d+‡|\boaicite:\d+")),
    ("turn-tag", re.compile(r"\bturn\d+(?:search|file|fetch|image|news|video|ref)\d+|citeturn")),
    ("utm-bot", re.compile(r"utm_source=(?:chatgpt|copilot)\.com|referrer=grok\.com")),
    ("gemini-cite", re.compile(r"vertexaisearch\S*grounding-api-redirect|\[cite_start\]|\[cite:\s*\d+|\[span_\d+\]")),
    ("zero-width", re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")),
]

# Запрещённые для прозы ИИ-конструкции (вне прямых цитат)
STRICT_PATTERNS = [
    ("not-X-but-Y (ru)", re.compile(
        r"[Нн]е только\b[^.!?\n]{1,80}?\b(?:но|а)\s+\S|"
        r"[Нн]е просто (?!так\b)[^.!?\n]{1,80}?(?:,\s*(?:а|но)\s+\S|(?:,|--?|—|–)\s*это\s+\S)|"
        r"[Рр]ечь ид[её]т не только|"
        r"\bне [^,.;:!?\n]{2,40}, а \b"
    )),
    ("math-in-prose", re.compile(r"(?:[≈≥≤≠±⇒←→]|\s[=&+]\s|\d\+(?!\d)|\bvs\.?\b)")),
    ("choppy-drama", re.compile(r"(?:Без|Ноль) [^.!?\n]{1,35}[.!] (?:Без|Ноль) ")),
    ("banned-cliche", re.compile(
        r"\b(?:следует отметить|таким образом|в рамках|необходимо подчеркнуть|"
        r"важно понимать|в заключение|подводя итог|резюмируя|"
        r"данн(?:ый|ого|ому|ым|ом|ая|ой|ую|ое|ые|ых|ыми)|"
        r"явля(?:ется|ются|лся|лась|лось|лись|ться)|"
        r"осуществл(?:ять|яет|яют|яется|яются|ение|ения))\b", re.I
    )),
]

# Маркеры AI-словаря и клише (humanizer-ru WARN_PHRASES + eLIBRARY штампы)
SOFT_AI_WORDS = [
    "представляет собой", "выступает в роли", "служит основой", "знаменует собой",
    "ключев", "важнейш", "знаменует", "демонстрир", "способств", "подчеркива", "подчёркива",
    "свидетельств", "неуклонно", "по мнению экспертов", "аналитики отмечают",
    "важно отметить", "следует подчеркнуть", "необходимо учитывать", "стоит обратить внимание",
    "в современном мире", "на сегодняшний день", "в настоящее время", "как известно",
    "по сути", "если копнуть глубже", "глубинная проблема", "в конечном счете", "в конечном счёте",
    "кроме того", "более того", "вместе с тем", "в этой связи", "в свою очередь",
    "тем не менее", "при этом", "неудивительно", "показательн",
]

# Запрещённые подмены символов (анти-«Подозрительный документ» в Антиплагиат.ВУЗ)
HOMOGLYPH_MIX = re.compile(r"(?:[А-Яа-яЁё]+[A-Za-z]+[А-Яа-яЁё]*|[A-Za-z]+[А-Яа-яЁё]+)")


def read_docx_text(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        xml_bytes = z.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    texts = [el.text for el in root.iter() if el.tag.endswith("}t") and el.text]
    return " ".join(texts)


def tokenize(text: str) -> list[str]:
    return re.findall(r"[а-яёa-z0-9]+", text.lower().replace("ё", "е"))


def ngrams_set(tokens: list[str], n: int) -> set[tuple[str, ...]]:
    return {tuple(tokens[i:i + n]) for i in range(max(0, len(tokens) - n + 1))}


def split_body_and_bib(md: str) -> tuple[str, str]:
    m = re.search(r"^##\s+Список источников\b", md, re.M)
    if not m:
        return md, ""
    return md[:m.start()], md[m.start():]


def extract_prose_paragraphs(body: str) -> list[tuple[int, str]]:
    out = []
    for idx, line in enumerate(body.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#") or s.startswith("|") or s.startswith("---") or s.startswith("**Таблица") or s.startswith("*Источник") or s.startswith("Ключевые слова"):
            continue
        out.append((idx, s))
    return out


def first_sentence(para: str) -> str:
    p = re.sub(r"\b(г|гг|млрд|млн|тыс|долл|руб|т|н|п|др|пр|ст|в|вв|б|окт|сент|е)\.", r"\1<D>", para)
    p = re.sub(r"\b([А-ЯЁA-Z])\.", r"\1<D>", p)
    p = re.sub(r"(\d+)\.(\d+)", r"\1<D>\2", p)
    m = re.split(r"(?<=[.!?])\s+", p, maxsplit=1)
    return m[0].replace("<D>", ".")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("article", type=Path)
    ap.add_argument("--corpus", type=Path, default=None)
    ap.add_argument("--dossiers", type=Path, nargs="*", default=[])
    ap.add_argument("--baseline", type=Path, default=None)
    ap.add_argument("--show-outline", action="store_true")
    args = ap.parse_args()

    md = args.article.read_text(encoding="utf-8")
    body, bib = split_body_and_bib(md)
    paras = extract_prose_paragraphs(body)
    body_no_quotes = re.sub(r"«[^»]+»", " ", body)

    print("=" * 72)
    print(f"ANTIPLAGIAT.VUZ + HUMANIZER GATE: {args.article.name}")
    print("=" * 72)

    errors = 0

    # 1. Unicode / Suspicious document check
    print("\n[1] UNICODE & ARTIFACT SAFETY (Антиплагиат.ВУЗ 'Подозрительный документ')")
    for name, pat in AI_ARTIFACTS:
        hits = pat.findall(md)
        if hits:
            print(f"  ERROR artifact [{name}]: {len(hits)}")
            errors += len(hits)
    # Check homoglyph mixing (ignore known mixed terms like e-CNY, 339-ФЗ if hyphenated)
    mixed = [m.group(0) for m in HOMOGLYPH_MIX.finditer(body) if m.group(0) not in {"mBridge", "eNaira"}]
    if mixed:
        print(f"  ERROR mixed cyrillic/latin words: {mixed[:10]}")
        errors += len(mixed)
    else:
        print("  OK: 0 bot artifacts, 0 zero-width chars, 0 mixed-script homoglyphs.")

    # 2. Strict AI patterns (outside direct quotes)
    print("\n[2] STRICT AI & CLICHE CHECK (outside direct quotes)")
    strict_hits = 0
    for ln, p in paras:
        clean_p = re.sub(r"«[^»]+»", " ", p)
        for name, pat in STRICT_PATTERNS:
            for m in pat.finditer(clean_p):
                print(f"  ERROR L{ln} [{name}]: ...{m.group(0)}...")
                strict_hits += 1
                errors += 1
    if strict_hits == 0:
        print("  OK: 0 strict AI/cliche violations.")

    # 3. Soft AI vocabulary & dashes
    print("\n[3] SOFT AI VOCABULARY & PUNCTUATION SIGNALS")
    soft_counts = {}
    low_nq = body_no_quotes.lower()
    for w in SOFT_AI_WORDS:
        c = len(re.findall(w, low_nq))
        if c:
            soft_counts[w] = c
    em_dashes = sum(p.count("—") for _, p in paras)
    colons = sum(re.sub(r"^(?:Ключевые слова|Цель|Методы|Результаты|Выводы):", "", p).count(":") for _, p in paras)
    hr_count = sum(1 for l in body.splitlines() if l.strip() == "---")
    bold_prose = sum(len(re.findall(r"\*\*[^*]+\*\*", p)) for _, p in paras)
    print(f"  Em-dashes (—) in prose: {em_dashes} | Colons (:) in prose: {colons} | HR (---): {hr_count} | Bold in prose: {bold_prose}")
    print(f"  Soft AI word hits: {soft_counts if soft_counts else 'NONE'}")

    # 4. Rhythm & Burstiness (paragraphs + sentences)
    print("\n[4] RHYTHM, BURSTINESS & OUTLINE")
    p_lens = [len(tokenize(p)) for _, p in paras]
    p_mean = sum(p_lens) / max(1, len(p_lens))
    p_std = math.sqrt(sum((x - p_mean) ** 2 for x in p_lens) / max(1, len(p_lens)))
    print(f"  Paragraphs: {len(p_lens)} | Min: {min(p_lens)}w | Max: {max(p_lens)}w | Mean: {p_mean:.1f}w | StdDev: {p_std:.1f}w")

    # Sentence lengths
    all_prose = " ".join(p for _, p in paras)
    prot = re.sub(r"\b(г|гг|млрд|млн|тыс|долл|руб|т|н|п|др|пр|ст|в|вв|б|окт|сент|е)\.", r"\1<D>", all_prose)
    prot = re.sub(r"\b([А-ЯЁA-Z])\.", r"\1<D>", prot)
    prot = re.sub(r"(\d+)\.(\d+)", r"\1<D>\2", prot).replace("...", "<E>")
    sents = [s.strip() for s in re.split(r"(?<=[.!?])\s+", prot) if len(s.strip()) > 3]
    s_lens = [len(tokenize(s.replace("<D>", ""))) for s in sents]
    s_mean = sum(s_lens) / max(1, len(s_lens))
    s_std = math.sqrt(sum((x - s_mean) ** 2 for x in s_lens) / max(1, len(s_lens)))
    short_s = sum(1 for x in s_lens if x <= 12)
    long_s = sum(1 for x in s_lens if x >= 24)
    print(f"  Sentences: {len(s_lens)} | Min: {min(s_lens)}w | Max: {max(s_lens)}w | Mean: {s_mean:.1f}w | StdDev: {s_std:.1f}w")
    print(f"  Short (<=12w): {short_s} ({100*short_s/len(s_lens):.1f}%) | Long (>=24w): {long_s} ({100*long_s/len(s_lens):.1f}%)")

    if args.show_outline:
        print("\n  --- OUTLINE TEST (first sentence of each paragraph) ---")
        for ln, p in paras:
            print(f"  L{ln:3d}: {first_sentence(p)}")

    # 5. Citations & direct quote share
    print("\n[5] CITATIONS & DIRECT QUOTE SHARE")
    seen_cites = []
    for m in re.finditer(r"\[([\d;\s]+)\]", body):
        for n in re.findall(r"\d+", m.group(1)):
            ni = int(n)
            if ni not in seen_cites:
                seen_cites.append(ni)
    bib_nums = [int(m.group(1)) for m in re.finditer(r"^(\d+)\.\s+", bib, re.M)]
    ok_order = (seen_cites == list(range(1, len(bib_nums) + 1)))
    print(f"  Cited: {len(seen_cites)} | Bib entries: {len(bib_nums)} | Strict 1..N order: {ok_order}")
    if not ok_order:
        print(f"  ERROR citation order mismatch: {seen_cites}")
        errors += 1

    # Direct quotes >= 5 words
    dquotes = [m.group(0) for m in re.finditer(r"«[^»]{20,}»", body)]
    dq_words = sum(len(tokenize(q)) for q in dquotes)
    body_words = len(tokenize(body))
    print(f"  Direct quotes (>=20 chars): {len(dquotes)} ({dq_words} words = {100*dq_words/max(1,body_words):.2f}% of body)")

    # 6. Baseline numbers diff
    if args.baseline and args.baseline.exists():
        print("\n[6] FACTUAL NUMBERS DIFF VS BASELINE")
        old_body, _ = split_body_and_bib(args.baseline.read_text(encoding="utf-8"))
        n_old = set(re.findall(r"\b\d+(?:[.,–-]\d+)?\b", old_body))
        n_new = set(re.findall(r"\b\d+(?:[.,–-]\d+)?\b", body))
        miss = n_old - n_new
        extra = n_new - n_old
        print(f"  Missing numbers: {miss if miss else 'NONE'} | Added numbers: {extra if extra else 'NONE'}")
        if miss:
            errors += len(miss)

    # 7. Shingle overlap vs corpus & dossiers (Antiplagiat.VUZ originality proxy)
    body_toks = tokenize(body)
    body_nq_toks = tokenize(body_no_quotes)
    print("\n[7] SHINGLE OVERLAP (ORIGINALITY CHECK)")
    if args.corpus and args.corpus.exists():
        c_toks = tokenize(read_docx_text(args.corpus))
        for n in (5, 6):
            ov = ngrams_set(body_nq_toks, n) & ngrams_set(c_toks, n)
            print(f"  vs CORPUS ({n}-grams, no quotes): {len(ov)} overlaps")
            if n == 6 and ov:
                for g in list(ov)[:5]:
                    print(f"    MATCH: {' '.join(g)}")
                errors += len(ov)
    for d in args.dossiers:
        if d.exists():
            d_toks = tokenize(d.read_text(encoding="utf-8"))
            ov5 = ngrams_set(body_nq_toks, 5) & ngrams_set(d_toks, 5)
            ov6 = ngrams_set(body_nq_toks, 6) & ngrams_set(d_toks, 6)
            pct6 = 100 * len(ov6) / max(1, len(ngrams_set(body_nq_toks, 6)))
            print(f"  vs {d.name} (no quotes): 5-grams={len(ov5)}, 6-grams={len(ov6)} ({pct6:.2f}%)")
            if ov6:
                for g in list(ov6)[:5]:
                    print(f"    6-GRAM: {' '.join(g)}")

    print("\n" + "=" * 72)
    print(f"GATE RESULT: {'PASS' if errors == 0 else f'FAIL ({errors} errors)'}")
    print("=" * 72)
    sys.exit(0 if errors == 0 else 1)


if __name__ == "__main__":
    main()
