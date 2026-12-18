#!/usr/bin/env python3
"""
Rigorous plagiarism, self-plagiarism, close-paraphrase, quote-share,
and citation integrity audit for article_draft_v1.md.
"""

import re
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

BASE_DIR = Path("~/.gemini/antigravity/brain/7428f3fb-ca78-4377-8230-6e5572f8127f")
SCRATCH_DIR = BASE_DIR / "scratch"
DRAFT_PATH = SCRATCH_DIR / "article_draft_v1.md"
FACT_DOSSIER_PATH = SCRATCH_DIR / "fact_dossier.md"
THEORY_DOSSIER_PATH = SCRATCH_DIR / "theory_dossier.md"
CORPUS_DOCX_PATH = BASE_DIR / ".user_uploaded" / "media_1795976607662_6ef4757a.docx"


def normalize_word(w: str) -> str:
    return w.lower().replace("ё", "е")


def tokenize(text: str):
    # Match Cyrillic, Latin, and numbers as word tokens
    return [normalize_word(m.group(0)) for m in re.finditer(r"[А-Яа-яЁёA-Za-z0-9]+", text)]


def tokenize_with_lines(text: str):
    tokens = []
    lines = text.splitlines()
    for lineno, line in enumerate(lines, start=1):
        for m in re.finditer(r"[А-Яа-яЁёA-Za-z0-9]+", line):
            tokens.append((normalize_word(m.group(0)), lineno, m.group(0)))
    return tokens


def extract_docx_text(docx_path: Path) -> str:
    with zipfile.ZipFile(docx_path, "r") as z:
        xml_content = z.read("word/document.xml")
    root = ET.fromstring(xml_content)
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    paragraphs = []
    for p in root.iter(f"{{{ns['w']}}}p"):
        texts = [t.text for t in p.iter(f"{{{ns['w']}}}t") if t.text]
        if texts:
            paragraphs.append("".join(texts))
    return "\n".join(paragraphs)


def split_draft_body_and_bib(draft_text: str):
    marker = "## Список источников"
    idx = draft_text.find(marker)
    if idx == -1:
        return draft_text, ""
    return draft_text[:idx], draft_text[idx:]


def strip_markdown_syntax(text: str) -> str:
    # Remove markdown formatting characters while keeping text
    t = re.sub(r"^#+\s*", "", text, flags=re.MULTILINE)
    t = re.sub(r"^---+\s*$", "", t, flags=re.MULTILINE)
    t = re.sub(r"\*\*([^*]+)\*\*", r"\1", t)
    t = re.sub(r"\*([^*]+)\*", r"\1", t)
    t = re.sub(r"\|[-:]+\|", "", t)
    t = t.replace("|", " ")
    return t


def build_ngram_set(tokens, n):
    return set(tuple(tokens[i:i+n]) for i in range(len(tokens) - n + 1))


def find_matching_ngrams_with_spans(draft_tokens_with_lines, ref_ngram_set, n):
    words = [t[0] for t in draft_tokens_with_lines]
    matched_positions = []
    matched_ngrams = []
    for i in range(len(words) - n + 1):
        ng = tuple(words[i:i+n])
        if ng in ref_ngram_set:
            matched_positions.append(i)
            matched_ngrams.append((i, draft_tokens_with_lines[i][1], " ".join(ng)))
    # Merge overlapping positions into contiguous spans
    spans = []
    if matched_positions:
        start = matched_positions[0]
        end = start + n
        for pos in matched_positions[1:]:
            if pos <= end:
                end = max(end, pos + n)
            else:
                spans.append((start, end))
                start = pos
                end = pos + n
        spans.append((start, end))
    span_details = []
    for s, e in spans:
        line_start = draft_tokens_with_lines[s][1]
        line_end = draft_tokens_with_lines[e - 1][1]
        phrase = " ".join(t[2] for t in draft_tokens_with_lines[s:e])
        span_details.append((line_start, line_end, e - s, phrase))
    return matched_ngrams, span_details


def find_internal_repeats(draft_tokens_with_lines, n):
    words = [t[0] for t in draft_tokens_with_lines]
    occurrences = defaultdict(list)
    for i in range(len(words) - n + 1):
        ng = tuple(words[i:i+n])
        occurrences[ng].append((i, draft_tokens_with_lines[i][1]))
    repeats = {ng: locs for ng, locs in occurrences.items() if len(locs) > 1}
    return repeats


