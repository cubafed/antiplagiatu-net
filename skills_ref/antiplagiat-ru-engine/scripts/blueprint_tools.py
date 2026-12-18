#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
blueprint_tools.py — строгий валидатор argument_blueprint.json (единый источник правды)
и авто-рендер читаемого argument_blueprint.md для человека и Git diff.

Не навязывает искусственный калейдоскоп (разрешает серии по 2–4 однотипных абзаца),
ловит только реальные структурные дефекты: дубликаты ID, битые cross_links,
расхождение бюджетов >20% и экстремальную монотонность (>=5 одинаковых входов подряд).
"""
import argparse
import json
import sys
from pathlib import Path

VALID_ENTRIES = frozenset({"F", "Q", "R", "C", "L", "H"})
VALID_EXITS = frozenset({"FACT", "CAVEAT", "QUESTION", "CONCLUSION"})


def validate_blueprint(data: dict):
    errors = []
    warnings = []
    if not isinstance(data, dict):
        return ["Корневой элемент blueprint должен быть JSON-объектом."], []
    if data.get("schema") != "blueprint/1.0":
        errors.append(f"Неподдерживаемая schema: {data.get('schema')!r} (ожидается 'blueprint/1.0').")

    sections = data.get("sections", [])
    if not isinstance(sections, list) or not sections:
        errors.append("Поле 'sections' должно быть непустым списком.")
        return errors, warnings

    seen_ids = set()
    total_sec_budget = 0
    total_para_words = 0
    all_entries = []
    exits_count = {e: 0 for e in VALID_EXITS}

    for s_idx, sec in enumerate(sections, 1):
        sid = sec.get("id", f"S{s_idx}")
        budget = sec.get("budget_words", 0)
        if not isinstance(budget, (int, float)) or budget <= 0:
            errors.append(f"Раздел {sid}: некорректный budget_words ({budget!r}).")
            budget = 0
        total_sec_budget += budget
        paras = sec.get("paragraphs", [])
        if not isinstance(paras, list) or not paras:
            errors.append(f"Раздел {sid}: нет абзацев ('paragraphs').")
            continue

        sec_para_sum = 0
        for p in paras:
            pid = p.get("id")
            if not pid or not isinstance(pid, str):
                errors.append(f"Раздел {sid}: абзац без строкового 'id'.")
                continue
            if pid in seen_ids:
                errors.append(f"Дубликат ID абзаца: {pid}.")
            seen_ids.add(pid)

            entry = p.get("entry")
            exit_t = p.get("exit")
            if entry not in VALID_ENTRIES:
                errors.append(f"{pid}: неверный entry={entry!r} (допустимо: {sorted(VALID_ENTRIES)}).")
            else:
                all_entries.append((pid, entry))
            if exit_t not in VALID_EXITS:
                errors.append(f"{pid}: неверный exit={exit_t!r} (допустимо: {sorted(VALID_EXITS)}).")
            else:
                exits_count[exit_t] += 1

            tw = p.get("target_words", 0)
            if not isinstance(tw, (int, float)) or tw <= 0:
                errors.append(f"{pid}: некорректный target_words ({tw!r}).")
            else:
                sec_para_sum += tw
                total_para_words += tw
                if tw > 220:
                    warnings.append(f"{pid}: target_words={tw} (>220; норма Щербакова ~70–95 слов, 2–4 предл.).")

            if not p.get("task"):
                errors.append(f"{pid}: пустое поле 'task'.")

        if budget > 0 and abs(sec_para_sum - budget) / budget > 0.25:
            warnings.append(f"Раздел {sid}: сумма абзацев ({sec_para_sum}w) отклоняется от бюджета ({budget}w) >25%.")

    target_words = data.get("target_words", 0)
    if target_words > 0 and abs(total_sec_budget - target_words) / target_words > 0.20:
        warnings.append(f"Сумма бюджетов разделов ({total_sec_budget}w) отклоняется от target_words ({target_words}w) >20%.")

    # Проверка cross_links
    for link in data.get("cross_links", []):
        if not isinstance(link, list) or len(link) != 2:
            errors.append(f"Некорректный cross_link: {link!r} (ожидается [from_id, to_id]).")
            continue
        src, dst = link
        if src not in seen_ids:
            errors.append(f"Битая cross_link: источник {src!r} не найден.")
        if dst not in seen_ids:
            errors.append(f"Битая cross_link: цель {dst!r} не найдена.")

    # Проверка экстремальной монотонности (>=5 одинаковых входов подряд)
    run = 1
    for i in range(1, len(all_entries)):
        if all_entries[i][1] == all_entries[i - 1][1]:
            run += 1
            if run == 5:
                warnings.append(
                    f"Экстремальная монотонность: 5+ абзацев подряд с входом [{all_entries[i][1]}] "
                    f"(начиная с {all_entries[i - 4][0]})."
                )
        else:
            run = 1

    # Проверка карты споров (опциональное напоминание)
    if not data.get("disputes"):
        warnings.append("Поле 'disputes' (карта научных споров) пусто — добавьте реальные расхождения авторов/данных.")

    return errors, warnings


def render_blueprint_md(data: dict) -> str:
    lines = [
        f"# Чертёж статьи: {data.get('title', 'Без названия')}",
        "",
        "> *Автосгенерировано из `argument_blueprint.json` — правьте JSON, чтобы не было рассинхрона.*",
        "",
        f"- **Целевой объём:** {data.get('target_words', 0)} слов",
        f"- **Разделов:** {len(data.get('sections', []))}",
    ]
    if data.get("disputes"):
        lines.append("\n## Карта научных споров")
        for i, d in enumerate(data["disputes"], 1):
            lines.append(f"{i}. {d}")
    if data.get("cross_links"):
        cl = ", ".join(f"`{a}` → `{b}`" for a, b in data["cross_links"] if isinstance(a, str) and isinstance(b, str))
        lines.append(f"\n- **Перекрёстные ссылки:** {cl}")

    for sec in data.get("sections", []):
        lines.append(f"\n## {sec.get('title', sec.get('id', 'Раздел'))} *(бюджет: ~{sec.get('budget_words', 0)} слов)*")
        for p in sec.get("paragraphs", []):
            lines.append(
                f"- **`{p.get('id')}`** `[{p.get('entry')} -> {p.get('exit')}]` `~{p.get('target_words')}w` — {p.get('task')}"
            )
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser(description="Validate argument_blueprint.json and render readable Markdown")
    ap.add_argument("blueprint_json", type=Path)
    ap.add_argument("--render-md", type=Path, default=None, help="Write human-readable Markdown preview")
    args = ap.parse_args()

    try:
        data = json.loads(args.blueprint_json.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"ERROR: invalid JSON: {e}", file=sys.stderr)
        sys.exit(2)

    errors, warnings = validate_blueprint(data)
    print(f"BLUEPRINT CHECK: {'PASS' if not errors else 'FAIL'} | errors={len(errors)} warnings={len(warnings)}")
    for e in errors:
        print(f"  ERROR: {e}")
    for w in warnings:
        print(f"  WARN: {w}")

    if args.render_md and not errors:
        args.render_md.parent.mkdir(parents=True, exist_ok=True)
        args.render_md.write_text(render_blueprint_md(data), encoding="utf-8")
        print(f"Rendered Markdown: {args.render_md}")

    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
