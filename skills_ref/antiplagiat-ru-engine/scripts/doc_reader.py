#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
doc_reader.py — единый читатель .md / .txt / .docx / .pdf с реальным аудитом
скрытых слоёв (триггеров плашки «Подозрительный документ» в Антиплагиат.ру).

Учтённые особенности (по итогам аудита живых файлов):
  - DOCX: опциональный word/styles.xml, обработка w:color="auto", лимит ZIP 50 МБ,
    проверка w:shd/@w:fill ячейки/абзаца/прогона (чтобы белый шрифт на тёмной
    шапке не давал ложный ERROR), w:sz в полупунктах (<10 = <5 pt), исключение
    superscript/subscript и пустых пробельных прогонов, склейка <w:t> через ""
    внутри <w:p> (без разрыва слов на стыке <w:r>).
  - PDF (PyMuPDF): склейка переносов [U+00AD, U+2010, U+2011, -] + newline,
    фильтр одиночных номеров страниц у верхнего/нижнего края (<=15 мм),
    проверка cropbox с допуском 2 pt, проверка белого текста только вне тёмных
    векторных прямоугольников get_drawings(), исключение superscript и 1-симв. спанов.
"""
import re
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

MAX_ZIP_BYTES = 50 * 1024 * 1024
ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
DEHYPHEN_RE = re.compile(r"[\u00ad\u2010\u2011-]\s*\n\s*")
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _w(tag: str) -> str:
    return f"{{{W_NS}}}{tag}"


def _hex_to_rgb(val: str):
    if not val:
        return None
    s = val.strip().lstrip("#").lower()
    if s in ("auto", "none", "transparent") or len(s) != 6:
        return None
    try:
        return int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return None


def _is_near_white(rgb, threshold: int = 240) -> bool:
    return rgb is not None and rgb[0] >= threshold and rgb[1] >= threshold and rgb[2] >= threshold


def _is_dark(rgb, threshold: int = 160) -> bool:
    if rgb is None:
        return False
    lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
    return lum < threshold


def _find_shd_fill(el):
    if el is None:
        return None
    shd = el.find(_w("shd"))
    if shd is not None:
        return _hex_to_rgb(shd.attrib.get(_w("fill"), ""))
    return None


def read_docx(path: Path, max_uncompressed_bytes: int = MAX_ZIP_BYTES):
    warnings = []
    meta = {"format": "docx", "tables": 0, "has_styles_xml": False, "hidden_runs": 0, "white_runs": 0, "micro_runs": 0}
    with zipfile.ZipFile(path) as z:
        total_size = sum(info.file_size for info in z.infolist())
        if total_size > max_uncompressed_bytes:
            raise ValueError(f"DOCX exceeds safe uncompressed limit ({total_size} bytes): {path}")
        names = set(z.namelist())
        meta["has_styles_xml"] = "word/styles.xml" in names
        xml_bytes = z.read("word/document.xml")

    root = ET.fromstring(xml_bytes)
    meta["tables"] = len(root.findall(f".//{_w('tbl')}"))

    # Карта родитель -> дочерние ячейки для наследования заливки таблицы
    parent_map = {child: parent for parent in root.iter() for child in parent}

    def get_cell_fill(p_el):
        cur = p_el
        for _ in range(6):
            cur = parent_map.get(cur)
            if cur is None:
                break
            if cur.tag == _w("tc"):
                return _find_shd_fill(cur.find(_w("tcPr")))
        return None

    paras = []
    for p_el in root.iter(_w("p")):
        pPr = p_el.find(_w("pPr"))
        p_fill = _find_shd_fill(pPr) or get_cell_fill(p_el)
        parts = []
        for r_el in p_el.iter(_w("r")):
            r_parts = []
            for child in r_el:
                local = child.tag.rsplit("}", 1)[-1]
                if local == "t" and child.text:
                    r_parts.append(child.text)
                elif local == "tab":
                    r_parts.append("\t")
                elif local in ("br", "cr"):
                    r_parts.append("\n")
            run_text = "".join(r_parts)
            parts.append(run_text)
            if not run_text.strip():
                continue

            rPr = r_el.find(_w("rPr"))
            if rPr is None:
                continue

            # 1. Скрытый текст w:vanish
            vanish = rPr.find(_w("vanish"))
            if vanish is not None and vanish.attrib.get(_w("val"), "1").lower() not in ("0", "false"):
                meta["hidden_runs"] += 1
                if len(warnings) < 20:
                    warnings.append({"type": "docx_vanish", "sample": run_text.strip()[:60]})

            # 2. Белый / почти белый шрифт (исключая тёмный фон w:shd)
            color_el = rPr.find(_w("color"))
            if color_el is not None:
                rgb = _hex_to_rgb(color_el.attrib.get(_w("val"), ""))
                r_fill = _find_shd_fill(rPr) or p_fill
                if _is_near_white(rgb) and not _is_dark(r_fill):
                    meta["white_runs"] += 1
                    if len(warnings) < 20:
                        warnings.append({"type": "docx_white_text", "sample": run_text.strip()[:60]})

            # 3. Микрошрифт (<5 pt => w:sz < 10 полупунктов), кроме superscript/subscript
            vert = rPr.find(_w("vertAlign"))
            is_script = vert is not None and vert.attrib.get(_w("val"), "") in ("superscript", "subscript")
            if not is_script:
                sz_el = rPr.find(_w("sz"))
                if sz_el is None:
                    sz_el = rPr.find(_w("szCs"))
                if sz_el is not None:
                    raw_sz = sz_el.attrib.get(_w("val"), "")
                    if raw_sz.isdigit() and int(raw_sz) < 10:
                        meta["micro_runs"] += 1
                        if len(warnings) < 20:
                            warnings.append({
                                "type": "docx_microtext",
                                "size_pt": int(raw_sz) / 2.0,
                                "sample": run_text.strip()[:60],
                            })

        line = "".join(parts).strip()
        if line:
            paras.append(line)

    text = "\n\n".join(paras)
    if ZERO_WIDTH_RE.search(text):
        meta["zero_width_hits"] = len(ZERO_WIDTH_RE.findall(text))
    return text, warnings, meta


def _int_color_to_rgb(c: int):
    if not isinstance(c, int):
        return None
    return (c >> 16) & 255, (c >> 8) & 255, c & 255


def read_pdf(path: Path):
    if fitz is None:
        raise RuntimeError("PyMuPDF (fitz) не установлен — чтение PDF недоступно.")
    warnings = []
    meta = {"format": "pdf", "pages": 0, "white_spans": 0, "micro_spans": 0, "offpage_spans": 0}
    doc = fitz.open(str(path))
    try:
        meta["pages"] = len(doc)
        pages_text = []
        margin_pt = 42.0  # ~15 мм для фильтра колонтитульных номеров страниц
        for p_idx, page in enumerate(doc):
            crop = page.cropbox
            dark_rects = []
            for d in page.get_drawings():
                fill = d.get("fill")
                rect = d.get("rect")
                if fill and rect and len(fill) >= 3:
                    rgb = (int(fill[0] * 255), int(fill[1] * 255), int(fill[2] * 255))
                    if _is_dark(rgb):
                        dark_rects.append(fitz.Rect(rect))

            def on_dark(srect) -> bool:
                s_area = max(1e-6, srect.width * srect.height)
                for dr in dark_rects:
                    inter = srect & dr
                    if not inter.is_empty and (inter.width * inter.height) / s_area >= 0.45:
                        return True
                return False

            pdict = page.get_text("dict")
            line_texts = []
            for blk in pdict.get("blocks", []):
                if blk.get("type", 0) != 0:
                    continue
                for ln in blk.get("lines", []):
                    lbbox = fitz.Rect(ln["bbox"])
                    spans_str = []
                    for sp in ln.get("spans", []):
                        st = sp.get("text", "")
                        spans_str.append(st)
                        if len(st.strip()) < 2:
                            continue
                        sb = fitz.Rect(sp["bbox"])
                        # Вне страницы (cropbox + допуск 2 pt)
                        expanded = fitz.Rect(crop.x0 - 2, crop.y0 - 2, crop.x1 + 2, crop.y1 + 2)
                        if not expanded.intersects(sb):
                            meta["offpage_spans"] += 1
                            if len(warnings) < 20:
                                warnings.append({"type": "pdf_offpage", "page": p_idx + 1, "sample": st.strip()[:60]})
                            continue
                        # Белый текст вне тёмного прямоугольника
                        rgb = _int_color_to_rgb(sp.get("color"))
                        if _is_near_white(rgb) and not on_dark(sb):
                            meta["white_spans"] += 1
                            if len(warnings) < 20:
                                warnings.append({"type": "pdf_white_text", "page": p_idx + 1, "sample": st.strip()[:60]})
                        # Микрошрифт (<5 pt), исключая superscript (flags & 1)
                        flags = sp.get("flags", 0)
                        size = float(sp.get("size", 12.0))
                        if not (flags & 1) and size < 5.0:
                            meta["micro_spans"] += 1
                            if len(warnings) < 20:
                                warnings.append({"type": "pdf_microtext", "page": p_idx + 1, "size_pt": round(size, 1), "sample": st.strip()[:60]})
                    joined = "".join(spans_str).strip()
                    if not joined:
                        continue
                    # Фильтруем одиночные номера страниц у верхнего/нижнего края
                    near_edge = (lbbox.y0 < crop.y0 + margin_pt) or (lbbox.y1 > crop.y1 - margin_pt)
                    if near_edge and re.fullmatch(r"\d{1,4}", joined):
                        continue
                    line_texts.append(joined)
            pages_text.append(DEHYPHEN_RE.sub("", "\n".join(line_texts).replace("\xa0", " ")))
        return "\n\n".join(pages_text), warnings, meta
    finally:
        doc.close()


def read_document(path: Path):
    """Возвращает (text, warnings, meta) для .md / .txt / .docx / .pdf."""
    suf = path.suffix.lower()
    if suf == ".docx":
        return read_docx(path)
    if suf == ".pdf":
        return read_pdf(path)
    text = path.read_text(encoding="utf-8", errors="replace")
    return text, [], {"format": suf.lstrip(".") or "txt", "chars": len(text)}


if __name__ == "__main__":
    import argparse, json
    ap = argparse.ArgumentParser(description="Inspect .md/.docx/.pdf text & hidden-layer triggers")
    ap.add_argument("file", type=Path)
    args = ap.parse_args()
    txt, warns, meta = read_document(args.file)
    print(json.dumps({"meta": meta, "chars": len(txt), "warnings_count": len(warns), "warnings": warns[:10]}, ensure_ascii=False, indent=2))
