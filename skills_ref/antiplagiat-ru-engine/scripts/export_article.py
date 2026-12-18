#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Конвертер чистового черновика Markdown в оформленные по российскому
академическому стандарту (Times New Roman 14pt, 1.5 интервал, поля ГОСТ,
настоящие таблицы Word w:tbl, word/styles.xml) файлы PDF и DOCX.

- PDF: Chrome Headless (hyphens: none — без 254 разрывов U+2010).
- DOCX: python-docx (вместо macOS textutil, который уничтожал таблицы и
  масштабировал шрифты в 1.33x).
"""
import argparse
import html
import pathlib
import re
import subprocess
import sys

try:
    from docx import Document
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement, parse_xml
    from docx.oxml.ns import nsdecls, qn
    from docx.shared import Cm, Mm, Pt, RGBColor
except ImportError:
    Document = None

CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
INLINE_TOKEN_RE = re.compile(r"(\*\*[^*]+\*\*|\*[^*]+\*)")


def parse_blocks(md_text: str):
    """Разбирает Markdown на типизированные блоки (общий парсер для HTML и DOCX)."""
    lines = md_text.splitlines()
    blocks = []
    i = 0
    in_bib = False
    in_abstract = False
    while i < len(lines):
        s = lines[i].strip()
        if not s or s == "---":
            i += 1
            continue
        if s.startswith("# "):
            blocks.append(("h1", s[2:].strip()))
            i += 1
            continue
        if s.startswith("## "):
            title = s[3:].strip()
            low = title.lower()
            in_bib = low in ("список источников", "список литературы", "список использованных источников")
            in_abstract = (low == "аннотация")
            blocks.append(("h2", title))
            i += 1
            continue
        if s.startswith("### "):
            blocks.append(("h3", s[4:].strip()))
            i += 1
            continue
        if s.startswith("|"):
            tbl_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                tbl_lines.append(lines[i].strip())
                i += 1
            rows = []
            for rl in tbl_lines:
                cells = [c.strip() for c in rl.strip("|").split("|")]
                if all(re.match(r"^:?-{2,}:?$", c) for c in cells):
                    continue
                rows.append(cells)
            if rows:
                blocks.append(("table", rows))
            continue
        if s.startswith("**Таблица ") or s.startswith("Таблица "):
            blocks.append(("tbl_caption", s))
            i += 1
            continue
        if s.startswith("*Источник:") or s.startswith("Источник:"):
            blocks.append(("tbl_source", s))
            i += 1
            continue
        if in_bib and re.match(r"^\d+\.\s+", s):
            blocks.append(("bib", s))
            i += 1
            continue
        if in_abstract or re.match(r"^(?:\*\*)?(Цель|Методы|Результаты работы|Выводы|Ключевые слова|Keywords):(?:\*\*)?", s):
            blocks.append(("meta", s))
            i += 1
            continue
        blocks.append(("p", s))
        i += 1
    return blocks


def inline_md_html(text: str) -> str:
    t = html.escape(text, quote=False)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    t = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", t)
    return t


def build_html(blocks, title: str) -> str:
    out = []
    for kind, val in blocks:
        if kind in ("h1", "h2", "h3"):
            out.append(f"<{kind}>{inline_md_html(val)}</{kind}>")
        elif kind == "table":
            out.append("<table>")
            out.append("<thead><tr>" + "".join(f"<th>{inline_md_html(c)}</th>" for c in val[0]) + "</tr></thead>")
            out.append("<tbody>")
            for r in val[1:]:
                out.append("<tr>" + "".join(f"<td>{inline_md_html(c)}</td>" for c in r) + "</tr>")
            out.append("</tbody></table>")
        elif kind == "tbl_caption":
            out.append(f'<p class="tbl-caption">{inline_md_html(val)}</p>')
        elif kind == "tbl_source":
            out.append(f'<p class="tbl-source">{inline_md_html(val)}</p>')
        elif kind == "bib":
            out.append(f'<p class="bib-item">{inline_md_html(val)}</p>')
        elif kind == "meta":
            out.append(f'<p class="meta-block">{inline_md_html(val)}</p>')
        else:
            out.append(f"<p>{inline_md_html(val)}</p>")
    body_html = "\n".join(out)
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>{html.escape(title)}</title>
<style>
  @page {{
    size: A4;
    margin: 20mm 15mm 20mm 30mm;
    @bottom-center {{
      content: counter(page);
      font-family: "Times New Roman", Times, serif;
      font-size: 11pt;
    }}
  }}
  body {{
    font-family: "Times New Roman", Times, Georgia, serif;
    font-size: 13pt;
    line-height: 1.45;
    color: #000000;
    text-align: justify;
    hyphens: none;
  }}
  h1, h2, h3 {{ hyphens: none; page-break-after: avoid; }}
  h1 {{ font-size: 14.5pt; font-weight: bold; text-align: center; text-transform: uppercase; margin: 0 0 14pt 0; line-height: 1.3; }}
  h2 {{ font-size: 13.5pt; font-weight: bold; text-align: left; margin: 16pt 0 8pt 0; }}
  h3 {{ font-size: 13pt; font-weight: bold; font-style: italic; text-align: left; margin: 13pt 0 6pt 0; }}
  p {{ margin: 0 0 6pt 0; text-indent: 1.25cm; }}
  p.meta-block {{ text-indent: 0; font-size: 12pt; line-height: 1.35; margin: 0 0 5pt 0; }}
  p.tbl-caption {{ text-indent: 0; font-size: 12pt; margin: 12pt 0 4pt 0; text-align: left; page-break-after: avoid; }}
  p.tbl-source {{ text-indent: 0; font-size: 10.5pt; margin: 3pt 0 10pt 0; text-align: left; color: #222222; }}
  p.bib-item {{ text-indent: -0.7cm; padding-left: 0.7cm; font-size: 11.5pt; line-height: 1.3; margin: 0 0 4pt 0; text-align: left; }}
  table {{ width: 100%; border-collapse: collapse; margin: 4pt 0 4pt 0; font-size: 10.5pt; line-height: 1.25; text-align: left; page-break-inside: auto; }}
  tr {{ page-break-inside: avoid; }}
  th, td {{ border: 0.75pt solid #444444; padding: 5pt 6pt; vertical-align: top; }}
  th {{ background-color: #f2f2f2; font-weight: bold; }}
</style>
</head>
<body>
{body_html}
</body>
</html>
"""


