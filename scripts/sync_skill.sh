#!/usr/bin/env bash
# Единый скрипт синхронизации (Single Source of Truth):
#   scripts/  -->  ~/.gemini/config/skills/antiplagiat-ru-engine/scripts/
#   ~/.gemini/config/skills/antiplagiat-ru-engine/ (без .venv)  -->  skills_ref/antiplagiat-ru-engine/
# Плюс проверка приватности и отсутствия .venv/__pycache__.
set -euo pipefail

PACK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKILL_DIR="${HOME}/.gemini/config/skills/antiplagiat-ru-engine"
MIRROR_DIR="${PACK_DIR}/skills_ref/antiplagiat-ru-engine"

CORE_SCRIPTS=(
  "antiplagiat_pipeline.py"
  "parse_antiplagiat_report.py"
  "verify_shcherbakov_style.py"
  "diff_guard.py"
  "export_article.py"
  "doc_reader.py"
  "semantics.py"
  "blueprint_tools.py"
  "run_engine.py"
)

echo "=== 1. Sync core scripts: PACK/scripts -> SKILL/scripts ==="
mkdir -p "${SKILL_DIR}/scripts"
for f in "${CORE_SCRIPTS[@]}"; do
  cp "${PACK_DIR}/scripts/${f}" "${SKILL_DIR}/scripts/${f}"
done

echo "=== 2. Mirror SKILL -> PACK/skills_ref (excluding .venv & caches) ==="
rm -rf "${MIRROR_DIR}"
mkdir -p "${MIRROR_DIR}"
rsync -a \
  --exclude='.venv' \
  --exclude='__pycache__' \
  --exclude='*.pyc' \
  --exclude='.DS_Store' \
  "${SKILL_DIR}/" "${MIRROR_DIR}/"

echo "=== 3. Verify byte-identical scripts across all 3 copies ==="
for f in "${CORE_SCRIPTS[@]}"; do
  diff -q "${PACK_DIR}/scripts/${f}" "${SKILL_DIR}/scripts/${f}"
  diff -q "${PACK_DIR}/scripts/${f}" "${MIRROR_DIR}/scripts/${f}"
done
echo "OK: all ${#CORE_SCRIPTS[@]} core scripts are byte-identical in 3 locations."

echo "=== 4. Clean caches inside PACK ==="
find "${PACK_DIR}" -path "${PACK_DIR}/.git" -prune -o -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true
find "${PACK_DIR}" -path "${PACK_DIR}/.git" -prune -o -name "*.pyc" -delete 2>/dev/null || true
find "${PACK_DIR}" -path "${PACK_DIR}/.git" -prune -o -name ".DS_Store" -delete 2>/dev/null || true

echo "=== 5. Generic privacy/PII audit across text files in PACK ==="
PACK_DIR="${PACK_DIR}" python3 - <<'PY'
import os, re, pathlib
root = pathlib.Path(os.environ["PACK_DIR"])
patterns = [
    r"/Users/[A-Za-z0-9._-]+/",
    r"C:\\Users\\[A-Za-z0-9._-]+\\",
    r"\+7[\s(-]*9\d{2}[\s)-]*\d{3}[\s-]*\d{2}[\s-]*\d{2}",
    r"drive\.google\.com",
    r"docs\.google\.com",
]
rx = re.compile("|".join(patterns), re.IGNORECASE)
email_rx = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
allowed_emails = {"support@antiplagiat.ru", "sales@antiplagiat.ru", "pr@antiplagiat.ru", "metodolog@antiplagiat.ru"}
text_exts = {".md", ".py", ".txt", ".json", ".yaml", ".yml", ".csv", ".html", ".css", ".js", ".sh", ".toml", ".ini", ".cfg", ".xml"}
hits, scanned = [], 0
for p in sorted(root.rglob("*")):
    if ".git" in p.parts or p.name == "sync_skill.sh":
        continue
    if p.is_file() and (p.suffix.lower() in text_exts or p.name in {"Makefile", "LICENSE"}):
        scanned += 1
        rel = str(p.relative_to(root))
        for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            m = rx.search(line)
            if m:
                hits.append((rel, i, m.group(0)))
            for em in email_rx.findall(line):
                if em.lower() not in allowed_emails and "noreply" not in em.lower() and "example." not in em.lower():
                    hits.append((rel, i, em))
print(f"Scanned {scanned} text files. Generic PII hits: {len(hits)}")
for h in hits:
    print("  HIT:", h)
assert not hits, f"Privacy audit FAILED ({len(hits)} hits)"
PY

echo "=== 6. Sync complete ==="
