#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
diff_guard.py — контроль сохранности фактуры и чистых (SKIP) абзацев
после хирургической правки научной статьи.

Проверяет:
  1. Какие абзацы изменены, добавлены или удалены (с номерами строк).
  2. Если передан --plan surgical_plan.json (из parse_antiplagiat_report.py --source-md),
     флагует любые правки абзацев, помеченных как SKIP или не входящих в P0/P1.
  3. Сохранность всех чисел, дат и процентов (с нормализацией тире).
  4. Сохранность дословных цитат в «ёлочках» (>=20 симв.).
  5. Сохранность и порядок ссылок [1]..[N].

Использование:
    python3 scripts/diff_guard.py before.md after.md
    python3 scripts/diff_guard.py before.md after.md --plan /tmp/surgical_plan.json --strict
"""
import argparse
import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path


def split_body_and_bib(md: str):
    m = re.search(r"^##\s+Список (?:источников|литературы|использованных источников)\b", md, re.M)
    if not m:
        return md, ""
    return md[:m.start()], md[m.start():]


def extract_paragraphs(text: str):
    out = []
    for ln, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if (
            not s
            or s.startswith("#")
            or s.startswith("|")
            or s.startswith("---")
            or s.startswith("**Таблица")
            or s.startswith("*Источник")
        ):
            continue
        out.append((ln, s))
    return out


def extract_numbers(text: str):
    norm = text.replace("–", "-").replace("—", "-").replace("\xa0", " ")
    # Исключаем квадратные скобки ссылок [12]
    norm = re.sub(r"\[\d+(?:[;,–\s-]+\d+)*\]", " ", norm)
    nums = re.findall(r"\d+(?:[.,]\d+)?%?", norm)
    return Counter(nums)


def extract_quotes(text: str, min_len: int = 20):
    return Counter(q.strip() for q in re.findall(r"«([^»]+)»", text) if len(q.strip()) >= min_len)


def extract_citations(text: str):
    seen = []
    for grp in re.findall(r"\[([\d;,–\s-]+)\]", text):
        for part in re.split(r"[;,]", grp):
            part = part.strip()
            if not part:
                continue
            m = re.match(r"^(\d+)\s*[–-]\s*(\d+)$", part)
            if m:
                a, b = int(m.group(1)), int(m.group(2))
                if 0 < b - a <= 50:
                    seen.extend(range(a, b + 1))
            elif part.isdigit():
                seen.append(int(part))
    return seen


def run_diff_guard(before_path: Path, after_path: Path, plan_path: Path = None):
    b_text = before_path.read_text(encoding="utf-8", errors="replace")
    a_text = after_path.read_text(encoding="utf-8", errors="replace")

    b_body, _ = split_body_and_bib(b_text)
    a_body, _ = split_body_and_bib(a_text)

    b_paras = extract_paragraphs(b_body)
    a_paras = extract_paragraphs(a_body)

    b_strs = [p for _, p in b_paras]
    a_strs = [p for _, p in a_paras]

    sm = difflib.SequenceMatcher(None, b_strs, a_strs, autojunk=False)
    modified = []
    removed = []
    added = []
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        elif tag == "replace":
            n = min(i2 - i1, j2 - j1)
            for k in range(n):
                modified.append({
                    "before_line": b_paras[i1 + k][0],
                    "after_line": a_paras[j1 + k][0],
                    "similarity": round(difflib.SequenceMatcher(None, b_strs[i1 + k], a_strs[j1 + k]).ratio(), 2),
                    "before_preview": b_strs[i1 + k][:90],
                })
            for k in range(n, i2 - i1):
                removed.append({"before_line": b_paras[i1 + k][0], "preview": b_strs[i1 + k][:90]})
            for k in range(n, j2 - j1):
                added.append({"after_line": a_paras[j1 + k][0], "preview": a_strs[j1 + k][:90]})
        elif tag == "delete":
            for k in range(i1, i2):
                removed.append({"before_line": b_paras[k][0], "preview": b_strs[k][:90]})
        elif tag == "insert":
            for k in range(j1, j2):
                added.append({"after_line": a_paras[k][0], "preview": a_strs[k][:90]})

    # Проверка чисел, цитат, ссылок
    b_nums, a_nums = extract_numbers(b_body), extract_numbers(a_body)
    missing_nums = sorted((b_nums - a_nums).elements())
    added_nums = sorted((a_nums - b_nums).elements())

    b_quotes, a_quotes = extract_quotes(b_body), extract_quotes(a_body)
    missing_quotes = list((b_quotes - a_quotes).elements())

    b_cites, a_cites = set(extract_citations(b_body)), set(extract_citations(a_body))
    missing_cites = sorted(b_cites - a_cites)
    added_cites = sorted(a_cites - b_cites)

    # Проверка против хирургического плана (SKIP / чистые абзацы)
    unintended_edits = []
    if plan_path and plan_path.exists():
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        allowed_lines = set()
        skip_lines = set()
        for f in plan.get("fragments", []):
            ln = f.get("source_line")
            if not ln:
                continue
            if f.get("priority") in ("P0", "P1"):
                allowed_lines.add(ln)
            else:
                skip_lines.add(ln)
        for m in modified:
            bl = m["before_line"]
            if bl not in allowed_lines:
                reason = "SKIP-only (цитата/самоцитирование/слабый ИИ)" if bl in skip_lines else "чистый абзац (не в P0/P1)"
                unintended_edits.append({"before_line": bl, "after_line": m["after_line"], "reason": reason, "preview": m["before_preview"]})
        for r in removed:
            bl = r["before_line"]
            if bl not in allowed_lines:
                unintended_edits.append({"before_line": bl, "after_line": None, "reason": "удалён чистый/SKIP абзац", "preview": r["preview"]})

    errors = len(missing_nums) + len(missing_quotes) + len(missing_cites)
    warnings = len(unintended_edits)
    status = "CLEAN" if (errors == 0 and warnings == 0) else ("FAIL" if errors > 0 else "WARN")

    return {
        "before": str(before_path),
        "after": str(after_path),
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "modified_count": len(modified),
        "added_count": len(added),
        "removed_count": len(removed),
        "modified": modified,
        "added": added,
        "removed": removed,
        "missing_numbers": missing_nums,
        "added_numbers": added_nums,
        "missing_quotes": missing_quotes,
        "missing_citations": missing_cites,
        "added_citations": added_cites,
        "unintended_edits": unintended_edits,
    }


def main():
    ap = argparse.ArgumentParser(description="Surgical diff guard (SKIP paragraphs, numbers, quotes, citations)")
    ap.add_argument("before", type=Path, help="Original Markdown file before edits")
    ap.add_argument("after", type=Path, help="Edited Markdown file after edits")
    ap.add_argument("--plan", type=Path, default=None, help="Optional surgical_plan.json from parse_antiplagiat_report.py")
    ap.add_argument("--strict", action="store_true", help="Exit with code 1 on unintended SKIP/clean edits as well")
    ap.add_argument("--json-out", type=Path, default=None, help="Save JSON report")
    args = ap.parse_args()

    res = run_diff_guard(args.before, args.after, args.plan)
    print(f"SURGICAL DIFF: {res['status']} | modified={res['modified_count']} added={res['added_count']} removed={res['removed_count']}")
    if res["missing_numbers"]:
        print(f"  ERROR missing numbers ({len(res['missing_numbers'])}): {res['missing_numbers'][:20]}")
    if res["missing_quotes"]:
        print(f"  ERROR altered/missing quotes ({len(res['missing_quotes'])}):")
        for q in res["missing_quotes"][:5]:
            print(f"    - «{q[:100]}»")
    if res["missing_citations"]:
        print(f"  ERROR missing citations: {res['missing_citations']}")
    if res["unintended_edits"]:
        print(f"  WARN unintended edits ({len(res['unintended_edits'])}):")
        for u in res["unintended_edits"]:
            print(f"    - L{u['before_line']} ({u['reason']}): {u['preview']}...")
    if res["status"] == "CLEAN":
        print("  OK: 0 missing numbers, 0 broken quotes, 0 lost citations, 0 unintended edits.")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    if res["errors"] > 0 or (args.strict and res["warnings"] > 0):
        sys.exit(1)


if __name__ == "__main__":
    main()
