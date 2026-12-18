import zipfile
import xml.etree.ElementTree as ET
import pathlib
import re
from collections import Counter
import statistics

DOCX_PATH = pathlib.Path("corpus/shcherbakov_corpus_336p.docx")
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

with zipfile.ZipFile(DOCX_PATH) as z:
    root = ET.fromstring(z.read("word/document.xml"))
    paras = []
    for p in root.findall(".//w:body/w:p", NS):
        txt = "".join(el.text or "" for el in p.findall(".//w:t", NS)).strip().replace("\xa0", " ").replace("\u200b", "")
        if txt:
            paras.append(txt)

def find_idx(prefix, start=0):
    for i in range(start, len(paras)):
        if paras[i].startswith(prefix):
            return i
    raise ValueError(prefix)

i_r2 = next(i for i in range(500, 700) if paras[i] == "Введение" and paras[i+1].startswith("Современная экономика"))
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
    "Р1": paras[0:i_r2],
    "Р2": paras[i_r2:i_r3],
    "Р3": paras[i_r3:i_r4a],
    "Р4": paras[i_r4a:i_r5] + paras[i_r4b:i_r6],
    "Р5": paras[i_r5:i_r4b],
    "Р6": paras[i_r6:i_r7],
    "Р7": paras[i_r7:i_r8],
    "Р8": paras[i_r8:i_r9],
    "Р9": paras[i_r9:i_r10],
    "Р10": paras[i_r10:],
}

def strip_long_quotes(text):
    t = re.sub(r"«([^»]{40,})»", " [Ц] ", text)
    t = re.sub(r'"([^"]{40,})"', " [Ц] ", t)
    return t

def split_sents(text):
    t = text
    for a in [r"т\.\s*н\.", r"т\.\s*е\.", r"т\.\s*д\.", r"т\.\s*п\.", r"т\.\s*ч\.",
              r"и\s+пр\.", r"и\s+др\.", r"см\.", r"напр\.", r"цит\.", r"табл\.", r"рис\.",
              r"гг\.", r"г\.", r"вв\.", r"в\.", r"млн\.", r"млрд\.", r"трлн\.", r"тыс\.",
              r"долл\.", r"руб\.", r"чел\.", r"с\.", r"С\."]:
        t = re.sub(a, lambda m: m.group(0).replace(".", "<D>"), t)
    t = re.sub(r"\b([А-ЯЁA-Z][а-яё]{0,2})\.\s*", r"\1<D> ", t)
    t = re.sub(r"(\d{2})\.(\d{2})\.(\d{4})", r"\1<D>\2<D>\3", t)
    parts = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z«\d])", t)
    return [s.replace("<D>", ".").strip() for s in parts if len(s.split()) >= 2]

# 1. Paragraph position sentence lengths (CORE AUTHOR)
core_paras = [p for k in ["Р1","Р4","Р5","Р6","Р7","Р8","Р9","Р10"] for p in works[k] if len(p.split()) >= 20]
first_lens, mid_lens, last_lens = [], [], []
for p in core_paras:
    sents = split_sents(strip_long_quotes(p))
    if len(sents) >= 3:
        first_lens.append(len(re.findall(r"[А-ЯЁа-яёA-Za-z0-9]+", sents[0])))
        last_lens.append(len(re.findall(r"[А-ЯЁа-яёA-Za-z0-9]+", sents[-1])))
        for s in sents[1:-1]:
            mid_lens.append(len(re.findall(r"[А-ЯЁа-яёA-Za-z0-9]+", s)))

print("=== SENTENCE LENGTH BY POSITION IN PARAGRAPH (3+ sent paras) ===")
print(f"  First sent:  mean={statistics.mean(first_lens):.1f}, med={statistics.median(first_lens):.0f}")
print(f"  Middle sent: mean={statistics.mean(mid_lens):.1f}, med={statistics.median(mid_lens):.0f}")
print(f"  Last sent:   mean={statistics.mean(last_lens):.1f}, med={statistics.median(last_lens):.0f}")