def _set_run_font(run, size_pt: float, bold=None, italic=None, color_rgb=(0, 0, 0)):
    run.font.name = "Times New Roman"
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn("w:rFonts"))
    if rFonts is None:
        rFonts = OxmlElement("w:rFonts")
        rPr.insert(0, rFonts)
    for attr in ("ascii", "hAnsi", "cs", "eastAsia"):
        rFonts.set(qn(f"w:{attr}"), "Times New Roman")
    run.font.size = Pt(size_pt)
    if bold is not None:
        run.bold = bold
    if italic is not None:
        run.italic = italic
    run.font.color.rgb = RGBColor(*color_rgb)


def _add_inline_runs(paragraph, text: str, size_pt: float, base_bold=False, base_italic=False, color_rgb=(0, 0, 0)):
    pos = 0
    for m in INLINE_TOKEN_RE.finditer(text):
        if m.start() > pos:
            r = paragraph.add_run(text[pos:m.start()])
            _set_run_font(r, size_pt, bold=base_bold, italic=base_italic, color_rgb=color_rgb)
        tok = m.group(0)
        if tok.startswith("**") and tok.endswith("**"):
            r = paragraph.add_run(tok[2:-2])
            _set_run_font(r, size_pt, bold=True, italic=base_italic, color_rgb=color_rgb)
        else:
            r = paragraph.add_run(tok[1:-1])
            _set_run_font(r, size_pt, bold=base_bold, italic=True, color_rgb=color_rgb)
        pos = m.end()
    if pos < len(text):
        r = paragraph.add_run(text[pos:])
        _set_run_font(r, size_pt, bold=base_bold, italic=base_italic, color_rgb=color_rgb)


def _set_cell_shading(cell, fill_hex: str):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    tcPr.append(shd)


def _set_cell_margins(cell, top=80, bottom=80, left=110, right=110):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = OxmlElement("w:tcMar")
    for side, val in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(val))
        node.set(qn("w:type"), "dxa")
        tcMar.append(node)
    tcPr.append(tcMar)


def _set_row_attrs(row, is_header: bool = False):
    trPr = row._tr.get_or_add_trPr()
    trPr.append(OxmlElement("w:cantSplit"))
    if is_header:
        trPr.append(OxmlElement("w:tblHeader"))


def _set_table_borders(table, color="444444", sz="6"):
    tblPr = table._tbl.tblPr
    borders = parse_xml(
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:left w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:bottom w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:right w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideH w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'<w:insideV w:val="single" w:sz="{sz}" w:space="0" w:color="{color}"/>'
        f'</w:tblBorders>'
    )
    tblPr.append(borders)


