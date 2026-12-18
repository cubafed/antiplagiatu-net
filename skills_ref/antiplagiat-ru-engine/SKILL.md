---
name: antiplagiat-ru-engine
description: >-
  Audits Russian academic texts against Antiplagiat.ru / Antiplagiat.VUZ (2026)
  contours (exact borrowings, morphological lemma-shingles, paraphrase-module
  containment, 200-word AI-detector windows, and suspicious-document safety) and
  parses exported Antiplagiat full PDF reports into surgical P0/P1 repair plans.
  Use when preparing academic papers, theses, or essays for Antiplagiat.ru/VUZ,
  analyzing an Antiplagiat PDF report, or auditing paraphrase and AI-detector risk.
---

# Antiplagiat.ru / Antiplagiat.VUZ Engine (v4.0)

Honest academic quality, originality, and stylistic audit engine aligned with
**Antiplagiat.ru / Antiplagiat.VUZ (2026)**. Never uses obfuscation (no homoglyphs,
no zero-width characters, no hidden text, no synonymaizers) — the gate actively
blocks all such tricks.

Unified CLI (`scripts/run_engine.py`): `audit` (`.md`/`.docx`/`.pdf` + hidden-layer check + Tier 1 TF-IDF/EN↔RU anchors + optional Tier 2 `fastembed` E5 + `--style shcherbakov`), `repair` (1 or 2 PDFs via `--ai-pdf`, `--source-md`, `--dump-colors`, `--save-config`), `diff` (`diff_guard.py`), `blueprint` (`argument_blueprint.json` validator + Markdown renderer), and `download-model` (explicit one-time cache download to `~/.cache/fastembed`).

For the full breakdown of Antiplagiat.ru modules, lemmatization, AI detector
v.1.9.2 highlights, and report colors, read
[antiplagiat_architecture.md](./references/antiplagiat_architecture.md).

## Environment

Use the skill's isolated virtual environment when running scripts (provides
`pymorphy3` for Russian lemmatization and `PyMuPDF` for PDF report parsing):

```bash
~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python
```

If `.venv` is absent, set it up once (never use global `pip install`):

```bash
python3 -m venv ~/.gemini/config/skills/antiplagiat-ru-engine/.venv
~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/pip install -r ~/.gemini/config/skills/antiplagiat-ru-engine/requirements.txt
```

`antiplagiat_pipeline.py` also runs on plain Python 3.9+ without `.venv` via a
graceful fallback to surface tokenization (pass `--no-lemma` to force it).

## Mode A — Pre-Submission Audit (Before Uploading to Antiplagiat)

1. Run the 4-contour gate:
   ```bash
   ~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python \
     ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/antiplagiat_pipeline.py \
     <article.md> \
     --corpus <optional_corpus.docx> \
     --dossiers <optional_dossier1.md> <optional_dossier2.md> \
     --baseline <optional_baseline.md> \
     --show-outline \
     --json-out /tmp/antiplagiat_gate.json
   ```
2. If the paper targets the **G. A. Shcherbakov** academic voice, also run:
   ```bash
   ~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python \
     ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/verify_shcherbakov_style.py \
     <article.md> --corpus <corpus.docx>
   ```
3. Fix all reported `ERROR` items (and inspect `WARN` paraphrase/window items):
   - **Lemma 5-gram / surface 6-gram hits:** do not swap words 1-for-1; reorder arguments and synthesize 2–3 sources into a single original sentence/paragraph.
   - **Paraphrase-module `WARN` (`lemma_3gram >= 18%` or `surface_4gram >= 12%`):** inspect the printed top-3 matching lemma fragments and restructure the paragraph around a different entry point (date, statistic, debate, legal norm).
   - **Symmetric openers / `not-X-but-Y` / monotone 200-word windows:** break ordinal chains (`Первую / Вторая / Третью`), remove `не X, а Y` contrasts, and vary sentence length naturally.
   - **Do NOT strip authentic Russian academic connectives** (`данн*`, `указанн*`, `подобн*`, `в свою очередь`, `вместе с тем`, `тем не менее`) when writing strict academic prose — on GPTZero 4.2m calibration, real academic prose with these markers scored `Human 100%`. Use `humanizer` / `humanizer-ru` strictly as a diagnostic radar for LLM-calques and Outline-test patterns, not as a blanket academic flattener.
4. Re-run until **`GATE RESULT: PASS (0 errors)`**.

## Mode B — Surgical Repair from an Antiplagiat Full PDF Report

1. Parse the exported full PDF report:
   ```bash
   ~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python \
     ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/parse_antiplagiat_report.py \
     <report.pdf> \
     --source-md <optional_article.md> \
     --out-md /tmp/surgical_plan.md \
     --json-out /tmp/surgical_plan.json
   ```
2. If the PDF uses non-standard RGB highlight shades (e.g., an older Antiplagiat.VUZ export), calibrate once with:
   ```bash
   ~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python \
     ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/parse_antiplagiat_report.py \
     <report.pdf> --dump-colors
   ```
   and pass a custom `--config colors.json` if needed.
3. Follow the strict **Surgical Priority Rule** in `surgical_plan.md`:
   - **`P0` (Edit first):** orange/red borrowings (`borrowing`) and bright-purple strong AI (`ai_strong` — the only AI tier counted in the final AI % under v.1.9.2).
   - **`P1` (Optional):** light-purple moderate AI (`ai_moderate` — excluded from final AI %, advisory only).
   - **`SKIP` (Do NOT touch):** pale-purple weak AI (`ai_weak`), green citations (`citation`), yellow self-citations (`self_citation` unless exceeding university quota), and clean text.
4. Preserve 100% of numbers, dates, legal references, verbatim quotes, tables, and strict `[1]–[N]` citation order. Run `diff_guard.py` to verify no `SKIP`/clean paragraphs or figures were broken, then re-run Mode A to confirm **`PASS`**:
   ```bash
   python3 ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/diff_guard.py \
     <before.md> <after.md> --plan /tmp/surgical_plan.json
   ```
