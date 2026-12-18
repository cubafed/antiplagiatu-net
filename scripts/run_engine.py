#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
run_engine.py — единый CLI движка antiplagiat-ru-engine v4.0.

Подкоманды:
  audit          <file.md|.docx|.pdf>  Полный аудит (doc_reader + гейт v3.1 + семантика Tier 1/2 + опц. --style shcherbakov)
  repair         <full.pdf>            Разбор 1 или 2 PDF-отчётов (--ai-pdf, --source-md, --dump-colors, --save-config)
  diff           <before.md> <after.md> Контроль SKIP-абзацев, цифр, дат, цитат и ссылок [1]..[N]
  blueprint      <blueprint.json>      Валидация argument_blueprint.json + авто-рендер Markdown (--render-md)
  download-model                       Одноразовая загрузка ONNX-модели fastembed в ~/.cache/fastembed
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import antiplagiat_pipeline as ap  # noqa: E402
import blueprint_tools as bt  # noqa: E402
import diff_guard as dg  # noqa: E402
import doc_reader as dr  # noqa: E402
import parse_antiplagiat_report as pr  # noqa: E402
import semantics as sem  # noqa: E402


def cmd_audit(args):
    src = args.article
    raw_text, hidden_warnings, doc_meta = dr.read_document(src)
    print(f"=== DOCUMENT READER: {src.name} ({doc_meta}) ===")
    if hidden_warnings:
        print(f"  ERROR hidden-layer triggers ({len(hidden_warnings)}):")
        for hw in hidden_warnings[:10]:
            print(f"    - {hw}")
    else:
        print("  OK: 0 hidden-layer triggers (vanish / white-on-white / microtext / offpage).")

    tmp_md = None
    gate_path = src
    if src.suffix.lower() in (".docx", ".pdf"):
        tf = tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8")
        tf.write(raw_text)
        tf.close()
        tmp_md = Path(tf.name)
        gate_path = tmp_md

    try:
        rep = ap.run_gate(
            article_path=gate_path,
            corpus_path=args.corpus,
            dossier_paths=args.dossiers or [],
            baseline_path=args.baseline,
            show_outline=args.show_outline,
            use_lemma=not args.no_lemma,
            strict_lemma=args.strict_lemma,
        )
    finally:
        if tmp_md and tmp_md.exists():
            tmp_md.unlink(missing_ok=True)

    rep["doc_reader"] = {"meta": doc_meta, "hidden_warnings": hidden_warnings}
    if hidden_warnings:
        rep["errors"] += len(hidden_warnings)
        rep["result"] = "FAIL"

    # Семантический контур (Tier 1 TF-IDF + редкие EN↔RU якоря + Tier 2 fastembed E5)
    if args.semantic != "off" and (args.corpus or args.dossiers):
        body, _ = ap.split_body_and_bib(raw_text)
        q_paras = ap.extract_prose_paragraphs(body)
        refs = []
        if args.corpus and args.corpus.exists() and not args.no_corpus_semantic:
            c_txt, _, _ = dr.read_document(args.corpus)
            refs.append(("CORPUS", c_txt, sem.sha256_short(args.corpus)))
        for d in (args.dossiers or []):
            if d.exists():
                refs.append((d.name, d.read_text(encoding="utf-8", errors="replace"), sem.sha256_short(d)))

        tok_fn = (lambda t: ap.lemmatize_tokens(ap.tokenize(t), drop_stopwords=True, use_lemma=True)) if (not args.no_lemma and ap._MORPH is not None) else None
        sem_rep = sem.analyze_semantics(
            q_paras,
            refs,
            tok_fn=tok_fn,
            enable_tier2=(args.semantic in ("auto", "tier2")),
            allow_download=args.allow_download,
            tfidf_threshold=args.tfidf_threshold,
            e5_threshold=args.e5_threshold,
        )
        rep["semantics"] = sem_rep
        print("\n[11] SEMANTIC & CROSS-LINGUAL CHECK (v4.0 Tier 1 TF-IDF + Tier 2 E5)")
        print(f"  Tier 2 (fastembed E5) status: {sem_rep['tier2_status']}")
        if sem_rep["tier1_tfidf"]:
            print(f"  WARN Tier 1 TF-IDF hits ({len(sem_rep['tier1_tfidf'])}, threshold={args.tfidf_threshold}):")
            for h in sem_rep["tier1_tfidf"][:5]:
                print(f"    - L{h['line']} vs {h['source']}: cos={h['score']} | «{h['ref_preview'][:90]}...»")
        else:
            print(f"  OK Tier 1 TF-IDF: 0 hits >= {args.tfidf_threshold}")
        if sem_rep["en_ru_anchors"]:
            print(f"  WARN EN↔RU rare anchor hits ({len(sem_rep['en_ru_anchors'])}):")
            for h in sem_rep["en_ru_anchors"][:5]:
                print(f"    - L{h['line']} vs {h['source']}: {h['shared_count']} anchors {h['anchors'][:6]}")
        else:
            print("  OK EN↔RU anchors: 0 hits >= 3 rare anchors")
        if sem_rep["tier2_e5"]:
            print(f"  WARN Tier 2 fastembed E5 hits ({len(sem_rep['tier2_e5'])}, threshold={args.e5_threshold}):")
            for h in sem_rep["tier2_e5"][:5]:
                print(f"    - L{h['line']} vs {h['source']}: cos={h['score']} | «{h['ref_preview'][:90]}...»")
        elif sem_rep["tier2_status"] == "ok":
            print(f"  OK Tier 2 fastembed E5: 0 hits >= {args.e5_threshold}")

    # Опциональная стилометрия Г. А. Щербакова
    if args.style == "shcherbakov":
        import verify_shcherbakov_style as vs
        sres = vs.evaluate_text(raw_text, check_corpus_overlap=bool(args.corpus), corpus_path=args.corpus)
        rep["style_shcherbakov"] = sres
        print(f"\n[STYLE] Shcherbakov verifier: {sres['score']}/100 | corpus_checked={sres['corpus_checked']} | issues={len(sres['issues'])}")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nUnified JSON report saved: {args.json_out}")

    print(f"\n=== FINAL v4.0 VERDICT: {rep['result']} (errors={rep['errors']}, warnings={rep['warnings']}) ===")
    sys.exit(0 if rep["errors"] == 0 else 1)


