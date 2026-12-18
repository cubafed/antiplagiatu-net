import zipfile
import xml.etree.ElementTree as ET
import pathlib
import re
from collections import Counter, defaultdict
import statistics
import json

DOCX_PATH = pathlib.Path("corpus/shcherbakov_corpus_336p.docx")
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

def load_paragraphs(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
        paras = []
        for p in root.findall(".//w:body/w:p", NS):
            txt = "".join(el.text or "" for el in p.findall(".//w:t", NS)).strip()
            if txt:
                # Normalize nbsp
                txt = txt.replace("\xa0", " ").replace("\u200b", "")
                paras.append(txt)
        return paras

paras = load_paragraphs(DOCX_PATH)

# Identify exact start indices of works
def find_idx(prefix, start=0):
    for i in range(start, len(paras)):
        if paras[i].startswith(prefix):
            return i
    raise ValueError(f"Not found: {prefix}")

i_r1 = 0
i_r2 = find_idx("Введение", 500)
# Check exact start of R2 ("Современная экономика и общество")
for i in range(500, 700):
    if paras[i] == "Введение" and paras[i+1].startswith("Современная экономика"):
        i_r2 = i
        break
i_r3 = find_idx("Вступительнаястатья", i_r2)
i_r4a = find_idx("РЕТРОСПЕКТИВНЫЙ ОБЗОР ПРИЧИН", i_r3)
i_r5 = find_idx("Зависимость природы экономических явлений", i_r4a)
i_r4b = find_idx("При исследовании потрясений конца XVIII", i_r5)
i_r6 = find_idx("АНТИИННОВАЦИИ ФИНАНСОВОГО СЕКТОРА", i_r4b)
i_r7 = find_idx("ЦИФРОВЫЕ ЭКОСИСТЕМЫ КАК ИНСТРУМЕНТ", i_r6)
i_r8 = find_idx("ВЛИЯНИЕ И ПОСЛЕДСТВИЯ ПАНДЕМИИ COVID-19", i_r7)
i_r9 = find_idx("ПРОБЛЕМЫ МИРОВОГО ТЕХНОЛОГИЧЕСКОГО РАЗВИТИЯ", i_r8)
i_r10 = find_idx("ЭКОНОМИЧЕСКИЕ АСПЕКТЫ ИСКУССТВЕННОГО ИНТЕЛЛЕКТА", i_r9)

works = {
    "Р1_Монография": paras[i_r1:i_r2],
    "Р2_Пособие_БИТ": paras[i_r2:i_r3],
    "Р3_Пособие_СистАнализ": paras[i_r3:i_r4a],
    "Р4_Статья_Ретроспектива": paras[i_r4a:i_r5] + paras[i_r4b:i_r6],
    "Р5_Статья_КоличКач": paras[i_r5:i_r4b],
    "Р6_Статья_Антиинновации": paras[i_r6:i_r7],
    "Р7_Статья_Экосистемы": paras[i_r7:i_r8],
    "Р8_Статья_COVID19": paras[i_r8:i_r9],
    "Р9_Статья_ЭмоцИИ": paras[i_r9:i_r10],
    "Р10_Статья_ЭконИИ": paras[i_r10:],
}

print("=== WORK SIZES ===")
for name, plist in works.items():
    w = sum(len(p.split()) for p in plist)
    c = sum(len(p) for p in plist)
    print(f"{name:26s} | paras={len(plist):4d} | words={w:6d} | chars={c:7d} | ~pages(1800)={c/1800:5.1f}")

def strip_quotes(text):
    # Remove long quotations (>40 chars inside «...» or "...") while preserving short quoted terms like «пузырь»
    def repl(m):
        inner = m.group(1)
        if len(inner) > 40:
            return " [Ц] "
        return m.group(0)
    t = re.sub(r"«([^»]+)»", repl, text)
    t = re.sub(r'"([^"]+)"', repl, t)
    return t

def split_sentences(text):
    # Protect common Russian abbreviations
    t = text
    abbrs = [
        r"т\.\s*н\.", r"т\.\s*е\.", r"т\.\s*д\.", r"т\.\s*п\.", r"т\.\s*ч\.",
        r"и\s+пр\.", r"и\s+др\.", r"см\.", r"напр\.", r"цит\.", r"табл\.",
        r"рис\.", r"гл\.", r"гг\.", r"г\.", r"вв\.", r"в\.", r"ст\.",
        r"млн\.", r"млрд\.", r"трлн\.", r"тыс\.", r"долл\.", r"руб\.", r"чел\.",
        r"кв\.", r"п\.\s*л\.", r"пп\.", r"п\.", r"с\.", r"С\.", r"p\."
    ]
    for a in abbrs:
        t = re.sub(a, lambda m: m.group(0).replace(".", "<DOT>"), t)
    # Protect initials like Н. Д. Кондратьев or Дж. М. Кейнс
    t = re.sub(r"\b([А-ЯЁA-Z][а-яё]{0,2})\.\s*", r"\1<DOT> ", t)
    # Protect dates DD.MM.YYYY
    t = re.sub(r"(\d{2})\.(\d{2})\.(\d{4})", r"\1<DOT>\2<DOT>\3", t)
    # Protect numbered list starts at beginning of paragraph
    t = re.sub(r"^\s*\d+\.", lambda m: m.group(0).replace(".", "<DOT>"), t)
    parts = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«\d])", t)
    out = []
    for s in parts:
        s = s.replace("<DOT>", ".").strip()
        if len(s.split()) >= 2:
            out.append(s)
    return out

