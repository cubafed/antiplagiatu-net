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

Unified CLI (`scripts/run_engine.py`): `audit` (`.md`/`.docx`/`.pdf` + hidden-layer check + Tier 1 TF-IDF/EN↔RU anchors + optional Tier 2 `fastembed` MiniLM ONNX + `--style shcherbakov`), `repair` (1 or 2 PDFs via `--ai-pdf`, `--source-md`, `--dump-colors`, `--save-config`), `diff` (`diff_guard.py`), `blueprint` (`argument_blueprint.json` validator + Markdown renderer), and `download-model` (explicit one-time cache download to `~/.cache/fastembed`).

For the full breakdown of Antiplagiat.ru modules, lemmatization, AI detector
v.1.9.2 highlights, and report colors, read
[antiplagiat_architecture.md](./references/antiplagiat_architecture.md).

## Environment

Use the skill's isolated virtual environment when running scripts (provides
`pymorphy3` for Russian lemmatization, `PyMuPDF` for PDF report parsing,
`python-docx` for Word export, and `fastembed` for Tier 2 ONNX semantics):

```bash
~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python
```

If `.venv` is absent, set it up once on Python 3.10+ (never use global `pip install`):

```bash
python3.12 -m venv ~/.gemini/config/skills/antiplagiat-ru-engine/.venv
~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/pip install -r ~/.gemini/config/skills/antiplagiat-ru-engine/requirements.txt
```

`antiplagiat_pipeline.py` also runs on plain Python 3.9+ without `.venv` via a
graceful fallback to surface tokenization (pass `--no-lemma` to force it).

## Local ONNX Model (Tier 2 Semantic Paraphrase Check)

Tier 2 uses `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (~252 MB, CPU ONNX via `fastembed`) to catch semantic and cross-lingual (EN↔RU) paraphrases that word-level shingles miss.

### 1. Check cache and download once (bypassing local MITM proxies)

1. First check whether the model is already cached:
   ```bash
   find ~/.cache/fastembed -name "*.onnx" 2>/dev/null
   ```
2. If empty, download it **once** bypassing local proxy variables (IDE/corporate MITM proxies often break 250 MB downloads from Hugging Face):
   ```bash
   env -u HTTPS_PROXY -u HTTP_PROXY -u https_proxy -u http_proxy -u ALL_PROXY -u all_proxy \
       -u SSL_CERT_FILE -u CURL_CA_BUNDLE -u REQUESTS_CA_BUNDLE -u PIP_CERT \
       HF_HUB_DOWNLOAD_TIMEOUT=60 \
       ~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python \
       ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/run_engine.py download-model
   ```
3. **Never retry in a loop** if offline or blocked — fall back cleanly to `--semantic tier1` and give the user the one-line command to run in their system terminal.
4. **Never copy, commit, or zip `~/.cache/fastembed`** into a repo or transfer archive.

### 2. How to use Tier 2 properly

- **Run via unified CLI (offline by default, `local_files_only=True`):**
  ```bash
  ~/.gemini/config/skills/antiplagiat-ru-engine/.venv/bin/python \
    scripts/run_engine.py audit <article.md> \
    --corpus corpus/shcherbakov_corpus_336p.docx \
    --dossiers dossiers/fact_dossier.md dossiers/theory_dossier.md \
    --style shcherbakov \
    --semantic auto \
    --no-corpus-semantic
  ```
- **Speed rule:** pass `--no-corpus-semantic` during iterative drafting (~4s against dossiers); omit it only on the final pass if you also want semantic comparison against the full 336-page corpus (embeddings are cached on disk by file hash after the first run).
- **`--dossiers` vs `--baseline`:** put *other* articles or reference dossiers in `--dossiers`. Use `--baseline` **only** for an earlier draft of the *same* article (it enforces strict preservation of every number and date).
- **How to interpret Tier 2 cosine scores (default threshold `0.78`):**
  - `0.78–0.84`: advisory — often shared topic, bibliography, or standard definitions. Inspect before touching; do not break terminology.
  - `>= 0.85` against a dossier or single source: high paraphrase-module risk. **Never fix with synonym swaps** (MiniLM and Antiplagiat's paraphrase module catch synonyms). Fix by **restructuring the paragraph** — combine facts from 2–3 sources, change the entry point, or add an original calculation/comparison.
- **Remember the blind spot:** local Tier 2 only sees files you pass in `--corpus`/`--dossiers`, never eLIBRARY, РГБ, or Интернет Плюс. Always verify the final DOCX on real `antiplagiat.ru` / `antiplagiat.vuz`.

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