def cmd_repair(args):
    rules = dict(pr.DEFAULT_COLOR_RULES)
    if args.config and args.config.exists():
        rules.update(json.loads(args.config.read_text(encoding="utf-8")))
    data = pr.parse_pdf(args.pdf, rules=rules, dump_colors=args.dump_colors, source_md=args.source_md)
    if args.ai_pdf:
        ai_data = pr.parse_pdf(args.ai_pdf, rules=rules, dump_colors=args.dump_colors, source_md=args.source_md)
        data = pr.merge_reports(data, ai_data)
    print(f"Parsed: {args.pdf.name} ({data['pages']} pages) | suspicious={data['suspicious_flag']} | metrics={data['summary_metrics']}")
    print(f"Fragments: {data['fragment_counts']}")
    if args.dump_colors:
        print("\n--- COLOR HISTOGRAM ---")
        for row in data.get("color_histogram", []):
            print(f"  {row['hex']} | words={row['words']:4d} | hsv={row['hsv']} | guessed={row['guessed']} | sample='{row['sample_word']}'")
    if args.save_config:
        args.save_config.parent.mkdir(parents=True, exist_ok=True)
        args.save_config.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"Color config saved: {args.save_config}")
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(pr.render_surgical_md(data), encoding="utf-8")
        print(f"Surgical plan saved: {args.out_md}")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"JSON saved: {args.json_out}")


def cmd_diff(args):
    res = dg.run_diff_guard(args.before, args.after, args.plan)
    print(f"SURGICAL DIFF: {res['status']} | modified={res['modified_count']} added={res['added_count']} removed={res['removed_count']}")
    if res["missing_numbers"]:
        print(f"  ERROR missing numbers: {res['missing_numbers'][:20]}")
    if res["missing_quotes"]:
        print(f"  ERROR altered/missing quotes: {len(res['missing_quotes'])}")
    if res["missing_citations"]:
        print(f"  ERROR missing citations: {res['missing_citations']}")
    if res["unintended_edits"]:
        for u in res["unintended_edits"]:
            print(f"  WARN L{u['before_line']} ({u['reason']}): {u['preview']}...")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    if res["errors"] > 0 or (args.strict and res["warnings"] > 0):
        sys.exit(1)