groups = {
    "ALL_CORPUS": [p for plist in works.values() for p in plist],
    "SOLO_ARTICLES (Р4-Р10)": [p for k in ["Р4_Статья_Ретроспектива","Р5_Статья_КоличКач","Р6_Статья_Антиинновации","Р7_Статья_Экосистемы","Р8_Статья_COVID19","Р9_Статья_ЭмоцИИ","Р10_Статья_ЭконИИ"] for p in works[k]],
    "MONOGRAPH (Р1)": works["Р1_Монография"],
    "MANUALS (Р2-Р3)": works["Р2_Пособие_БИТ"] + works["Р3_Пособие_СистАнализ"],
    "CORE_AUTHOR (Р1+Р4-Р10)": works["Р1_Монография"] + [p for k in ["Р4_Статья_Ретроспектива","Р5_Статья_КоличКач","Р6_Статья_Антиинновации","Р7_Статья_Экосистемы","Р8_Статья_COVID19","Р9_Статья_ЭмоцИИ","Р10_Статья_ЭконИИ"] for p in works[k]],
}

print("\n=== SENTENCE & PARAGRAPH METRICS (NON-HEADING, LONG QUOTES STRIPPED) ===")
for gname, plist in groups.items():
    body_paras = [p for p in plist if len(p.split()) >= 15]
    sent_lens = []
    para_sent_counts = []
    para_word_counts = []
    for p in body_paras:
        clean_p = strip_quotes(p)
        sents = split_sentences(clean_p)
        if not sents:
            continue
        para_sent_counts.append(len(sents))
        para_word_counts.append(len(p.split()))
        for s in sents:
            wcnt = len(re.findall(r"[А-ЯЁа-яёA-Za-z0-9]+", s))
            if wcnt >= 2:
                sent_lens.append(wcnt)
    sl_sorted = sorted(sent_lens)
    n = len(sl_sorted)
    p10 = sl_sorted[int(n*0.10)]
    p25 = sl_sorted[int(n*0.25)]
    p50 = sl_sorted[int(n*0.50)]
    p75 = sl_sorted[int(n*0.75)]
    p90 = sl_sorted[int(n*0.90)]
    short_pct = sum(1 for x in sl_sorted if x <= 10) * 100 / n
    med_pct = sum(1 for x in sl_sorted if 11 <= x <= 25) * 100 / n
    long_pct = sum(1 for x in sl_sorted if 26 <= x <= 40) * 100 / n
    xlong_pct = sum(1 for x in sl_sorted if x > 40) * 100 / n
    print(f"\n[{gname}] body_paras={len(body_paras)}, sents={n}")
    print(f"  Sent words: mean={statistics.mean(sl_sorted):.1f}, med={p50}, P10={p10}, P25={p25}, P75={p75}, P90={p90}")
    print(f"  Sent buckets: <=10w: {short_pct:.1f}% | 11-25w: {med_pct:.1f}% | 26-40w: {long_pct:.1f}% | >40w: {xlong_pct:.1f}%")
    print(f"  Para stats: mean_words={statistics.mean(para_word_counts):.1f} (med={statistics.median(para_word_counts):.0f}), mean_sents={statistics.mean(para_sent_counts):.1f} (med={statistics.median(para_sent_counts):.0f})")

# Lexical & grammatical fingerprints on CORE_AUTHOR (quotes stripped)
core_text_raw = "\n".join(groups["CORE_AUTHOR (Р1+Р4-Р10)"])
core_text = strip_quotes(core_text_raw)
core_words = len(re.findall(r"[А-ЯЁа-яёA-Za-z]+", core_text))
core_low = core_text.lower()

