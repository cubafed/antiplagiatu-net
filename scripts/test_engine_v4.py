#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit-тесты для antiplagiat-ru-engine v4.0 (в дополнение к test_engine_v3.py):
  - doc_reader: живые DOCX/PDF, w:color="auto", белый на тёмном vs белый на белом, w:vanish, микрошрифт.
  - semantics: Tier 1 TF-IDF (раздельный IDF), редкие EN↔RU якоря, чанкинг >200w,
    Tier 2 local_files_only fallback без падения.
  - blueprint_tools: валидация, дубликаты ID, битые cross_links, >=5 одинаковых входов, рендер MD.
  - parse_antiplagiat_report.merge_reports: дедупликация с максимальным приоритетом P0 > P1 > SKIP.
"""
import json
import pathlib
import sys
import tempfile
import unittest
import zipfile

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
PACK_DIR = SCRIPTS_DIR.parent
sys.path.insert(0, str(SCRIPTS_DIR))

import blueprint_tools as bt  # noqa: E402
import doc_reader as dr  # noqa: E402
import parse_antiplagiat_report as pr  # noqa: E402
import semantics as sem  # noqa: E402


class TestAntiplagiatEngineV4(unittest.TestCase):
    def test_doc_reader_hidden_layers_and_white_on_dark(self):
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            # Белый текст на тёмном фоне -> НЕ ошибка!
            '<w:p><w:pPr><w:shd w:val="clear" w:fill="1A2B3C"/></w:pPr>'
            '<w:r><w:rPr><w:color w:val="FFFFFF"/></w:rPr><w:t>Заголовок таблицы</w:t></w:r></w:p>'
            # Белый текст на белом фоне -> ОШИБКА
            '<w:p><w:r><w:rPr><w:color w:val="FEFEFE"/></w:rPr><w:t>скрытый текст</w:t></w:r></w:p>'
            # w:vanish -> ОШИБКА
            '<w:p><w:r><w:rPr><w:vanish/></w:rPr><w:t>невидимый прогон</w:t></w:r></w:p>'
            # Микрошрифт (w:sz=6 => 3pt) -> ОШИБКА
            '<w:p><w:r><w:rPr><w:sz w:val="6"/></w:rPr><w:t>мелкий</w:t></w:r></w:p>'
            # Надстрочный индекс (w:sz=8, superscript) -> НЕ ошибка
            '<w:p><w:r><w:rPr><w:sz w:val="8"/><w:vertAlign w:val="superscript"/></w:rPr><w:t>12</w:t></w:r></w:p>'
            # w:color="auto" -> не падает
            '<w:p><w:r><w:rPr><w:color w:val="auto"/></w:rPr><w:t>Обычный</w:t></w:r><w:r><w:t> текст</w:t></w:r></w:p>'
            '</w:body></w:document>'
        )
        with tempfile.TemporaryDirectory() as td:
            dx = pathlib.Path(td) / "t.docx"
            with zipfile.ZipFile(dx, "w") as z:
                z.writestr("word/document.xml", xml)
            txt, warns, meta = dr.read_docx(dx)
            types = sorted(w["type"] for w in warns)
            self.assertEqual(types, ["docx_microtext", "docx_vanish", "docx_white_text"])
            self.assertIn("Обычный текст", txt)
            self.assertFalse(meta["has_styles_xml"])

    def test_doc_reader_live_article_and_corpus(self):
        art_dx = PACK_DIR / "article/article_shcherbakov.docx"
        art_pdf = PACK_DIR / "article/article_shcherbakov.pdf"
        corpus = PACK_DIR / "corpus/shcherbakov_corpus_336p.docx"
        if art_dx.exists():
            txt, warns, meta = dr.read_docx(art_dx)
            self.assertTrue(meta["has_styles_xml"])
            self.assertEqual(meta["tables"], 2)
            self.assertEqual(warns, [])
            self.assertGreater(len(txt), 30000)
        if art_pdf.exists():
            txt, warns, meta = dr.read_pdf(art_pdf)
            self.assertEqual(txt.count("\u2010"), 0)
            self.assertEqual(warns, [])
        if corpus.exists():
            txt, _, meta = dr.read_docx(corpus)
            self.assertGreater(len(txt), 500000)

    def test_semantics_tier1_and_chunking_and_fallback(self):
        # Чанкинг длинного абзаца
        long_p = " ".join(f"слово{i}" for i in range(450))
        chunks = sem.chunk_text(long_p, max_words=200, overlap=40)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertLessEqual(max(len(c.split()) for c in chunks), 200)

        # Tier 1 TF-IDF + редкие EN-RU якоря
        refs = [
            "According to the report published on 31.10.2024 regarding eNaira in Nigeria, exactly 98.5% of wallets remained inactive while mBridge processed 55.2% of cross-border volume.",
            "Completely unrelated English text about agricultural harvests and wheat production in northern regions during winter seasons without financial indicators.",
        ]
        query = [(
            10,
            "Согласно отчёту от 31.10.2024 по проекту eNaira в Нигерии, ровно 98,5% кошельков оставались неактивными, тогда как mBridge обеспечил 55,2% объёма расчётов.",
        )]
        _, anc_hits = sem.run_tier1_tfidf(query, "en_doc", refs)
        self.assertEqual(len(anc_hits), 1)
        self.assertGreaterEqual(anc_hits[0]["shared_count"], 4)

        # Tier 2 fallback при несуществующей локальной модели (не падает)
        old_dir = sem.CACHE_DIR
        try:
            with tempfile.TemporaryDirectory() as td:
                sem.CACHE_DIR = pathlib.Path(td) / "empty_cache"
                hits, status = sem.run_tier2_fastembed(
                    query, "en_doc", refs, ref_sha="abc123",
                    model_name="intfloat/nonexistent-e5-test",
                    allow_download=False,
                )
                self.assertIsNone(hits)
                self.assertTrue(len(status) > 0)
        finally:
            sem.CACHE_DIR = old_dir

    def test_blueprint_validate_and_render(self):
        good = {
            "schema": "blueprint/1.0",
            "title": "Тестовая статья",
            "target_words": 200,
            "disputes": ["Автор А vs Автор Б по ставке 5%"],
            "cross_links": [["P1.2", "P1.1"]],
            "sections": [{
                "id": "S1", "title": "1. Введение", "budget_words": 200,
                "paragraphs": [
                    {"id": "P1.1", "entry": "F", "exit": "FACT", "target_words": 95, "task": "Старт с цифры"},
                    {"id": "P1.2", "entry": "Q", "exit": "CONCLUSION", "target_words": 105, "task": "Разбор спора"},
                ],
            }],
        }
        errs, warns = bt.validate_blueprint(good)
        self.assertEqual(errs, [])
        self.assertEqual(warns, [])
        md = bt.render_blueprint_md(good)
        self.assertIn("`P1.1`", md)
        self.assertIn("Автор А vs Автор Б", md)

        bad = {
            "schema": "blueprint/1.0",
            "target_words": 500,
            "cross_links": [["P1.1", "P9.9"]],
            "sections": [{
                "id": "S1", "budget_words": 100,
                "paragraphs": [
                    {"id": "P1.1", "entry": "F", "exit": "FACT", "target_words": 80, "task": "a"},
                    {"id": "P1.1", "entry": "F", "exit": "FACT", "target_words": 80, "task": "dup"},
                    {"id": "P1.3", "entry": "F", "exit": "FACT", "target_words": 80, "task": "c"},
                    {"id": "P1.4", "entry": "F", "exit": "FACT", "target_words": 80, "task": "d"},
                    {"id": "P1.5", "entry": "F", "exit": "FACT", "target_words": 80, "task": "e"},
                ],
            }],
        }
        errs, warns = bt.validate_blueprint(bad)
        self.assertTrue(any("Дубликат ID" in e for e in errs))
        self.assertTrue(any("Битая cross_link" in e for e in errs))
        self.assertTrue(any("Экстремальная монотонность" in w for w in warns))

    def test_merge_reports_priority_dedup(self):
        full = {
            "pdf": "full.pdf", "pages": 10, "suspicious_flag": False,
            "summary_metrics": {"оригинальность": 85.0},
            "fragments": [
                {"page": 2, "source_line": 20, "category": "ai_weak", "priority": "SKIP", "text": "фрагмент один"},
                {"page": 3, "source_line": 30, "category": "borrowing", "priority": "P0", "text": "заимствование два"},
            ],
        }
        ai = {
            "pdf": "ai.pdf", "pages": 10, "suspicious_flag": True, "ai_model_version": "1.9.2",
            "summary_metrics": {"ии_контент": 14.0},
            "fragments": [
                {"page": 2, "source_line": 20, "category": "ai_strong", "priority": "P0", "text": "фрагмент один"},
            ],
        }
        merged = pr.merge_reports(full, ai)
        self.assertTrue(merged["suspicious_flag"])
        self.assertEqual(merged["ai_model_version"], "1.9.2")
        self.assertEqual(len(merged["fragments"]), 2)
        l20 = [f for f in merged["fragments"] if f["source_line"] == 20][0]
        self.assertEqual(l20["priority"], "P0")
        self.assertEqual(l20["category"], "ai_strong")


if __name__ == "__main__":
    unittest.main(verbosity=2)
