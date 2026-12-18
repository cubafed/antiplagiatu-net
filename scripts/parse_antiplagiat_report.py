#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Парсер полного PDF-отчёта «Антиплагиат.ру / Антиплагиат.ВУЗ» (включая детектор ИИ v.1.9.2).

Извлекает:
  1. Сводные метрики (Оригинальность, Заимствования, Самоцитирование, Цитирование,
     Совпадения, ИИ-контент / Сгенерированный текст) и флаг «Подозрительный документ».
  2. Таблицу источников (номер, %, модуль поиска, фрагмент названия/URL).
  3. Все подсвеченные фрагменты текста (из векторных заливок и PDF-аннотаций) с
     классификацией по официальной цветовой легенде Антиплагиат.ру:
       - P0: borrowing (оранжевый/красный/розовый) — совпадения/заимствования
       - P0: ai_strong (ярко-фиолетовый) — сильные признаки ИИ (входят в итоговый % ИИ)
       - P1: ai_moderate (светло-фиолетовый) — умеренные признаки ИИ (не входят в % ИИ)
       - SKIP: ai_weak (бледно-фиолетовый), citation (зелёный), self_citation (жёлтый)

Использование:
    python3 scripts/parse_antiplagiat_report.py report.pdf \
        --out-md /tmp/surgical_plan.md --json-out /tmp/surgical_plan.json
    python3 scripts/parse_antiplagiat_report.py report.pdf --dump-colors
