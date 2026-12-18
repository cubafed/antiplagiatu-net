import zipfile
import xml.etree.ElementTree as ET
import pathlib
import re
from collections import Counter
import statistics

DOCX_PATH = pathlib.Path("corpus/shcherbakov_corpus_336p.docx")
NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}

def read_docx(path):
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
        paras = []
        for idx, p in enumerate(root.findall(".//w:body/w:p", NS)):
            style_el = p.find("./w:pPr/w:pStyle", NS)
            style = style_el.attrib.get(f"{{{NS['w']}}}val", "") if style_el is not None else ""
            # Check bold/heading properties
            runs = p.findall(".//w:r", NS)
            bold_chars = 0
            total_chars = 0
            texts = []
            for r in runs:
                t = "".join(el.text or "" for el in r.findall(".//w:t", NS))
                if not t:
                    continue
                texts.append(t)
                total_chars += len(t)
                rpr = r.find("./w:rPr", NS)
                if rpr is not None and rpr.find("./w:b", NS) is not None:
                    b_val = rpr.find("./w:b", NS).attrib.get(f"{{{NS['w']}}}val", "1")
                    if b_val not in ("0", "false"):
                        bold_chars += len(t)
            full_text = "".join(texts).strip()
            if full_text:
                is_bold = total_chars > 0 and (bold_chars / total_chars) > 0.7
                paras.append({
                    "idx": idx,
                    "style": style,
                    "is_bold": is_bold,
                    "text": full_text
                })
        # Footnotes & endnotes
        notes = {}
        for name in ("word/footnotes.xml", "word/endnotes.xml"):
            if name in z.namelist():
                nroot = ET.fromstring(z.read(name))
                ntexts = []
                for p in nroot.findall(".//w:p", NS):
                    t = "".join(el.text or "" for el in p.findall(".//w:t", NS)).strip()
                    if t:
                        ntexts.append(t)
                notes[name] = ntexts
        # Tables
        tables = []
        for tbl in root.findall(".//w:body/w:tbl", NS):
            rows = []
            for tr in tbl.findall(".//w:tr", NS):
                cells = []
                for tc in tr.findall(".//w:tc", NS):
                    ct = " ".join("".join(el.text or "" for el in p.findall(".//w:t", NS)).strip() for p in tc.findall(".//w:p", NS)).strip()
                    cells.append(ct)
                rows.append(cells)
            tables.append(rows)
        # Core props
        props = {}
        for pname in ("docProps/core.xml", "docProps/app.xml"):
            if pname in z.namelist():
                proot = ET.fromstring(z.read(pname))
                for el in proot:
                    tag = el.tag.split("}")[-1]
                    if el.text:
                        props[tag] = el.text
        return paras, notes, tables, props

paras, notes, tables, props = read_docx(DOCX_PATH)
print("=== DOC PROPS ===")
for k, v in props.items():
    print(f"  {k}: {v}")

print(f"\n=== FOOTNOTES/ENDNOTES ===")
for k, v in notes.items():
    print(f"  {k}: {len(v)} entries; sample: {v[:3]}")

print(f"\n=== TABLES ({len(tables)}) ===")
for i, t in enumerate(tables):
    print(f"  Table {i+1}: {len(t)} rows x {len(t[0]) if t else 0} cols; row0={t[0][:3] if t else []}")

print("\n=== HEADINGS / SECTION BOUNDARIES ===")
for i, p in enumerate(paras):
    txt = p["text"]
    if len(txt) < 180 and (
        p["is_bold"]
        or p["style"].lower().startswith("heading")
        or re.match(r"^(введение|вступительная|глава\s+\d|в\.\d|\d+\.\d|[А-ЯЁ0-9\s«»:\-—\?]{15,}$|обзор литературы|материалы и методы|результаты исследования|выводы)", txt, re.I)
    ):
        print(f"  [{i:4d}] style={p['style']!r:12s} bold={str(p['is_bold']):5s} | {txt[:130]}")