# 2. Citation density per work
print("\n=== CITATION DENSITY & FORMAT PER WORK ===")
for k, plist in works.items():
    txt = "\n".join(plist)
    w = len(txt.split())
    brack = re.findall(r"\[[^\]]+\]", txt)
    hvd = re.findall(r"\([A-ZА-ЯЁ][a-zа-яё\-]+,\s*\d{4}[^)]*\)", txt)
    tables_ref = re.findall(r"(?:табл\.|таблиц[аеуы])\s*\d", txt, re.I)
    figs_ref = re.findall(r"(?:рис\.|рисун[а-я]+)\s*\d", txt, re.I)
    print(f"  {k:4s} | words={w:5d} | [bracket]={len(brack):3d} ({len(brack)*1000/w:4.1f}/1k) | (Author,Y)={len(hvd):2d} | tbl_ref={len(tables_ref):2d} | fig_ref={len(figs_ref):2d}")

# 3. Paragraph-opening transition distribution in SOLO ARTICLES (Р7, Р8, Р9, Р10 - modern 2021-2024!)
modern_paras = [p for k in ["Р7","Р8","Р9","Р10"] for p in works[k] if len(p.split()) >= 15]
mod_txt = strip_long_quotes("\n".join(modern_paras))
mod_words = len(re.findall(r"[А-ЯЁа-яёA-Za-z]+", mod_txt))
print(f"\n=== MODERN ARTICLES (Р7-Р10, 2021-2024) METRICS ({mod_words} words, {len(modern_paras)} body paras) ===")
for lbl, pat in [
    ("указанн*", r"\bуказанн[а-яё]+\b"),
    ("данн*", r"\bданн(ый|ая|ое|ые|ого|ой|ым|ых|ому|ую|ыми)\b"),
    ("подобн*", r"\bподобн[а-яё]+\b"),
    ("вместе с тем", r"\bвместе с тем\b"),
    ("одновременно", r"\bодновременно\b"),
    ("при этом", r"\bпри этом\b"),
    ("по этой причине", r"\bпо этой причине\b"),
    ("в этой связи", r"\bв этой связи\b"),
    ("таким образом", r"\bтаким образом\b"),
    ("в части", r"\bв части\b"),
    ("в рамках", r"\bв рамках\b"),
    ("представляется", r"\bпредставляется\b"),
    ("т. н.", r"\bт\.\s*н\."),
    ("и пр. / и др.", r"\bи\s+(пр|др)\."),
]:
    c = len(re.findall(pat, mod_txt.lower()))
    print(f"  {lbl:25s}: {c:3d} ({c*1000/mod_words:5.2f} / 1k words)")

# 4. 5-word shingle self-overlap for R1 vs R4, R5, R6, R8 and R2 vs R3
sh5 = {}
for k, plist in works.items():
    toks = re.findall(r"[а-яё]+", " ".join(plist).lower())
    sh5[k] = set(tuple(toks[i:i+5]) for i in range(len(toks)-4))

print("\n=== SELF-OVERLAP MATRIX (5-WORD SHINGLES, >=30 SHARED) ===")
ks = list(works.keys())
for i in range(len(ks)):
    for j in range(i+1, len(ks)):
        inter = len(sh5[ks[i]] & sh5[ks[j]])
        if inter >= 30:
            pct = inter * 100 / max(1, min(len(sh5[ks[i]]), len(sh5[ks[j]])))
            print(f"  {ks[i]:4s} <-> {ks[j]:4s}: {inter:5d} shared 5-grams ({pct:5.1f}% of smaller work)")

# 5. Extract all IMRAD section lengths in Р7, Р8, Р9, Р10
print("\n=== SECTION LENGTH PROPORTIONS IN MODERN ARTICLES (Р7-Р10) ===")
for k in ["Р7","Р8","Р9","Р10"]:
    print(f"\n--- {k} ---")
    cur_sec = "TITLE/START"
    acc = 0
    for p in works[k]:
        if len(p) < 120 and re.match(r"^(Введение|Обзор литературы|Материалы и методы|Результаты исследования|Выводы|Инвестиции в разработку|Системы искусственного|Трансформации в секторе)", p):
            if acc:
                print(f"  {cur_sec:40s}: {acc:4d} words")
            cur_sec = p[:40]
            acc = 0
        else:
            acc += len(p.split())
    if acc:
        print(f"  {cur_sec:40s}: {acc:4d} words")
