#!/usr/bin/env python3
"""
Автоматический стилометрический и антиплагиатный верификатор текстов
под авторский профиль д.э.н., профессора Г. А. Щербакова.
"""
import argparse
import re
import sys
import zipfile
import pathlib
import statistics
import xml.etree.ElementTree as ET

CORPUS_DOCX = pathlib.Path("corpus/shcherbakov_corpus_336p.docx")
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

AI_CLICHES = [
    "динамично меняющ", "вызов современност", "драйвер роста", "ключевой драйвер",
    "синергетический эффект", "комплексное решение", "целью настоящей работы является",
    "нами установлено", "на наш взгляд", "в эпоху глобальной цифровизации",
    "актуальность темы не вызывает сомнений", "необходимо подчеркнуть, что в современных условиях",
    "подводя итог, можно отметить", "беспрецедентные возможности", "открывает безграничные",
]

def strip_all_quotes(text: str) -> str:
    t = re.sub(r"«[^»]*»", " ", text)
    t = re.sub(r'"[^"]*"', " ", t)
    return t

def strip_long_quotes(text: str) -> str:
    t = re.sub(r"«[^»]{40,}»", " [Ц] ", text)
    t = re.sub(r'"[^"]{40,}"', " [Ц] ", t)
    return t

def split_sentences(text: str):
    t = text
    for a in [
        r"т\.\s*н\.", r"т\.\s*е\.", r"т\.\s*д\.", r"т\.\s*п\.", r"т\.\s*ч\.",
        r"и\s+пр\.", r"и\s+др\.", r"см\.", r"напр\.", r"цит\.", r"табл\.", r"рис\.",
        r"гг\.", r"г\.", r"вв\.", r"в\.", r"млн\.", r"млрд\.", r"трлн\.", r"тыс\.",
        r"долл\.", r"руб\.", r"чел\.", r"с\.", r"С\.",
    ]:
        t = re.sub(a, lambda m: m.group(0).replace(".", "<D>"), t)
    t = re.sub(r"\b([А-ЯЁA-Z][а-яё]{0,2})\.\s*", r"\1<D> ", t)
    t = re.sub(r"(\d{2})\.(\d{2})\.(\d{4})", r"\1<D>\2<D>\3", t)
    parts = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«\d])", t)
    return [s.replace("<D>", ".").strip() for s in parts if len(s.split()) >= 2]

def load_corpus_shingles(n=6, corpus_path=None):
    cpath = pathlib.Path(corpus_path) if corpus_path else CORPUS_DOCX
    if not cpath.exists():
        print(f"WARN: файл корпуса не найден ({cpath}) — проверка пересечений пропущена.", file=sys.stderr)
        return set(), False
    with zipfile.ZipFile(cpath) as z:
        root = ET.fromstring(z.read("word/document.xml"))
        text = " ".join(
            "".join(el.text or "" for el in p.findall(".//w:t", NS))
            for p in root.findall(".//w:body/w:p", NS)
        ).lower()
    toks = re.findall(r"[а-яё]+", text)
    return set(tuple(toks[i:i+n]) for i in range(len(toks) - n + 1)), True