markers = [
    ("указанн*", r"\bуказанн[а-яё]+\b"),
    ("данн*", r"\bданн(ый|ая|ое|ые|ого|ой|ым|ых|ому|ую|ыми)\b"),
    ("подобн*", r"\bподобн[а-яё]+\b"),
    ("вышеуказанн*/вышеприведенн*", r"\bвыше(указанн|приведенн|изложенн|перечисленн)[а-яё]+\b"),
    ("вместе с тем", r"\bвместе с тем\b"),
    ("одновременно", r"\bодновременно\b"),
    ("при этом", r"\bпри этом\b"),
    ("по этой причине", r"\bпо этой причине\b"),
    ("в этой связи", r"\bв этой связи\b"),
    ("в свою очередь", r"\bв свою очередь\b"),
    ("тем не менее", r"\bтем не менее\b"),
    ("таким образом", r"\bтаким образом\b"),
    ("как правило", r"\bкак правило\b"),
    ("зачастую", r"\bзачастую\b"),
    ("в целом", r"\bв целом\b"),
    ("в частности", r"\bв частности\b"),
    ("иными словами", r"\bиными словами\b"),
    ("по сути", r"\bпо сути\b"),
    ("с одной стороны", r"\bс одной стороны\b"),
    ("в части", r"\bв части\b"),
    ("в формате", r"\bв формате\b"),
    ("в пределах", r"\bв пределах\b"),
    ("в границах", r"\bв границах\b"),
    ("в периметре", r"\bв периметре\b"),
    ("в рамках", r"\bв рамках\b"),
    ("в русле", r"\bв русле\b"),
    ("вследствие", r"\bвследствие\b"),
    ("посредством", r"\bпосредством\b"),
    ("представляется", r"\bпредставляет(ся|)\b"),
    ("следует отметить/учитывать", r"\bследует (отметить|учитывать|подчеркнуть|признать|предположить)\b"),
    ("необходимо отметить/учитывать", r"\bнеобходимо (отметить|учитывать)\b"),
    ("выступа* (в качестве/как)", r"\bвыступа[а-яё]+\b"),
    ("претерпева*", r"\bпретерпе[а-яё]+\b"),
    ("влечь (всего)", r"\bвле(чет|кут|кущ|к|кло|кла|кли)[а-яё]*\b"),
    ("влечь за собой", r"\bвле(чет|кут|кущ|к|кло|кла|кли)[а-яё]* за собой\b"),
    ("насчитыва*", r"\bнасчитыва[а-яё]+\b"),
    ("конституирующ*", r"\bконституиру[а-яё]+\b"),
    ("имплемент*", r"\bимплемент[а-яё]+\b"),
    ("пертурбац*", r"\bпертурбац[а-яё]+\b"),
    ("чреват*", r"\bчреват[а-яё]+\b"),
    ("обременен*", r"\bобременен[а-яё]+\b"),
    ("в определенной мере/степени", r"\bв определенной (мере|степени)\b"),
    ("в существенной мере/степени", r"\bв существенной (мере|степени)\b"),
    ("вероятно/наверное/скорее всего/похоже", r"\b(вероятно|наверное|скорее всего|похоже)\b"),
    ("несомненно/без сомнения/бесспорно", r"\b(несомненно|без сомнения|бесспорно)\b"),
    ("трудно/сложно не согласиться/заметить/избежать", r"\b(трудно|сложно) (не согласиться|не заметить|избежать|переоценить|однозначно)\b"),
    ("дает основания / позволяет предположить", r"\b(дает основания|позволяет предположить|позволяет говорить|позволяет утверждать)\b"),
    ("т. н.", r"\bт\.\s*н\."),
    ("и пр. / и др. / и т. д.", r"\bи\s+(пр|др|т\.\s*д)\."),
    ("как минимум / по крайней мере", r"\b(как минимум|по крайней мере)\b"),
]

print(f"\n=== LEXICAL FINGERPRINTS ON CORE AUTHOR PROSE ({core_words} words, long quotes stripped) ===")
for label, pat in markers:
    cnt = len(re.findall(pat, core_low))
    per_1k = cnt * 1000 / core_words
    print(f"  {label:46s}: {cnt:4d}  ({per_1k:5.2f} / 1k words)")

# First-person pronoun audit outside ALL quotes (even short ones)
no_any_quotes = re.sub(r"«[^»]*»", " ", core_text_raw)
no_any_quotes = re.sub(r'"[^"]*"', " ", no_any_quotes)
print("\n=== 1ST-PERSON AUDIT OUTSIDE QUOTES (CORE AUTHOR) ===")
for lbl, pat in [("я", r"\bя\b"), ("мы", r"\bмы\b"), ("нами/нам/нас", r"\b(нами|нам|нас)\b"), ("наш*", r"\bнаш[а-яё]*\b"), ("мой/моя/мои*", r"\bмо(й|я|ё|е|и|его|ей|им|их)\b")]:
    matches = list(re.finditer(pat, no_any_quotes, re.I))
    print(f"  {lbl:15s}: {len(matches)} matches")
    for m in matches[:5]:
        s = max(0, m.start()-40)
        e = min(len(no_any_quotes), m.end()+40)
        print("     ->", no_any_quotes[s:e].replace("\n", " "))