def cmd_blueprint(args):
    data = json.loads(args.blueprint_json.read_text(encoding="utf-8"))
    errors, warnings = bt.validate_blueprint(data)
    print(f"BLUEPRINT CHECK: {'PASS' if not errors else 'FAIL'} | errors={len(errors)} warnings={len(warnings)}")
    for e in errors:
        print(f"  ERROR: {e}")
    for w in warnings:
        print(f"  WARN: {w}")
    if args.render_md and not errors:
        args.render_md.parent.mkdir(parents=True, exist_ok=True)
        args.render_md.write_text(bt.render_blueprint_md(data), encoding="utf-8")
        print(f"Rendered Markdown: {args.render_md}")
    if errors:
        sys.exit(1)


def cmd_download_model(args):
    print(f"Downloading {args.model} to {sem.CACHE_DIR} (HF_HUB_DISABLE_XET=1)...")
    cdir = sem.download_model(model_name=args.model)
    print(f"OK: model cached in {cdir}")


def main():
    p = argparse.ArgumentParser(description="Antiplagiat.ru / VUZ Engine CLI v4.0")
    sub = p.add_subparsers(dest="cmd", required=True)

    pa = sub.add_parser("audit", help="Full audit of .md/.docx/.pdf")
    pa.add_argument("article", type=Path)
    pa.add_argument("--corpus", type=Path, default=None)
    pa.add_argument("--dossiers", type=Path, nargs="*", default=[])
    pa.add_argument("--baseline", type=Path, default=None)
    pa.add_argument("--style", choices=["none", "shcherbakov"], default="none")
    pa.add_argument("--semantic", choices=["auto", "tier1", "tier2", "off"], default="auto")
    pa.add_argument("--no-corpus-semantic", action="store_true", help="Run semantics only on dossiers (faster)")
    pa.add_argument("--allow-download", action="store_true")
    pa.add_argument("--tfidf-threshold", type=float, default=0.48)
    pa.add_argument("--e5-threshold", type=float, default=0.78)
    pa.add_argument("--show-outline", action="store_true")
    pa.add_argument("--no-lemma", action="store_true")
    pa.add_argument("--strict-lemma", action="store_true")
    pa.add_argument("--json-out", type=Path, default=None)
    pa.set_defaults(func=cmd_audit)

    prp = sub.add_parser("repair", help="Parse 1 or 2 Antiplagiat PDF reports")
    prp.add_argument("pdf", type=Path)
    prp.add_argument("--ai-pdf", type=Path, default=None, help="Optional separate AI-content PDF report to merge")
    prp.add_argument("--source-md", type=Path, default=None)
    prp.add_argument("--config", type=Path, default=None)
    prp.add_argument("--save-config", type=Path, default=None)
    prp.add_argument("--dump-colors", action="store_true")
    prp.add_argument("--out-md", type=Path, default=None)
    prp.add_argument("--json-out", type=Path, default=None)
    prp.set_defaults(func=cmd_repair)

    pd = sub.add_parser("diff", help="Verify surgical edit safety")
    pd.add_argument("before", type=Path)
    pd.add_argument("after", type=Path)
    pd.add_argument("--plan", type=Path, default=None)
    pd.add_argument("--strict", action="store_true")
    pd.add_argument("--json-out", type=Path, default=None)
    pd.set_defaults(func=cmd_diff)

    pb = sub.add_parser("blueprint", help="Validate argument_blueprint.json & render Markdown")
    pb.add_argument("blueprint_json", type=Path)
    pb.add_argument("--render-md", type=Path, default=None)
    pb.set_defaults(func=cmd_blueprint)

    pdm = sub.add_parser("download-model", help="Download fastembed ONNX model to ~/.cache/fastembed")
    pdm.add_argument("--model", default=sem.DEFAULT_MODEL)
    pdm.set_defaults(func=cmd_download_model)

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