def evaluate_text(text: str, check_corpus_overlap: bool = True, corpus_path=None):
    paras = [p.strip() for p in text.splitlines() if len(p.strip().split()) >= 15]
    clean_long = strip_long_quotes("\n".join(paras))
    no_quotes = strip_all_quotes("\n".join(paras))
    sents = split_sentences(clean_long)

    words_all = re.findall(r"[А-ЯЁа-яёA-Za-z]+", clean_long)
    w_count = max(1, len(words_all))
    n_sents = max(1, len(sents))

    sent_lens = [len(re.findall(r"[А-ЯЁа-яёA-Za-z0-9]+", s)) for s in sents]
    mean_sent = statistics.mean(sent_lens) if sent_lens else 0
    med_sent = statistics.median(sent_lens) if sent_lens else 0
    short_pct = sum(1 for x in sent_lens if x <= 10) * 100 / n_sents
    long_pct = sum(1 for x in sent_lens if x > 25) * 100 / n_sents

    para_words = [len(p.split()) for p in paras]
    para_sents = [len(split_sentences(strip_long_quotes(p))) for p in paras]
    mean_pw = statistics.mean(para_words) if para_words else 0
    mean_ps = statistics.mean(para_sents) if para_sents else 0

    low_clean = clean_long.lower()
    low_nq = no_quotes.lower()

    # Violations
    first_person = []
    for pat in [r"(?<!-)\bя\b", r"\bмы\b", r"\b(нами|нам|нас)\b", r"\bнаш(его|ему|им|ем|а|ей|у|и|их|ими)\b", r"\bмо(й|я|ё|его|ей|им|их)\b"]:
        for m in re.finditer(pat, low_nq):
            # Ignore common "наше время" / "нашей страны"
            ctx = low_nq[max(0, m.start()-15):min(len(low_nq), m.end()+20)]
            if "наше время" in ctx or "нашей стран" in ctx:
                continue
            first_person.append(ctx.strip())

    cliche_hits = [c for c in AI_CLICHES if c in low_clean]
    vlech_za_soboy = len(re.findall(r"\bвле[а-яё]+ за собой\b", low_clean))

    # Positive author markers per 1k words (согласовано с antiplagiat_pipeline.py v3.0:
    # исключены «таким образом», «в рамках», «следует отметить»)
    anaphors = len(re.findall(r"\b(указанн[а-яё]+|данн(?:ый|ая|ое|ые|ого|ой|ым|ых|ому|ую|ыми)|подобн[а-яё]+)\b", low_clean)) * 1000 / w_count
    connectors = len(re.findall(r"\b(вместе с тем|одновременно|в свою очередь|по этой причине|по причине|в этой связи|тем не менее|между тем|следовательно|при этом|в части|в формате|в пределах|представляется)\b", low_clean)) * 1000 / w_count
    parens_rate = len(re.findall(r"\([^)]+\)", clean_long)) * 100 / n_sents
    dash_rate = len(re.findall(r"\s[-–—]\s", clean_long)) * 100 / n_sents
    open_enums = len(re.findall(r"\bи\s+(пр|др|т\.\s*д)\.", low_clean)) * 1000 / w_count

    # Score out of 100
    score = 100
    issues = []
    if first_person:
        score -= min(25, 10 * len(first_person))
        issues.append(f"1-е лицо вне цитат ({len(first_person)}): {first_person[:3]}")
    if cliche_hits:
        score -= min(25, 10 * len(cliche_hits))
        issues.append(f"Запрещённые ИИ-штампы: {cliche_hits}")
    if vlech_za_soboy:
        score -= 3
        issues.append(f"«влечь за собой» ({vlech_za_soboy}) — у автора обычно «влечь» без «за собой»")
    if not (20 <= mean_sent <= 30):
        score -= 12
        issues.append(f"Средняя длина предложения {mean_sent:.1f} (норма 23–27)")
    if not (28 <= long_pct <= 55):
        score -= 8
        issues.append(f"Доля длинных фраз >25 слов: {long_pct:.1f}% (норма 35–45%)")
    if not (55 <= mean_pw <= 115):
        score -= 8
        issues.append(f"Средняя длина абзаца {mean_pw:.1f} слов (норма 70–95)")
    if not (3.5 <= anaphors <= 14.0):
        score -= 10
        issues.append(f"Плотность анафор данн*/указанн*/подобн*: {anaphors:.2f}/1k (норма 5–10/1k)")
    if connectors < 2.5:
        score -= 10
        issues.append(f"Низкая плотность авторских скреп: {connectors:.2f}/1k (норма ≥4/1k)")
    if parens_rate < 15:
        score -= 6
        issues.append(f"Мало скобочных уточнений: {parens_rate:.1f}/100 предл. (норма ~25–45)")
    if dash_rate < 8:
        score -= 5
        issues.append(f"Мало внутрифразовых тире: {dash_rate:.1f}/100 предл. (норма ~15–25)")

    overlap_6 = 0
    corpus_checked = False
    if check_corpus_overlap:
        corpus_sh, corpus_checked = load_corpus_shingles(6, corpus_path=corpus_path)
        if corpus_checked:
            dtoks = re.findall(r"[а-яё]+", text.lower())
            dsh = set(tuple(dtoks[i:i+6]) for i in range(max(0, len(dtoks)-5)))
            overlap_6 = len(dsh & corpus_sh)

    return {
        "score": max(0, score),
        "words": w_count,
        "paras": len(paras),
        "sents": n_sents,
        "mean_sent": round(mean_sent, 1),
        "med_sent": round(med_sent, 1),
        "short_pct": round(short_pct, 1),
        "long_pct": round(long_pct, 1),
        "mean_para_words": round(mean_pw, 1),
        "mean_para_sents": round(mean_ps, 1),
        "anaphors_1k": round(anaphors, 2),
        "connectors_1k": round(connectors, 2),
        "parens_100s": round(parens_rate, 1),
        "dash_100s": round(dash_rate, 1),
        "open_enums_1k": round(open_enums, 2),
        "first_person_hits": len(first_person),
        "cliche_hits": len(cliche_hits),
        "corpus_checked": corpus_checked,
        "corpus_6gram_overlap": overlap_6,
        "issues": issues,
    }

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Стилометрический верификатор Г. А. Щербакова")
    ap.add_argument("draft", nargs="?", help="Путь к файлу черновика (.md / .txt)")
    ap.add_argument("--corpus", type=pathlib.Path, default=None, help="Путь к .docx корпуса работ")
    ap.add_argument("--self-test", action="store_true", help="Запустить внутренний самотест")
    args = ap.parse_args()

    cpath = args.corpus or CORPUS_DOCX
    if args.self_test:
        if not cpath.exists():
            print(f"ERROR: корпус для self-test не найден: {cpath}", file=sys.stderr)
            sys.exit(2)
        with zipfile.ZipFile(cpath) as z:
            root = ET.fromstring(z.read("word/document.xml"))
            ps = ["".join(el.text or "" for el in p.findall(".//w:t", NS)).strip().replace("\xa0"," ") for p in root.findall(".//w:body/w:p", NS)]
            ps = [x for x in ps if x]
        i9 = next(i for i, x in enumerate(ps) if x.startswith("ПРОБЛЕМЫ МИРОВОГО ТЕХНОЛОГИЧЕСКОГО"))
        i10 = next(i for i, x in enumerate(ps) if x.startswith("ЭКОНОМИЧЕСКИЕ АСПЕКТЫ ИСКУССТВЕННОГО"))
        r9_text = "\n".join(ps[i9:i10])

        generic_ai = """В современном динамично меняющемся мире цифровая трансформация становится ключевым драйвером роста. Целью настоящей работы является анализ новых технологий. На наш взгляд, они открывают безграничные возможности для бизнеса.
В ходе исследования нами установлено, что внедрение инноваций дает синергетический эффект. Мы считаем, что компании должны использовать комплексное решение. Это очень важно для рынка.
Подводя итог, можно отметить, что актуальность темы не вызывает сомнений. Беспрецедентные возможности требуют внимания. Мы уверены в успехе."""

        print("=== SELF-TEST 1: Оригинал Г. А. Щербакова (Р9, 2024) ===")
        for k, v in evaluate_text(r9_text, check_corpus_overlap=False).items():
            print(f"  {k}: {v}")
        print("\n=== SELF-TEST 2: Типичный шаблонный ИИ-текст ===")
        for k, v in evaluate_text(generic_ai, check_corpus_overlap=True, corpus_path=cpath).items():
            print(f"  {k}: {v}")
    elif args.draft:
        txt = pathlib.Path(args.draft).read_text(encoding="utf-8")
        res = evaluate_text(txt, check_corpus_overlap=True, corpus_path=cpath)
        for k, v in res.items():
            print(f"  {k}: {v}")
    else:
        ap.print_help()