def build_docx(blocks, docx_path: pathlib.Path, title: str):
    if Document is None:
        raise RuntimeError(
            "python-docx не установлен. Запусти скрипт через .venv скилла "
            "или установи python-docx в локальное окружение."
        )
    doc = Document()
    doc.core_properties.title = title

    # A4 + поля ГОСТ (верх 20, низ 20, лево 30, право 15 мм)
    sec = doc.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    sec.top_margin = Mm(20)
    sec.bottom_margin = Mm(20)
    sec.left_margin = Mm(30)
    sec.right_margin = Mm(15)

    # Базовый стиль Normal (Times New Roman 14pt, 1.5 интервал)
    normal = doc.styles["Normal"]
    normal.font.name = "Times New Roman"
    normal.font.size = Pt(14)
    normal.font.color.rgb = RGBColor(0, 0, 0)
    normal.paragraph_format.line_spacing = 1.5
    normal.paragraph_format.space_before = Pt(0)
    normal.paragraph_format.space_after = Pt(4)

    for kind, val in blocks:
        if kind == "h1":
            p = doc.add_paragraph(style="Heading 1")
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(14)
            p.paragraph_format.line_spacing = 1.25
            p.paragraph_format.keep_with_next = True
            _add_inline_runs(p, val.upper(), size_pt=14, base_bold=True)
        elif kind == "h2":
            p = doc.add_paragraph(style="Heading 2")
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_before = Pt(14)
            p.paragraph_format.space_after = Pt(6)
            p.paragraph_format.line_spacing = 1.25
            p.paragraph_format.keep_with_next = True
            _add_inline_runs(p, val, size_pt=14, base_bold=True)
        elif kind == "h3":
            p = doc.add_paragraph(style="Heading 3")
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_before = Pt(12)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.line_spacing = 1.25
            p.paragraph_format.keep_with_next = True
            _add_inline_runs(p, val, size_pt=13, base_bold=True, base_italic=True)
        elif kind == "table":
            ncols = max(len(r) for r in val)
            tbl = doc.add_table(rows=len(val), cols=ncols)
            tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
            tbl.autofit = True
            _set_table_borders(tbl)
            for r_idx, row_vals in enumerate(val):
                row = tbl.rows[r_idx]
                is_hdr = (r_idx == 0)
                _set_row_attrs(row, is_header=is_hdr)
                for c_idx in range(ncols):
                    cell = row.cells[c_idx]
                    cell.vertical_alignment = WD_ALIGN_VERTICAL.TOP
                    _set_cell_margins(cell)
                    if is_hdr:
                        _set_cell_shading(cell, "F2F2F2")
                    cp = cell.paragraphs[0]
                    cp.alignment = WD_ALIGN_PARAGRAPH.LEFT
                    cp.paragraph_format.first_line_indent = Cm(0)
                    cp.paragraph_format.space_before = Pt(0)
                    cp.paragraph_format.space_after = Pt(0)
                    cp.paragraph_format.line_spacing = 1.15
                    txt = row_vals[c_idx] if c_idx < len(row_vals) else ""
                    _add_inline_runs(cp, txt, size_pt=10.5, base_bold=is_hdr)
        elif kind == "tbl_caption":
            p = doc.add_paragraph(style="Normal")
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.line_spacing = 1.2
            p.paragraph_format.keep_with_next = True
            _add_inline_runs(p, val, size_pt=12)
        elif kind == "tbl_source":
            p = doc.add_paragraph(style="Normal")
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_before = Pt(3)
            p.paragraph_format.space_after = Pt(10)
            p.paragraph_format.line_spacing = 1.15
            _add_inline_runs(p, val, size_pt=10.5, color_rgb=(34, 34, 34))
        elif kind == "bib":
            p = doc.add_paragraph(style="Normal")
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.left_indent = Cm(0.7)
            p.paragraph_format.first_line_indent = Cm(-0.7)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(3)
            p.paragraph_format.line_spacing = 1.25
            _add_inline_runs(p, val, size_pt=12)
        elif kind == "meta":
            p = doc.add_paragraph(style="Normal")
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Cm(0)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.line_spacing = 1.25
            _add_inline_runs(p, val, size_pt=12)
        else:
            p = doc.add_paragraph(style="Normal")
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Cm(1.25)
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(4)
            p.paragraph_format.line_spacing = 1.5
            _add_inline_runs(p, val, size_pt=14)

    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(docx_path))


def main():
    ap = argparse.ArgumentParser(description="Export Markdown article to ГОСТ-styled PDF (Chrome) and DOCX (python-docx)")
    ap.add_argument("--src", type=pathlib.Path, default=pathlib.Path("article/article_shcherbakov_final.md"))
    ap.add_argument("--pdf", type=pathlib.Path, default=pathlib.Path("article/article_shcherbakov.pdf"))
    ap.add_argument("--docx", type=pathlib.Path, default=pathlib.Path("article/article_shcherbakov.docx"))
    ap.add_argument("--skip-pdf", action="store_true")
    ap.add_argument("--skip-docx", action="store_true")
    ap.add_argument("--keep-html", action="store_true")
    args = ap.parse_args()

    md_text = args.src.read_text(encoding="utf-8")
    blocks = parse_blocks(md_text)
    title = next((v for k, v in blocks if k == "h1"), args.src.stem)

    if not args.skip_pdf:
        html_path = args.pdf.with_suffix(".html")
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(build_html(blocks, title), encoding="utf-8")
        print("HTML written:", html_path, html_path.stat().st_size, "bytes")
        cmd_pdf = [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={args.pdf.resolve()}",
            html_path.resolve().as_uri(),
        ]
        res_pdf = subprocess.run(cmd_pdf, capture_output=True, text=True)
        print("Chrome PDF rc:", res_pdf.returncode)
        if res_pdf.returncode != 0:
            print("Chrome stderr:", res_pdf.stderr[:500], file=sys.stderr)
            sys.exit(res_pdf.returncode)
        print("PDF size:", args.pdf.stat().st_size, "bytes")
        if not args.keep_html:
            html_path.unlink(missing_ok=True)

    if not args.skip_docx:
        build_docx(blocks, args.docx, title)
        print("DOCX size:", args.docx.stat().st_size, "bytes (python-docx)")


if __name__ == "__main__":
    main()
