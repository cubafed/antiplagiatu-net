#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Unit-тесты для движка antiplagiat-ru-engine v3.0:
  1. Лемматизация (pymorphy3): совпадение разных падежей/чисел в лемма-шинглах.
  2. Гейт antiplagiat_pipeline.py: сохранение данн*/указанн*, бан не-X-а-Y,
     гомоглифов, симметричных зачинов и точных 6-грамм.
  3. Парсер полного PDF-отчёта parse_antiplagiat_report.py: синтетический PDF
     со сводкой, таблицей источников и 5 цветами подсветки (вкл. 3 уровня ИИ v.1.9.2).
"""
import importlib.util
import pathlib
import sys
import tempfile
import unittest

SCRIPTS_DIR = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

import antiplagiat_pipeline as ap  # noqa: E402
import parse_antiplagiat_report as pr  # noqa: E402
import verify_shcherbakov_style as vs  # noqa: E402


class TestAntiplagiatEngineV3(unittest.TestCase):
    def test_lemmatization_catches_case_changes(self):
        if ap._MORPH is None:
            self.skipTest("pymorphy3 not installed")
        t1 = ap.lemmatize_tokens(ap.tokenize("Программист написал сложный код для финансового банка"))
        t2 = ap.lemmatize_tokens(ap.tokenize("Программисты написали сложные коды финансовых банков"))
        self.assertEqual(t1, t2)
        s1 = ap.ngrams_set(t1, 5)
        s2 = ap.ngrams_set(t2, 5)
        self.assertTrue(len(s1 & s2) >= 1)

    def test_gate_rules_and_shcherbakov_anaphors(self):
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td) / "clean.md"
            p.write_text(
                "# Тестовая статья\n\n"
                "## Введение\n\n"
                "Указанный процесс отражает устойчивую динамику мировых расчетов в 2020-2026 гг. "
                "В свою очередь, данные изменения затрагивают ресурсную базу кредитных организаций. "
                "Подобные ограничения требуют взвешенной оценки регулятора [1].\n\n"
                "## Список источников\n\n"
                "1. *Тест.* Пример источника. 2026.\n",
                encoding="utf-8",
            )
            rep = ap.run_gate(p, quiet=True)
            self.assertEqual(rep["result"], "PASS")
            self.assertGreater(rep["shcherbakov_anaphors_1k"], 5.0)

            bad = pathlib.Path(td) / "bad.md"
            bad.write_text(
                "# Плохой текст\n\n"
                "Первую группу проблем образуют не только риски, но и ошибки. Слово с pазным алфавитом.\n\n"
                "Вторая группа проблем включает иные факторы.\n",
                encoding="utf-8",
            )
            rep_bad = ap.run_gate(bad, quiet=True)
            self.assertEqual(rep_bad["result"], "FAIL")
            self.assertTrue(len(rep_bad["safety"]["homoglyphs"]) >= 1)
            self.assertTrue(len(rep_bad["strict_violations"]) >= 1)
            self.assertTrue(len(rep_bad["symmetry_violations"]) >= 1)

    def test_style_verifier_missing_corpus_flag(self):
        res = vs.evaluate_text("Короткий текст.", check_corpus_overlap=True, corpus_path="/tmp/nonexistent_corpus_xyz.docx")
        self.assertFalse(res["corpus_checked"])

    def test_synthetic_pdf_report_parser(self):
        if pr.fitz is None:
            self.skipTest("PyMuPDF (fitz) not installed")
        fitz = pr.fitz
        with tempfile.TemporaryDirectory() as td:
            pdf_path = pathlib.Path(td) / "mock_antiplagiat.pdf"
            doc = fitz.open()
            # Page 1: Summary & sources
            p1 = doc.new_page()
            p1.insert_text((50, 60), "Отчет о проверке на заимствования", fontname="helv", fontsize=14)
            # Use ASCII + standard Cyrillic-safe font if available, or test color spans directly
            font_path = "/System/Library/Fonts/Supplemental/Arial.ttf"
            has_arial = pathlib.Path(font_path).exists()
            fn = "arial" if has_arial else "helv"
            if has_arial:
                p1.insert_font(fontname="arial", fontfile=font_path)
                p1.insert_text((50, 100), "Оригинальность: 78,4%", fontname=fn, fontsize=11)
                p1.insert_text((50, 120), "Заимствования: 14,2%", fontname=fn, fontsize=11)
                p1.insert_text((50, 140), "Самоцитирование: 0%", fontname=fn, fontsize=11)
                p1.insert_text((50, 160), "Цитирование: 7,4%", fontname=fn, fontsize=11)
                p1.insert_text((50, 180), "Сгенерированный текст: 12,5%", fontname=fn, fontsize=11)
                p1.insert_text((50, 210), "1 8,5% eLIBRARY Статья о цифровых валютах", fontname=fn, fontsize=10)
                p1.insert_text((50, 230), "2 5,7% Модуль поиска перефразирований Интернет Обзор рынка", fontname=fn, fontsize=10)

            # Page 2: Highlighted blocks (5 categories)
            p2 = doc.new_page()
            if has_arial:
                p2.insert_font(fontname="arial", fontfile=font_path)

            samples = [
                (80, (1.0, 0.55, 0.2), "Orange borrowing sample phrase detected here", "borrowing"),
                (120, (0.65, 0.20, 0.90), "Bright purple strong AI fragment counted", "ai_strong"),
                (160, (0.86, 0.68, 0.96), "Light purple moderate AI advisory block", "ai_moderate"),
                (200, (0.95, 0.87, 0.98), "Very pale purple weak AI minor hit", "ai_weak"),
                (240, (0.55, 0.92, 0.55), "Green quote properly cited fragment", "citation"),
                (280, (1.0, 0.96, 0.45), "Yellow self citation fragment here", "self_citation"),
            ]
            for y, rgb, txt, _ in samples:
                rect = fitz.Rect(48, y - 12, 420, y + 4)
                p2.draw_rect(rect, color=None, fill=rgb)
                p2.insert_text((50, y), txt, fontname="helv", fontsize=11, color=(0, 0, 0))

            doc.save(str(pdf_path))
            doc.close()

            parsed = pr.parse_pdf(pdf_path, dump_colors=True)
            cats = {f["category"] for f in parsed["fragments"]}
            self.assertIn("borrowing", cats)
            self.assertIn("ai_strong", cats)
            self.assertIn("ai_moderate", cats)
            self.assertIn("citation", cats)
            self.assertIn("self_citation", cats)

            p0 = [f for f in parsed["fragments"] if f["priority"] == "P0"]
            self.assertEqual(len(p0), 2)

            if has_arial:
                self.assertAlmostEqual(parsed["summary_metrics"]["оригинальность"], 78.4)
                self.assertAlmostEqual(parsed["summary_metrics"]["заимствования"], 14.2)
                self.assertAlmostEqual(parsed["summary_metrics"]["цитирование"], 7.4)
                self.assertAlmostEqual(parsed["summary_metrics"]["ии_контент"], 12.5)
                self.assertEqual(parsed["sources_count"], 2)
                self.assertEqual(parsed["sources"][0]["module"], "eLIBRARY")
                self.assertEqual(parsed["sources"][1]["module"], "Модуль поиска перефразирований")

            md = pr.render_surgical_md(parsed)
            self.assertIn("P0 — Обязательная правка", md)
            self.assertIn("Orange borrowing sample", md)

    def test_v31_metadata_heuristics_and_reordering(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            art = tdp / "art.md"
            dos = tdp / "dos.md"
            dos.write_text(
                "Центральный банк разработал новую цифровую валюту для межбанковских расчетов.\n",
                encoding="utf-8",
            )
            art.write_text(
                "# Заголовок\n\n"
                "Ключевые слова: цифровая валюта; банковская система.\n\n"
                "Новую цифровую валюту разработал центральный банк. "
                "Причина очевидна: Регуляторы снижают издержки и видят беспрецедентный эффект, "
                "например: Россия и Багамские острова.\n",
                encoding="utf-8",
            )
            rep = ap.run_gate(art, dossier_paths=[dos], use_lemma=True)
            self.assertEqual(rep["version"], "3.1")
            self.assertNotIn("ключев", rep["soft_ai_words"])
            colon_matches = [x["match"] for x in rep["official_heuristics"]["colon_caps"]]
            self.assertIn(": Регуляторы", colon_matches)
            if rep["lemma_active"]:
                self.assertNotIn(": Россия", colon_matches)
            self.assertTrue(rep["official_heuristics"]["pompous_superlatives"])
            if rep["lemma_active"]:
                self.assertEqual(rep["shingles"][0]["lemma_6g"], 0)
                self.assertGreaterEqual(rep["shingles"][0]["reordered_lemma_6"], 1)

    def test_v31_pdf_source_md_mapping(self):
        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            src = tdp / "article.md"
            src.write_text(
                "# Заголовок\n\n"
                "Первый чистый абзац о совсем другой теме без совпадений.\n\n"
                "Второй абзац содержит Orange borrowing sample для точной проверки маппинга строк.\n",
                encoding="utf-8",
            )
            frags = [
                {"page": 2, "category": "borrowing", "priority": "P0", "hex": "#FF8040", "words": 3, "text": "Orange borrowing sample"},
            ]
            pr.map_fragments_to_source_md(frags, src)
            self.assertEqual(frags[0].get("source_line"), 5)
            self.assertEqual(frags[0].get("source_file"), "article.md")
            self.assertGreaterEqual(frags[0].get("source_score", 0), 0.7)

            # Биграммная дезамбигуация: короткий фрагмент не должен прилипнуть к длинной строке с разрозненными словами
            src2 = tdp / "article2.md"
            src2.write_text(
                "Очень длинная строка где банк и цифровой и рубль и масса и доля и много других слов идут вразброс через запятые и предлоги.\n\n"
                "Здесь точно указана цифровой рубль масса рядом в одном месте.\n",
                encoding="utf-8",
            )
            f2 = [{"text": "цифровой рубль масса"}]
            pr.map_fragments_to_source_md(f2, src2)
            self.assertEqual(f2[0].get("source_line"), 3)

    def test_v31_diff_guard_and_read_docx(self):
        import diff_guard as dg
        import json as _json
        import zipfile as _zf

        with tempfile.TemporaryDirectory() as td:
            tdp = pathlib.Path(td)
            before = tdp / "before.md"
            after = tdp / "after.md"
            plan = tdp / "plan.json"
            before.write_text(
                "# Заголовок\n\n"
                "Чистый абзац с цифрой 42% и ссылкой [1].\n\n"
                "Проблемный абзац содержит «длинную точную цитату из первоисточника» и число 98,5% [2].\n",
                encoding="utf-8",
            )
            after.write_text(
                "# Заголовок\n\n"
                "Чистый абзац с цифрой 42% и ссылкой [1].\n\n"
                "Переработанный абзац сохраняет «длинную точную цитату из первоисточника» и показатель 98,5% [2].\n",
                encoding="utf-8",
            )
            plan.write_text(
                _json.dumps({"fragments": [{"source_line": 5, "priority": "P0"}]}),
                encoding="utf-8",
            )
            res = dg.run_diff_guard(before, after, plan)
            self.assertEqual(res["status"], "CLEAN")
            self.assertEqual(res["missing_numbers"], [])
            self.assertEqual(res["missing_quotes"], [])
            self.assertEqual(res["unintended_edits"], [])

            # Повреждение цифры и правка чистого абзаца
            after_bad = tdp / "after_bad.md"
            after_bad.write_text(
                "# Заголовок\n\n"
                "Случайно поправили чистый абзац с 42% [1].\n\n"
                "Переработанный абзац потерял число [2].\n",
                encoding="utf-8",
            )
            res_bad = dg.run_diff_guard(before, after_bad, plan)
            self.assertEqual(res_bad["status"], "FAIL")
            self.assertIn("98,5%", res_bad["missing_numbers"])
            self.assertEqual(len(res_bad["missing_quotes"]), 1)
            self.assertEqual(len(res_bad["unintended_edits"]), 1)

            # read_docx_text не рвёт слова на стыке <w:r>
            dx = tdp / "sample.docx"
            xml = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                '<w:body>'
                '<w:p><w:r><w:t>циф</w:t></w:r><w:r><w:t>ровой</w:t></w:r><w:r><w:t> рубль</w:t></w:r></w:p>'
                '<w:p><w:r><w:t>второй абзац</w:t></w:r></w:p>'
                '</w:body></w:document>'
            )
            with _zf.ZipFile(dx, "w") as z:
                z.writestr("word/document.xml", xml)
            extracted = ap.read_docx_text(dx)
            self.assertIn("цифровой рубль", extracted)
            self.assertIn("\n\n", extracted)


if __name__ == "__main__":
    unittest.main(verbosity=2)