"""
import argparse
import colorsys
import json
import re
import sys
from collections import Counter
from pathlib import Path

try:
    import fitz  # PyMuPDF
except ImportError:
    fitz = None

PRIORITY_MAP = {
    "borrowing": "P0",
    "ai_strong": "P0",
    "ai_moderate": "P1",
    "ai_weak": "SKIP",
    "self_citation": "SKIP",
    "citation": "SKIP",
}

LABEL_RU = {
    "borrowing": "Заимствование / совпадение",
    "ai_strong": "Сильные признаки ИИ (входят в % ИИ)",
    "ai_moderate": "Умеренные признаки ИИ (не входят в % ИИ)",
    "ai_weak": "Слабые признаки ИИ (не входят в % ИИ)",
    "self_citation": "Самоцитирование",
    "citation": "Корректное цитирование",
}

# HSV-пороги (hue в градусах 0..360, sat 0..1, val 0..1)
DEFAULT_COLOR_RULES = {
    "min_saturation": 0.08,
    "min_value": 0.25,
    "borrowing_hue_ranges": [[0, 42], [325, 360]],
    "self_citation_hue_range": [42, 72],
    "citation_hue_range": [72, 175],
    "ai_hue_range": [250, 325],
    "ai_strong_min_sat": 0.40,
    "ai_moderate_min_sat": 0.18,
}

SUMMARY_PATTERNS = {
    "оригинальность": re.compile(r"оригинальность[^0-9]{0,25}(\d+(?:[.,]\d+)?)\s*%", re.I),
    "заимствования": re.compile(r"заимствовани[яй][^0-9]{0,25}(\d+(?:[.,]\d+)?)\s*%", re.I),
    "совпадения": re.compile(r"совпадени[яй][^0-9]{0,25}(\d+(?:[.,]\d+)?)\s*%", re.I),
    "самоцитирование": re.compile(r"самоцитировани[яе][^0-9]{0,25}(\d+(?:[.,]\d+)?)\s*%", re.I),
    "цитирование": re.compile(r"(?<!само)цитировани[яе][^0-9]{0,25}(\d+(?:[.,]\d+)?)\s*%", re.I),
    "ии_контент": re.compile(r"(?:сгенерированный\s+текст|ии[\s-]*контент|признаки\s+ии)[^0-9]{0,30}(\d+(?:[.,]\d+)?)\s*%", re.I),
}

SOURCE_ROW_RE = re.compile(
    r"^\s*\[?(\d{1,3})\]?\s+(\d+(?:[.,]\d+)?)\s*%\s+(.+?)\s*$"
)

KNOWN_MODULES = [
    "Модуль поиска перефразирований",
    "Перефразирования",
    "Переводные заимствования",
    "Кольцо вузов",
    "Шаблонные фразы",
    "eLIBRARY",
    "РГБ",
    "СПС ГАРАНТ",
    "Цитирование",
    "Интернет",
    "Медицина",
    "Патенты",
]


def rgb_to_hex(rgb):
    r, g, b = [max(0, min(255, int(round(c * 255)))) for c in rgb[:3]]
    return f"#{r:02X}{g:02X}{b:02X}"


def classify_rgb(rgb, rules=None):
    if not rgb or len(rgb) < 3:
        return None
    rules = rules or DEFAULT_COLOR_RULES
    r, g, b = rgb[0], rgb[1], rgb[2]
    # Игнорируем белый и почти чёрный/серый фон
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    h_deg = h * 360.0
    if s < rules["min_saturation"] or v < rules["min_value"]:
        return None
    # Игнорируем почти белый с минимальным оттенком, кроме явного ai_weak
    if v > 0.98 and s < 0.09:
        return None

    # Фиолетовый -> ИИ (3 градации)
    ah0, ah1 = rules["ai_hue_range"]
    if ah0 <= h_deg <= ah1:
        if s >= rules["ai_strong_min_sat"] or (s >= 0.30 and v < 0.80):
            return "ai_strong"
        if s >= rules["ai_moderate_min_sat"]:
            return "ai_moderate"
        return "ai_weak"

    # Оранжевый / красный / розовый -> заимствование
    for bh0, bh1 in rules["borrowing_hue_ranges"]:
        if bh0 <= h_deg <= bh1:
            return "borrowing"

    # Жёлтый -> самоцитирование
    sh0, sh1 = rules["self_citation_hue_range"]
    if sh0 <= h_deg <= sh1:
        return "self_citation"

    # Зелёный -> корректное цитирование
    ch0, ch1 = rules["citation_hue_range"]
    if ch0 <= h_deg <= ch1:
        return "citation"

    return None


def extract_highlight_rects(page):
    rects = []
    # 1. Векторные прямоугольники заливки (get_drawings)
    page_area = max(1.0, page.rect.width * page.rect.height)
    for d in page.get_drawings():
        fill = d.get("fill")
        rect = d.get("rect")
        if not fill or not rect:
            continue
        area = rect.width * rect.height
        # Отсекаем фоновую заливку всей страницы и тонкие линии/рамки
        if area > page_area * 0.45 or rect.height < 4.0 or rect.width < 4.0:
            continue
        opacity = d.get("fill_opacity")
        if opacity is not None and opacity < 0.99:
            # Блендим с белым фоном, чтобы корректно оценить насыщенность полупрозрачной подсветки
            fill = tuple(c * opacity + (1.0 - opacity) for c in fill[:3])
        rects.append((rect, tuple(fill[:3])))

    # 2. PDF Highlight-аннотации
    annots = page.annots()
    if annots:
        for annot in annots:
            colors = annot.colors or {}
            col = colors.get("stroke") or colors.get("fill")
            if col and len(col) >= 3:
                rects.append((annot.rect, tuple(col[:3])))
    return rects


def rect_overlap_ratio(word_rect, hl_rect):
    inter = word_rect & hl_rect
    if inter.is_empty:
        return 0.0
    w_area = max(1e-6, word_rect.width * word_rect.height)
    return (inter.width * inter.height) / w_area


def _dehyphenate(text: str) -> str:
    return re.sub(r"[\u00ad\u2010\u2011-]\s*\n\s*", "", text)


def _norm_token_list(text: str):
    return re.findall(r"[а-яёa-z0-9]+", _dehyphenate(text).lower().replace("ё", "е"))


def _bigrams(toks):
    return {(toks[i], toks[i + 1]) for i in range(max(0, len(toks) - 1))}


def map_fragments_to_source_md(fragments, source_md_path: Path, min_score: float = 0.35):
    """Привязывает найденные PDF-фрагменты к ближайшей строке исходного Markdown-файла
    (комбинация bigram-containment и token-containment с лёгким штрафом за разницу длины)."""
    if not source_md_path or not source_md_path.exists():
        return
    indexed = []
    for ln, raw in enumerate(source_md_path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        s = raw.strip()
        if len(s) < 10 or s.startswith("#") or s.startswith("|") or s.startswith("---"):
            continue
        tlist = _norm_token_list(s)
        if tlist:
            indexed.append((ln, set(tlist), _bigrams(tlist)))
    for frag in fragments:
        flist = _norm_token_list(frag.get("text", ""))
        if len(flist) < 3:
            continue
        ftoks = set(flist)
        fbi = _bigrams(flist)
        best_ln = None
        best_score = 0.0
        for ln, ltoks, lbi in indexed:
            t_cont = len(ftoks & ltoks) / max(1, len(ftoks))
            t_jacc = len(ftoks & ltoks) / max(1, len(ftoks | ltoks))
            b_cont = (len(fbi & lbi) / max(1, len(fbi))) if fbi else t_cont
            score = 0.50 * b_cont + 0.35 * t_cont + 0.15 * t_jacc
            if score > best_score:
                best_score = score
                best_ln = ln
        if best_ln is not None and best_score >= min_score:
            frag["source_file"] = source_md_path.name
            frag["source_line"] = best_ln
            frag["source_score"] = round(best_score, 2)


def extract_summary_and_sources(doc):
    # Читаем до 10 первых страниц (в отчётах с 30+ источниками таблица уезжает за 3 стр.)
    scan_pages = min(10, len(doc))
    head_text = _dehyphenate(
        "\n".join(doc[i].get_text("text") for i in range(scan_pages)).replace("\xa0", " ")
    )
    metrics = {}
    for key, pat in SUMMARY_PATTERNS.items():
        m = pat.search(head_text)
        if m:
            metrics[key] = float(m.group(1).replace(",", "."))
    suspicious = bool(re.search(r"подозрительн\w+\s+документ", head_text, re.I))
    m_ver = re.search(
        r"(?:версия\s+модели(?:\s+детектора)?\s+ии|детектор\w*\s+ии)\s*[:v.\s-]{0,8}(\d+\.\d+(?:\.\d+)?)",
        head_text,
        re.I,
    )
    ai_model_version = m_ver.group(1) if m_ver else None
    report_type = (
        "ai_only"
        if re.search(r"отч[её]т\s+о\s+(?:сгенерированном\s+тексте|подозрительном\s+документе)", head_text, re.I)
        and "оригинальность" not in metrics
        else "full"
    )

    sources = []
    for line in head_text.splitlines():
        m = SOURCE_ROW_RE.match(line)
        if not m:
            continue
        idx = int(m.group(1))
        pct = float(m.group(2).replace(",", "."))
        rest = m.group(3).strip()
        module = "Не определён"
        for mod in KNOWN_MODULES:
            if mod.lower() in rest.lower():
                module = mod
                break
        sources.append({"id": idx, "share_pct": pct, "module": module, "raw": rest[:220]})
    return metrics, suspicious, sources, ai_model_version, report_type


def parse_pdf(pdf_path: Path, rules=None, dump_colors: bool = False, source_md: Path = None):
    if fitz is None:
        raise RuntimeError(
            "PyMuPDF (fitz) не установлен. Запусти скрипт через .venv скилла "
            "или установи PyMuPDF в локальное окружение."
        )
    rules = rules or DEFAULT_COLOR_RULES
    doc = fitz.open(str(pdf_path))
    try:
        metrics, suspicious, sources, ai_model_version, report_type = extract_summary_and_sources(doc)
        color_counter = Counter()
        color_samples = {}
        fragments = []

        for p_idx in range(len(doc)):
            page = doc[p_idx]
            hl_rects = extract_highlight_rects(page)
            words = page.get_text("words")
            # Сортируем в естественном порядке чтения (block, line, word)
            words.sort(key=lambda w: (w[5], w[6], w[7]))

            cur_cls = None
            cur_words = []
            cur_hex = None
            cur_block = None

            def flush():
                nonlocal cur_cls, cur_words, cur_hex, cur_block
                if cur_cls and len(cur_words) >= 2:
                    text = " ".join(cur_words)
                    fragments.append({
                        "page": p_idx + 1,
                        "category": cur_cls,
                        "priority": PRIORITY_MAP[cur_cls],
                        "hex": cur_hex,
                        "words": len(cur_words),
                        "text": text,
                    })
                cur_cls = None
                cur_words = []
                cur_hex = None
                cur_block = None

            for w in words:
                w_rect = fitz.Rect(w[0], w[1], w[2], w[3])
                w_text = w[4].strip()
                w_block = w[5]
                if not w_text:
                    continue

                best_rgb = None
                best_ov = 0.0
                for h_rect, rgb in hl_rects:
                    ov = rect_overlap_ratio(w_rect, h_rect)
                    if ov > best_ov:
                        best_ov = ov
                        best_rgb = rgb

                cls = None
                hx = None
                if best_rgb is not None and best_ov >= 0.45:
                    hx = rgb_to_hex(best_rgb)
                    if dump_colors:
                        color_counter[hx] += 1
                        if hx not in color_samples:
                            h, s, v = colorsys.rgb_to_hsv(*best_rgb)
                            color_samples[hx] = {
                                "hsv": [round(h * 360, 1), round(s, 3), round(v, 3)],
                                "guessed": classify_rgb(best_rgb, rules),
                                "sample_word": w_text,
                            }
                    cls = classify_rgb(best_rgb, rules)

                if cls is not None and cls == cur_cls and w_block == cur_block:
                    cur_words.append(w_text)
                else:
                    flush()
                    if cls is not None:
                        cur_cls = cls
                        cur_words = [w_text]
                        cur_hex = hx
                        cur_block = w_block
            flush()

        # Сортируем фрагменты: сначала P0, потом P1, потом SKIP
        order = {"P0": 0, "P1": 1, "SKIP": 2}
        fragments.sort(key=lambda f: (order[f["priority"]], f["page"]))
        if source_md:
            map_fragments_to_source_md(fragments, source_md)

        counts = Counter(f["category"] for f in fragments)
        result = {
            "pdf": str(pdf_path),
            "pages": len(doc),
            "report_type": report_type,
            "ai_model_version": ai_model_version,
            "suspicious_flag": suspicious,
            "summary_metrics": metrics,
            "sources_count": len(sources),
            "sources": sources,
            "fragment_counts": dict(counts),
            "fragments": fragments,
        }
        if dump_colors:
            result["color_histogram"] = [
                {"hex": hx, "words": cnt, **color_samples[hx]}
                for hx, cnt in color_counter.most_common(30)
            ]
        return result
    finally:
        doc.close()


def render_surgical_md(data) -> str:
    lines = ["# План хирургической доработки по отчёту Антиплагиат.ру", ""]
    rtype = "отчёт об ИИ-контенте / подозрительном документе" if data.get("report_type") == "ai_only" else "полный отчёт"
    lines.append(f"- **Файл:** `{Path(data['pdf']).name}` ({data['pages']} стр., тип: {rtype})")
    if data.get("ai_model_version"):
        lines.append(f"- **Версия модели детектора ИИ:** `v.{data['ai_model_version']}`")
    if data["suspicious_flag"]:
        lines.append("- **ВНИМАНИЕ:** в отчёте обнаружен флаг **«Подозрительный документ»**!")
    if data["summary_metrics"]:
        ms = ", ".join(f"{k}: {v}%" for k, v in data["summary_metrics"].items())
        lines.append(f"- **Сводные показатели:** {ms}")
    else:
        lines.append("- **Сводные показатели:** не распознаны автоматически (проверь титульную страницу PDF).")

    if data["sources"]:
        lines.append("\n## Основные источники из отчёта")
        lines.append("_Примечание: «Доля в тексте» независима по каждому источнику (не суммируется); в 100% вместе с оригинальностью суммируется «Доля в отчёте» (без пересечений)._")
        lines.append("| № | Доля | Модуль поиска | Источник |")
        lines.append("|---:|---:|---|---|")
        for s in data["sources"][:15]:
            lines.append(f"| {s['id']} | {s['share_pct']}% | {s['module']} | {s['raw'].replace('|', ' ')} |")

    for prio, title in [
        ("P0", "## P0 — Обязательная правка (заимствования + сильные признаки ИИ)"),
        ("P1", "## P1 — Опциональная правка (умеренные признаки ИИ)"),
        ("SKIP", "## SKIP — Не трогать (цитаты, самоцитирование, слабые признаки ИИ)"),
    ]:
        items = [f for f in data["fragments"] if f["priority"] == prio]
        lines.append(f"\n{title} ({len(items)})")
        if not items:
            lines.append("_Фрагментов нет._")
            continue
        for i, f in enumerate(items, 1):
            loc = ""
            if f.get("source_line"):
                loc = f" → `{f['source_file']}:L{f['source_line']}` ({int(round(f['source_score']*100))}%)"
            lines.append(
                f"{i}. **[стр. {f['page']}, {LABEL_RU[f['category']]}, {f['words']} сл., `{f['hex']}`]{loc}** "
                f"«{f['text'][:450]}{'...' if len(f['text']) > 450 else ''}»"
            )
    return "\n".join(lines) + "\n"


def merge_reports(full_data: dict, ai_data: dict) -> dict:
    """Объединяет полный отчёт и отдельный отчёт об ИИ-контенте.
    Дедуплицирует по (source_line, text_prefix) с сохранением максимального приоритета P0 > P1 > SKIP."""
    order = {"P0": 0, "P1": 1, "SKIP": 2}
    merged = dict(full_data)
    merged["merged_with"] = Path(ai_data["pdf"]).name
    merged["suspicious_flag"] = bool(full_data.get("suspicious_flag") or ai_data.get("suspicious_flag"))
    if not merged.get("ai_model_version") and ai_data.get("ai_model_version"):
        merged["ai_model_version"] = ai_data["ai_model_version"]
    metrics = dict(full_data.get("summary_metrics") or {})
    for k, v in (ai_data.get("summary_metrics") or {}).items():
        if k not in metrics:
            metrics[k] = v
    merged["summary_metrics"] = metrics

    by_key = {}
    for src_tag, frags in (("full", full_data.get("fragments", [])), ("ai", ai_data.get("fragments", []))):
        for f in frags:
            item = dict(f)
            item["report_source"] = src_tag
            key = f"L{item['source_line']}" if item.get("source_line") else "T:" + " ".join(_norm_token_list(item.get("text", ""))[:8])
            prev = by_key.get(key)
            if prev is None or order[item["priority"]] < order[prev["priority"]]:
                by_key[key] = item
    all_frags = sorted(by_key.values(), key=lambda f: (order[f["priority"]], f.get("source_line") or 999999, f["page"]))
    merged["fragments"] = all_frags
    merged["fragment_counts"] = dict(Counter(f["category"] for f in all_frags))
    return merged


def main():
    ap = argparse.ArgumentParser(description="Antiplagiat.ru Full PDF Report Parser v4.0")
    ap.add_argument("pdf", type=Path, help="Path to exported Antiplagiat full PDF report")
    ap.add_argument("--ai-pdf", type=Path, default=None, help="Optional separate AI-content PDF report to merge")
    ap.add_argument("--config", type=Path, default=None, help="Optional JSON file overriding HSV color rules")
    ap.add_argument("--save-config", type=Path, default=None, help="Save active HSV color rules JSON")
    ap.add_argument("--source-md", type=Path, default=None, help="Optional source Markdown article for line-number mapping")
    ap.add_argument("--dump-colors", action="store_true", help="Print all highlight RGB/HSV colors for calibration")
    ap.add_argument("--out-md", type=Path, default=None, help="Write surgical_plan.md")
    ap.add_argument("--json-out", type=Path, default=None, help="Write structured JSON output")
    args = ap.parse_args()

    rules = dict(DEFAULT_COLOR_RULES)
    if args.config and args.config.exists():
        rules.update(json.loads(args.config.read_text(encoding="utf-8")))

    try:
        data = parse_pdf(args.pdf, rules=rules, dump_colors=args.dump_colors, source_md=args.source_md)
        if args.ai_pdf:
            ai_data = parse_pdf(args.ai_pdf, rules=rules, dump_colors=args.dump_colors, source_md=args.source_md)
            data = merge_reports(data, ai_data)
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(2)

    print(f"Parsed: {args.pdf.name} ({data['pages']} pages)")
    print(f"Suspicious flag: {data['suspicious_flag']}")
    print(f"Summary metrics: {data['summary_metrics']}")
    print(f"Sources detected: {data['sources_count']}")
    print(f"Fragments by category: {data['fragment_counts']}")

    if args.dump_colors:
        print("\n--- COLOR HISTOGRAM (for --config calibration) ---")
        for row in data.get("color_histogram", []):
            print(f"  {row['hex']} | words={row['words']:4d} | hsv={row['hsv']} | guessed={row['guessed']} | sample='{row['sample_word']}'")

    if args.save_config:
        args.save_config.parent.mkdir(parents=True, exist_ok=True)
        args.save_config.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Color config saved: {args.save_config}")

    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(render_surgical_md(data), encoding="utf-8")
        print(f"Surgical plan saved: {args.out_md}")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON saved: {args.json_out}")


if __name__ == "__main__":
    main()