def analyze_quotes(body_text: str):
    clean_body = strip_markdown_syntax(body_text)
    # Remove footnote/citation brackets [1], [18; 19] for clean word count comparison, or keep standard
    total_chars_with_spaces = len(clean_body)
    total_chars_no_spaces = len(re.sub(r"\s+", "", clean_body))
    total_words = len(re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", clean_body))

    # Extract all «...» matches (supporting nested „...“ inside «...»)
    lines = body_text.splitlines()
    all_guillemets = []
    for lineno, line in enumerate(lines, start=1):
        for m in re.finditer(r"«([^»]+)»", line):
            q = m.group(1)
            all_guillemets.append((lineno, q, len(q), len(re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", q))))

    # Also check straight double quotes "..."
    all_straight_quotes = []
    for lineno, line in enumerate(lines, start=1):
        for m in re.finditer(r'"([^"]+)"', line):
            q = m.group(1)
            all_straight_quotes.append((lineno, q, len(q), len(re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", q))))

    return {
        "total_chars_with_spaces": total_chars_with_spaces,
        "total_chars_no_spaces": total_chars_no_spaces,
        "total_words": total_words,
        "guillemets": all_guillemets,
        "straight_quotes": all_straight_quotes,
    }


def analyze_citations(body_text: str, bib_text: str):
    # Extract bibliography numbers
    bib_entries = {}
    for line in bib_text.splitlines():
        m = re.match(r"^\s*(\d+)\.\s+(.+)$", line)
        if m:
            bib_entries[int(m.group(1))] = m.group(2).strip()

    # Extract in-text citations like [1], [18; 19], [11; 12; 13; 14; 15], [6; 13; 15]
    in_text_counts = Counter()
    first_appearance = {}
    citation_occurrences = []
    for lineno, line in enumerate(body_text.splitlines(), start=1):
        for m in re.finditer(r"\[(\d+(?:\s*[;,–-]\s*\d+)*)\]", line):
            raw = m.group(1)
            nums = [int(x) for x in re.findall(r"\d+", raw)]
            citation_occurrences.append((lineno, m.group(0), nums))
            for num in nums:
                in_text_counts[num] += 1
                if num not in first_appearance:
                    first_appearance[num] = lineno

    bib_set = set(bib_entries.keys())
    cited_set = set(in_text_counts.keys())
    missing_in_bib = sorted(cited_set - bib_set)
    uncited_in_bib = sorted(bib_set - cited_set)
    # Check numbering continuity 1..max
    max_num = max(bib_set) if bib_set else 0
    missing_seq = sorted(set(range(1, max_num + 1)) - bib_set)

    return {
        "bib_count": len(bib_entries),
        "bib_entries": bib_entries,
        "in_text_counts": in_text_counts,
        "first_appearance": first_appearance,
        "missing_in_bib": missing_in_bib,
        "uncited_in_bib": uncited_in_bib,
        "missing_seq": missing_seq,
        "citation_occurrences": citation_occurrences,
    }


def main():
    draft_text = DRAFT_PATH.read_text(encoding="utf-8")
    fact_text = FACT_DOSSIER_PATH.read_text(encoding="utf-8")
    theory_text = THEORY_DOSSIER_PATH.read_text(encoding="utf-8")
    corpus_text = extract_docx_text(CORPUS_DOCX_PATH)

    body_text, bib_text = split_draft_body_and_bib(draft_text)

    draft_body_tokens = tokenize_with_lines(body_text)
    draft_full_tokens = tokenize_with_lines(draft_text)
    corpus_tokens = tokenize(corpus_text)
    fact_tokens = tokenize(fact_text)
    theory_tokens = tokenize(theory_text)

    print("=" * 80)
    print("0. CORPUS & DRAFT BASIC METRICS")
    print("=" * 80)
    print(f"Draft full tokens: {len(draft_full_tokens)}")
    print(f"Draft body tokens (no bib): {len(draft_body_tokens)}")
    print(f"Draft body raw chars: {len(body_text)}")
    print(f"Corpus (P1-P10) tokens: {len(corpus_tokens)}")
    print(f"Corpus (P1-P10) chars: {len(corpus_text)}")
    print(f"Fact dossier tokens: {len(fact_tokens)}")
    print(f"Theory dossier tokens: {len(theory_tokens)}")

    print("\n" + "=" * 80)
    print("1. SELF-PLAGIARISM CHECK VS 336-PAGE CORPUS (media_1795976607662_6ef4757a.docx)")
    print("=" * 80)
    for n in (4, 5, 6):
        ref_set = build_ngram_set(corpus_tokens, n)
        matches, spans = find_matching_ngrams_with_spans(draft_body_tokens, ref_set, n)
        print(f"\n--- Corpus {n}-gram matches (Body only): {len(matches)} n-grams, {len(spans)} contiguous spans ---")
        for ls, le, length, phrase in spans:
            print(f"  [L{ls}-L{le}, {length} words]: {phrase}")
        # Also check full draft including bibliography
        matches_full, spans_full = find_matching_ngrams_with_spans(draft_full_tokens, ref_set, n)
        extra_bib = len(matches_full) - len(matches)
        if extra_bib > 0:
            print(f"  (Additional {extra_bib} {n}-grams in bibliography)")

    print("\n" + "=" * 80)
    print("2A. CLOSE PARAPHRASE CHECK VS fact_dossier.md (Body only)")
    print("=" * 80)
    for n in (5, 6):
        ref_set = build_ngram_set(fact_tokens, n)
        matches, spans = find_matching_ngrams_with_spans(draft_body_tokens, ref_set, n)
        print(f"\n--- fact_dossier.md {n}-gram matches: {len(matches)} n-grams, {len(spans)} contiguous spans ---")
        for ls, le, length, phrase in spans:
            print(f"  [L{ls}-L{le}, {length} words]: {phrase}")
    # Also count 4-grams for info
    ref4 = build_ngram_set(fact_tokens, 4)
    m4, s4 = find_matching_ngrams_with_spans(draft_body_tokens, ref4, 4)
    print(f"\n--- fact_dossier.md 4-gram summary: {len(m4)} n-grams, {len(s4)} contiguous spans ---")

    print("\n" + "=" * 80)
    print("2B. CLOSE PARAPHRASE CHECK VS theory_dossier.md (Body only)")
    print("=" * 80)
    for n in (5, 6):
        ref_set = build_ngram_set(theory_tokens, n)
        matches, spans = find_matching_ngrams_with_spans(draft_body_tokens, ref_set, n)
        print(f"\n--- theory_dossier.md {n}-gram matches: {len(matches)} n-grams, {len(spans)} contiguous spans ---")
        for ls, le, length, phrase in spans:
            print(f"  [L{ls}-L{le}, {length} words]: {phrase}")
    ref4t = build_ngram_set(theory_tokens, 4)
    m4t, s4t = find_matching_ngrams_with_spans(draft_body_tokens, ref4t, 4)
    print(f"\n--- theory_dossier.md 4-gram summary: {len(m4t)} n-grams, {len(s4t)} contiguous spans ---")

    # Combined unique 5-gram and 6-gram coverage across both dossiers
    for n in (5, 6):
        combined_ref = build_ngram_set(fact_tokens, n) | build_ngram_set(theory_tokens, n)
        matches, spans = find_matching_ngrams_with_spans(draft_body_tokens, combined_ref, n)
        matched_token_indices = set()
        for idx, _, _ in matches:
            for k in range(idx, idx + n):
                matched_token_indices.add(k)
        pct = 100.0 * len(matched_token_indices) / len(draft_body_tokens)
        print(f"\nCombined dossiers {n}-gram overlap: {len(matches)} n-grams, {len(spans)} spans, {len(matched_token_indices)}/{len(draft_body_tokens)} tokens ({pct:.2f}%)")

    print("\n" + "=" * 80)
    print("3. INTERNAL REPETITIONS INSIDE DRAFT (Body only, 5-grams & 6-grams)")
    print("=" * 80)
    for n in (5, 6):
        repeats = find_internal_repeats(draft_body_tokens, n)
        print(f"\n--- Internal repeating {n}-grams: {len(repeats)} unique ---")
        for ng, locs in sorted(repeats.items(), key=lambda x: (-len(x[1]), x[1][0][1])):
            lines_str = ", ".join(f"L{ln}" for _, ln in locs)
            print(f"  ({len(locs)}x @ {lines_str}): {' '.join(ng)}")

    print("\n" + "=" * 80)
    print("4. DIRECT QUOTES ANALYSIS (Body only, excluding bibliography)")
    print("=" * 80)
    qinfo = analyze_quotes(body_text)
    print(f"Main text (stripped md, no bib): {qinfo['total_words']} words, {qinfo['total_chars_with_spaces']} chars (with spaces), {qinfo['total_chars_no_spaces']} chars (no spaces)")
    print(f"Total «...» items: {len(qinfo['guillemets'])}")
    total_q_words = sum(x[3] for x in qinfo["guillemets"])
    total_q_chars = sum(x[2] for x in qinfo["guillemets"])
    print(f"ALL «...» combined (including scare quotes/terms): {total_q_words} words ({100*total_q_words/qinfo['total_words']:.2f}%), {total_q_chars} chars ({100*total_q_chars/qinfo['total_chars_with_spaces']:.2f}% with spaces, {100*total_q_chars/qinfo['total_chars_no_spaces']:.2f}% no spaces)")
    print("\nList of ALL «...» occurrences:")
    for lineno, q, clen, wlen in qinfo["guillemets"]:
        print(f"  L{lineno:3d} ({wlen:2d} w, {clen:3d} ch): «{q}»")
    if qinfo["straight_quotes"]:
        print("\nStraight double quotes occurrences:")
        for lineno, q, clen, wlen in qinfo["straight_quotes"]:
            print(f"  L{lineno:3d} ({wlen:2d} w, {clen:3d} ch): \"{q}\"")

    # Classify verbatim/direct quotes from external sources (>=4 words or explicit attribution)
    # Specifically identify true verbatim citations vs short scare-quote terms
    direct_quotes_lines_substrings = [
        (88, "mBridge не является „мостом БРИКС“"),
        (94, "...здесь нет конкуренции с депозитами, здесь нет риска какого-то массового оттока ликвидности..."),
        (94, "не нужен ни физическому лицу, ни банку"),
        (120, "стейблкоины демонстрируют неудовлетворительные результаты при оценке по трем тестам на роль основы денежной системы"),
        (130, "Гипотетически такие риски могли бы возникнуть в случае значительного оттока ликвидности из безналичных рублей в цифровой рубль"),
    ]
    dq_words = 0
    dq_chars_ws = 0
    dq_chars_ns = 0
    print("\nTrue direct quotes from external sources:")
    for ln, qtext in direct_quotes_lines_substrings:
        w = len(re.findall(r"[А-Яа-яЁёA-Za-z0-9]+", qtext))
        c_ws = len(qtext)
        c_ns = len(re.sub(r"\s+", "", qtext))
        dq_words += w
        dq_chars_ws += c_ws
        dq_chars_ns += c_ns
        print(f"  L{ln:3d} ({w:2d} w, {c_ws:3d} ch): «{qtext}»")
    print(f"TOTAL TRUE DIRECT QUOTES: {dq_words} words ({100*dq_words/qinfo['total_words']:.2f}% of words), {dq_chars_ws} chars with spaces ({100*dq_chars_ws/qinfo['total_chars_with_spaces']:.2f}%), {dq_chars_ns} chars no spaces ({100*dq_chars_ns/qinfo['total_chars_no_spaces']:.2f}%)")

    print("\n" + "=" * 80)
    print("5. CITATION INTEGRITY CHECK [1]–[N]")
    print("=" * 80)
    cinfo = analyze_citations(body_text, bib_text)
    print(f"Bibliography entries count: {cinfo['bib_count']}")
    print(f"Distinct cited numbers in text: {len(cinfo['in_text_counts'])}")
    print(f"Total citation references in text: {sum(cinfo['in_text_counts'].values())}")
    print(f"Missing in bibliography (dangling citations): {cinfo['missing_in_bib']}")
    print(f"Uncited in bibliography (unused sources): {cinfo['uncited_in_bib']}")
    print(f"Missing sequence numbers in bibliography: {cinfo['missing_seq']}")
    print("\nCitation frequency & first appearance:")
    for num in sorted(cinfo["bib_entries"].keys()):
        cnt = cinfo["in_text_counts"].get(num, 0)
        fa = cinfo["first_appearance"].get(num, None)
        print(f"  [{num:2d}] cited {cnt}x (first L{fa}): {cinfo['bib_entries'][num][:85]}")


if __name__ == "__main__":
    main()