# Paragraph opening patterns (CORE AUTHOR body paras)
openers_1 = Counter()
openers_2 = Counter()
openers_3 = Counter()
for p in groups["CORE_AUTHOR (Р1+Р4-Р10)"]:
    if len(p.split()) < 15:
        continue
    toks = re.findall(r"[А-ЯЁа-яёA-Za-z0-9\-]+", p)
    if len(toks) >= 3:
        openers_1[toks[0].lower()] += 1
        openers_2[" ".join(toks[:2]).lower()] += 1
        openers_3[" ".join(toks[:3]).lower()] += 1

print("\n=== TOP 20 PARAGRAPH OPENINGS (2-word & 3-word, CORE AUTHOR) ===")
print("  2-word:", openers_2.most_common(20))
print("  3-word:", openers_3.most_common(15))

# Punctuation & micro-formatting telemetry (CORE AUTHOR)
core_sents = split_sentences(core_text)
n_sents = len(core_sents)
dashes = len(re.findall(r"\s[-–—]\s", core_text))
parens = len(re.findall(r"\([^)]+\)", core_text))
slashes = re.findall(r"\([^)]*\d[^)]*/[^)]*\d[^)]*\)", core_text_raw)
ordinals = re.findall(r"\b\d+-(?:й|я|е|х|м|го|му|ми|ю|ти)\b", core_text_raw)
dates_exact = re.findall(r"\b\d{2}\.\d{2}\.\d{4}\b", core_text_raw)
cit_po = re.findall(r"цит\.\s*по:", core_text_raw, re.I)
questions = [s for s in split_sentences(no_any_quotes) if s.endswith("?") and len(s.split()) >= 5]

print(f"\n=== PUNCTUATION & FORMATTING (CORE AUTHOR, {n_sents} sents) ===")
print(f"  Dashes (' - '): {dashes} ({dashes*100/n_sents:.1f} per 100 sents)")
print(f"  Parentheses (...): {parens} ({parens*100/n_sents:.1f} per 100 sents)")
print(f"  Numeric slash pairs '(X / Y)': {len(slashes)} | samples: {slashes[:10]}")
print(f"  Ordinal suffixes ('1-й', '4-х', etc.): {len(ordinals)} | samples: {ordinals[:12]}")
print(f"  Exact dates DD.MM.YYYY: {len(dates_exact)} | samples: {dates_exact[:10]}")
print(f"  Secondary citations 'цит. по:': {len(cit_po)}")
print(f"  Rhetorical questions outside quotes ({len(questions)}):")
for q in questions:
    print("    ?", q[:160])

# Anti-AI cliché audit across ENTIRE corpus
all_low = "\n".join(groups["ALL_CORPUS"]).lower()
ai_cliches = [
    "динамично меняющ", "вызов современност", "драйвер роста", "синергетический эффект",
    "комплексное решение", "целью настоящей работы является", "нами установлено",
    "на наш взгляд", "в эпоху глобальной цифровизации", "актуальность темы не вызывает сомнений",
    "необходимо подчеркнуть, что в современных условиях", "подводя итог, можно отметить",
    "ключевой драйвер", "беспрецедентные возможности", "открывает безграничные"
]
print("\n=== ANTI-AI CLICHE AUDIT (ENTIRE 115K-WORD CORPUS) ===")
for cl in ai_cliches:
    print(f"  {cl:48s}: {all_low.count(cl)}")

# Self-overlap / textual reuse matrix (8-word shingles across works)
shingles = {}
for wname, plist in works.items():
    toks = re.findall(r"[а-яё]+", " ".join(plist).lower())
    sh = set(tuple(toks[i:i+8]) for i in range(len(toks)-7))
    shingles[wname] = sh

print("\n=== SELF-OVERLAP MATRIX (8-WORD SHINGLES SHARED BETWEEN WORKS) ===")
wnames = list(works.keys())
for i in range(len(wnames)):
    for j in range(i+1, len(wnames)):
        inter = len(shingles[wnames[i]] & shingles[wnames[j]])
        if inter >= 20:
            pct_min = inter * 100 / max(1, min(len(shingles[wnames[i]]), len(shingles[wnames[j]])))
            print(f"  {wnames[i]:24s} <-> {wnames[j]:24s}: {inter:5d} shared 8-grams ({pct_min:5.1f}% of smaller work)")
