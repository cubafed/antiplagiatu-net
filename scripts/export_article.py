#!/usr/bin/env python3
"""
Конвертер чистового черновика article_shcherbakov_final.md в оформленные
по российскому академическому стандарту (Times New Roman 14pt, 1.5 интервал,
поля ГОСТ, таблицы) файлы HTML, PDF (через Chrome Headless) и DOCX (через textutil).
"""
import html
import pathlib
import re
import subprocess

SRC_MD = pathlib.Path(
    "article/article_shcherbakov_final.md"
)
OUT_DIR = pathlib.Path("article")
OUT_DIR.mkdir(parents=True, exist_ok=True)

HTML_PATH = OUT_DIR / "article_shcherbakov.html"
PDF_PATH = OUT_DIR / "article_shcherbakov.pdf"
DOCX_PATH = OUT_DIR / "article_shcherbakov.docx"
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

def inline_md(text: str) -> str:
    # Escape HTML first
    t = html.escape(text, quote=False)
    # Bold **...**
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    # Italic *...*
    t = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", t)
    return t

def md_to_html_body(md_text: str) -> str:
    lines = md_text.splitlines()
    out = []
    i = 0
    in_bib = False
    in_abstract = False
    while i < len(lines):
        s = lines[i].strip()
        if not s or s == "---":
            i += 1
            continue
        if s.startswith("# "):
            out.append(f"<h1>{inline_md(s[2:].strip())}</h1>")
            i += 1
            continue
        if s.startswith("## "):
            title = s[3:].strip()
            in_bib = (title.lower() == "список источников")
            in_abstract = (title.lower() == "аннотация")
            out.append(f"<h2>{inline_md(title)}</h2>")
            i += 1
            continue
        if s.startswith("### "):
            out.append(f"<h3>{inline_md(s[4:].strip())}</h3>")
            i += 1
            continue
        # Table block
        if s.startswith("|"):
            tbl_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                tbl_lines.append(lines[i].strip())
                i += 1
            rows = []
            for rl in tbl_lines:
                cells = [c.strip() for c in rl.strip("|").split("|")]
                # Skip separator row like ---|---
                if all(re.match(r"^:?-{2,}:?$", c) for c in cells):
                    continue
                rows.append(cells)
            if rows:
                out.append("<table>")
                out.append("<thead><tr>" + "".join(f"<th>{inline_md(c)}</th>" for c in rows[0]) + "</tr></thead>")
                out.append("<tbody>")
                for r in rows[1:]:
                    out.append("<tr>" + "".join(f"<td>{inline_md(c)}</td>" for c in r) + "</tr>")
                out.append("</tbody></table>")
            continue
        # Table caption
        if s.startswith("**Таблица "):
            out.append(f'<p class="tbl-caption">{inline_md(s)}</p>')
            i += 1
            continue
        # Table source
        if s.startswith("*Источник:"):
            out.append(f'<p class="tbl-source">{inline_md(s)}</p>')
            i += 1
            continue
        # Bibliography entries
        if in_bib and re.match(r"^\d+\.\s+", s):
            out.append(f'<p class="bib-item">{inline_md(s)}</p>')
            i += 1
            continue
        # Abstract / Keywords blocks (no first-line indent)
        if in_abstract or re.match(r"^\*\*(Цель|Методы|Результаты работы|Выводы|Ключевые слова):\*\*", s):
            out.append(f'<p class="meta-block">{inline_md(s)}</p>')
            i += 1
            continue
        # Regular paragraph
        out.append(f"<p>{inline_md(s)}</p>")
        i += 1
    return "\n".join(out)

md_text = SRC_MD.read_text(encoding="utf-8")
body_html = md_to_html_body(md_text)

full_html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="UTF-8">
<title>Цифровые валюты центральных банков и стейблкоины в трансформации мирового валютного порядка</title>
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
    color: #111;
    text-align: justify;
    hyphens: auto;
  }}
  h1, h2, h3 {{
    hyphens: none;
  }}
  h1 {{
    font-size: 14.5pt;
    font-weight: bold;
    text-align: center;
    text-transform: uppercase;
    margin: 0 0 14pt 0;
    line-height: 1.3;
    page-break-after: avoid;
  }}
  h2 {{
    font-size: 13.5pt;
    font-weight: bold;
    text-align: left;
    margin: 16pt 0 8pt 0;
    page-break-after: avoid;
  }}
  h3 {{
    font-size: 13pt;
    font-weight: bold;
    font-style: italic;
    text-align: left;
    margin: 13pt 0 6pt 0;
    page-break-after: avoid;
  }}
  p {{
    margin: 0 0 6pt 0;
    text-indent: 1.25cm;
  }}
  p.meta-block {{
    text-indent: 0;
    font-size: 12pt;
    line-height: 1.35;
    margin: 0 0 5pt 0;
  }}
  p.tbl-caption {{
    text-indent: 0;
    font-size: 12pt;
    margin: 12pt 0 4pt 0;
    text-align: left;
    page-break-after: avoid;
  }}
  p.tbl-source {{
    text-indent: 0;
    font-size: 10.5pt;
    margin: 3pt 0 10pt 0;
    text-align: left;
    color: #333;
  }}
  p.bib-item {{
    text-indent: -0.7cm;
    padding-left: 0.7cm;
    font-size: 11.5pt;
    line-height: 1.3;
    margin: 0 0 4pt 0;
    text-align: left;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    margin: 4pt 0 4pt 0;
    font-size: 10.5pt;
    line-height: 1.25;
    text-align: left;
    page-break-inside: auto;
  }}
  tr {{
    page-break-inside: avoid;
  }}
  th, td {{
    border: 0.75pt solid #444;
    padding: 5pt 6pt;
    vertical-align: top;
  }}
  th {{
    background-color: #f2f2f2;
    font-weight: bold;
  }}
</style>
</head>
<body>
{body_html}
</body>
</html>
"""

HTML_PATH.write_text(full_html, encoding="utf-8")
print("HTML written:", HTML_PATH, HTML_PATH.stat().st_size, "bytes")

# 1. Generate PDF via Chrome Headless
cmd_pdf = [
    CHROME,
    "--headless=new",
    "--disable-gpu",
    "--no-sandbox",
    "--no-pdf-header-footer",
    f"--print-to-pdf={PDF_PATH.resolve()}",
    HTML_PATH.resolve().as_uri(),
]
res_pdf = subprocess.run(cmd_pdf, capture_output=True, text=True)
print("Chrome PDF rc:", res_pdf.returncode)
if res_pdf.stderr:
    print("Chrome stderr:", res_pdf.stderr[:400])
print("PDF size:", PDF_PATH.stat().st_size if PDF_PATH.exists() else 0, "bytes")

# 2. Generate DOCX via macOS textutil
res_docx = subprocess.run(
    ["textutil", "-convert", "docx", "-inputencoding", "UTF-8", "-output", str(DOCX_PATH), str(HTML_PATH)],
    capture_output=True,
    text=True,
)
print("textutil DOCX rc:", res_docx.returncode)
if res_docx.stderr:
    print("textutil stderr:", res_docx.stderr[:400])
print("DOCX size:", DOCX_PATH.stat().st_size if DOCX_PATH.exists() else 0, "bytes")
