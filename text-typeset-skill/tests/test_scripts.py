# -*- coding: utf-8 -*-
"""标准库回归测试；不生成或提交正式案例结果。"""

import copy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def load_script(name):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


text = load_script("text.py")
finalize = load_script("finalize_audit.py")


class TextHelperTests(unittest.TestCase):
    def test_representative_unit_suggestions_are_concrete(self):
        cases = {"ug": "μg", "25 oC": "25 °C", "m/s2": "m/s²"}
        for source, wanted in cases.items():
            with self.subTest(source=source):
                self.assertEqual(text.fix_units(source)[0]["suggestion"], wanted)

    def test_scientific_notation_uses_all_superscript_digits(self):
        issue = text.fix_units("x10-16")[0]
        self.assertEqual(issue["suggestion"], "×10⁻¹⁶")

    def test_correct_units_and_ng_do_not_trigger(self):
        for source in ("ng", "μg/mL", "25 °C", "m/s²", "×10⁻⁶"):
            with self.subTest(source=source):
                self.assertEqual(text.fix_units(source), [])

    def test_verify_is_exact_for_unicode_and_language(self):
        labels = [{"id": "a", "text": "H₂O ×10⁻⁶"}, {"id": "b", "text": "浓度"}]
        report = text.verify_labels(labels, {"a": "H₂O ×10⁻⁶", "b": "浓度"}, "en")
        self.assertTrue(report["all_match"])  # all_match 只表示文字逐字一致，语言另看 language_ok。
        self.assertTrue(report["labels"][0]["match"])
        self.assertFalse(report["labels"][1]["language_ok"])

    def test_verify_rejects_missing_source_and_omitted_label(self):
        missing_source = text.verify_labels([{"id": "a", "text": "A"}], {})
        omitted = text.verify_labels([{"id": "a", "text": "A"}], {"a": "A", "b": "B"})
        self.assertFalse(missing_source["all_match"])
        self.assertIsNone(missing_source["labels"][0]["match"])
        self.assertFalse(omitted["all_match"])


class FinalizeAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "output"
        self.output.mkdir()
        (self.output / "figure.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><text>A</text></svg>', encoding="utf-8"
        )
        self.case = {
            "case_id": "case-1",
            "output_contract": {"required": [
                "case_id", "status", "language_version", "label_map",
                "figures", "verification", "evidence",
            ]},
        }
        self.expected = {"labels": [{"id": "a", "corrected": "Concentration (μg/mL)", "lang": "en"}]}
        self.result = {
            "case_id": "case-1", "status": "success", "language_version": "en",
            "label_map": [{"id": "a", "original": "ug/ml", "corrected": "Concentration (μg/mL)", "lang": "en"}],
            "figures": [{"path": str(self.output / "figure.svg"), "format": "SVG"}],
            "verification": {"language_match": True, "non_target_unchanged": True},
            "evidence": [
                {"type": "language", "claim": "按要求只交付英文版", "source": "task.md 的语言要求"},
                {"type": "non_target", "claim": "仅目标文字变化", "source": "Agent 对照原图与实际输出图检查"},
            ],
        }

    def tearDown(self):
        self.temp.cleanup()

    def audit(self, result=None, expected=None, case=None, target="en"):
        return finalize.audit_delivery(
            self.case if case is None else case,
            self.expected if expected is None else expected,
            self.result if result is None else result,
            self.output, target,
        )

    def write_inputs(self, result=None):
        paths = {}
        for name, value in (("case", self.case), ("expected", self.expected), ("result", result or self.result)):
            path = self.root / f"{name}.json"
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            paths[name] = path
        return paths

    def test_representative_valid_delivery_passes(self):
        report = self.audit()
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["checked_labels"], 1)
        self.assertEqual(report["checked_figures"], 1)
        self.assertTrue(report["visual_check_required"])

    def test_bilingual_long_unicode_boundary_and_relative_path_pass(self):
        expected = {"labels": [
            {"id": "a", "corrected": "经校正后 H₂O ×10⁻¹⁶", "lang": "zh"},
            {"id": "b", "corrected": "Corrected H₂O ×10⁻¹⁶", "lang": "en"},
        ]}
        result = copy.deepcopy(self.result)
        result["language_version"] = "bilingual"
        result["label_map"] = [
            {"id": "a", "corrected": "经校正后 H₂O ×10⁻¹⁶", "lang": "zh"},
            {"id": "b", "corrected": "Corrected H₂O ×10⁻¹⁶", "lang": "en"},
        ]
        result["figures"] = [{"path": "figure.svg", "format": "svg"}]
        report = self.audit(result, expected, target="bilingual")
        self.assertTrue(report["ok"], report["errors"])
        self.assertEqual(report["checked_labels"], 2)

    def test_supported_contract_shapes(self):
        for contract in (["case_id", "status"], {"fields": {"case_id": "string", "status": "string"}},
                         {"properties": {"case_id": {}}, "required": ["case_id"]}):
            with self.subTest(contract=contract):
                case = copy.deepcopy(self.case)
                case["output_contract"] = contract
                self.assertTrue(self.audit(case=case)["ok"])

    def test_rejects_missing_and_unexpected_labels(self):
        result = copy.deepcopy(self.result)
        result["label_map"] = [{"id": "other", "corrected": "Concentration (μg/mL)"}]
        report = self.audit(result)
        self.assertFalse(report["ok"])
        self.assertTrue(any("缺少标签" in error for error in report["errors"]))
        self.assertTrue(any("非目标标签" in error for error in report["errors"]))

    def test_rejects_inexact_text_and_duplicate_id(self):
        result = copy.deepcopy(self.result)
        result["label_map"][0]["corrected"] = "Concentration (ug/mL)"
        result["label_map"].append(copy.deepcopy(result["label_map"][0]))
        report = self.audit(result)
        self.assertFalse(report["ok"])
        self.assertTrue(any("逐字一致" in error for error in report["errors"]))
        self.assertTrue(any("重复" in error for error in report["errors"]))

    def test_rejects_language_and_per_label_language_mismatch(self):
        result = copy.deepcopy(self.result)
        result["language_version"] = "bilingual"
        result["label_map"][0]["lang"] = "zh"
        report = self.audit(result)
        self.assertFalse(report["ok"])
        self.assertTrue(any("language_version" in error for error in report["errors"]))
        self.assertTrue(any("lang" in error for error in report["errors"]))

    def test_rejects_missing_language_evidence(self):
        result = copy.deepcopy(self.result)
        result["evidence"] = [result["evidence"][1]]
        report = self.audit(result)
        self.assertFalse(report["ok"])
        self.assertTrue(any("language 证据" in error for error in report["errors"]))

    def test_rejects_missing_or_false_non_target_evidence(self):
        for mutate in (
            lambda value: value.update(evidence=[value["evidence"][0]]),
            lambda value: value["verification"].update(non_target_unchanged=False),
        ):
            with self.subTest(mutate=mutate):
                result = copy.deepcopy(self.result)
                mutate(result)
                report = self.audit(result)
                self.assertFalse(report["ok"])
                self.assertTrue(any("非目标" in error for error in report["errors"]))

    def test_rejects_missing_empty_and_external_figures(self):
        outside = self.root / "outside.svg"
        outside.write_text("<svg/>", encoding="utf-8")
        (self.output / "empty.png").write_bytes(b"")
        for figures in ([], [{"path": "missing.png", "format": "PNG"}],
                        [{"path": "empty.png", "format": "PNG"}],
                        [{"path": str(outside), "format": "SVG"}]):
            with self.subTest(figures=figures):
                result = copy.deepcopy(self.result)
                result["figures"] = figures
                self.assertFalse(self.audit(result)["ok"])

    def test_rejects_figure_format_mismatch(self):
        result = copy.deepcopy(self.result)
        result["figures"][0]["format"] = "PNG"
        report = self.audit(result)
        self.assertFalse(report["ok"])
        self.assertTrue(any("扩展名" in error for error in report["errors"]))

    def test_svg_text_exact_match_passes_with_explicit_mappings(self):
        body = "Concentration <tspan>(μg/mL)</tspan>"
        variants = (
            (f'<text data-label-id="a">{body}</text>', {}),
            (f'<text id="a">{body}</text>', {}),
            (f"<text>{body}</text>", {"svg_text_order": ["a"]}),
            (f'<text id="txt-a">{body}</text>', {"svg_text_map": {"a": "txt-a"}}),
        )
        for markup, mapping in variants:
            with self.subTest(mapping=mapping or markup[:20]):
                (self.output / "figure.svg").write_text(
                    f'<svg xmlns="http://www.w3.org/2000/svg">{markup}</svg>', encoding="utf-8"
                )
                result = copy.deepcopy(self.result)
                result["figures"][0].update(mapping)
                report = self.audit(result)
                self.assertTrue(report["ok"], report["errors"])
                self.assertEqual(report["svg_text_checked_labels"], 1)
                check = report["svg_text_checks"][0]
                self.assertEqual(check["status"], "pass")
                self.assertTrue(check["labels"][0]["corrected_exact"])
                self.assertTrue(check["labels"][0]["original_absent"])

    def test_svg_text_rejects_residual_original_typo(self):
        (self.output / "figure.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<text data-label-id="a">Concentration (μg/mL)</text><text>ug/ml</text></svg>',
            encoding="utf-8",
        )
        report = self.audit()
        self.assertFalse(report["ok"])
        label = report["svg_text_checks"][0]["labels"][0]
        self.assertTrue(label["corrected_exact"])
        self.assertFalse(label["original_absent"])
        self.assertTrue(any("原错词" in error for error in report["errors"]))

    def test_svg_text_rejects_missing_corrected_text(self):
        (self.output / "figure.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<text data-label-id="a">Concentration</text></svg>', encoding="utf-8"
        )
        report = self.audit()
        self.assertFalse(report["ok"])
        label = report["svg_text_checks"][0]["labels"][0]
        self.assertFalse(label["corrected_exact"])
        self.assertTrue(any("未逐字包含" in error for error in report["errors"]))

    def test_outlined_svg_is_not_applicable_and_needs_visual_review(self):
        (self.output / "figure.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L1 1"/></svg>', encoding="utf-8"
        )
        report = self.audit()
        self.assertTrue(report["ok"], report["errors"])
        check = report["svg_text_checks"][0]
        self.assertEqual(check["status"], "not_applicable")
        self.assertEqual(check["reason"], "no_extractable_text_maybe_outlined")
        self.assertTrue(check["visual_review_required"])
        self.assertTrue(report["visual_check_required"])

    def test_png_is_not_applicable_and_needs_agent_visual_or_ocr(self):
        (self.output / "figure.png").write_bytes(b"non-empty PNG placeholder")
        result = copy.deepcopy(self.result)
        result["figures"] = [{"path": "figure.png", "format": "PNG"}]
        report = self.audit(result)
        self.assertTrue(report["ok"], report["errors"])
        check = report["svg_text_checks"][0]
        self.assertEqual(check["status"], "not_applicable")
        self.assertEqual(check["reason"], "raster_requires_agent_visual_or_ocr")
        self.assertTrue(report["visual_check_required"])

    def test_rejects_contract_missing_field_and_case_id_mismatch(self):
        result = copy.deepcopy(self.result)
        del result["status"]
        result["case_id"] = "other"
        report = self.audit(result)
        self.assertFalse(report["ok"])
        self.assertTrue(any("status" in error for error in report["errors"]))
        self.assertTrue(any("case_id" in error for error in report["errors"]))

    def test_rejects_unrecognized_contract(self):
        case = copy.deepcopy(self.case)
        case["output_contract"] = {"unknown": []}
        report = self.audit(case=case)
        self.assertFalse(report["ok"])
        self.assertTrue(any("output_contract" in error for error in report["errors"]))

    def test_rejects_invalid_expected_and_duplicate_expected(self):
        for expected in ([], {"labels": [{"id": "a"}]},
                         [{"id": "a", "corrected": "A"}, {"id": "a", "corrected": "A"}]):
            with self.subTest(expected=expected):
                self.assertFalse(self.audit(expected=expected)["ok"])

    def test_cli_success_writes_report(self):
        paths = self.write_inputs()
        report_path = self.output / "finalize_audit.json"
        command = [sys.executable, str(ROOT / "scripts" / "finalize_audit.py"),
                   "--case", str(paths["case"]), "--expected", str(paths["expected"]),
                   "--result", str(paths["result"]), "--output-dir", str(self.output),
                   "--target", "en", "--report", str(report_path)]
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertTrue(json.loads(completed.stdout)["ok"])
        self.assertTrue(json.loads(report_path.read_text(encoding="utf-8"))["visual_check_required"])

    def test_cli_returns_one_for_audit_failure(self):
        result = copy.deepcopy(self.result)
        result["label_map"][0]["corrected"] = "wrong"
        paths = self.write_inputs(result)
        command = [sys.executable, str(ROOT / "scripts" / "finalize_audit.py"),
                   "--case", str(paths["case"]), "--expected", str(paths["expected"]),
                   "--result", str(paths["result"]), "--output-dir", str(self.output), "--target", "en"]
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertFalse(json.loads(completed.stdout)["ok"])

    def test_cli_returns_one_for_malformed_json(self):
        paths = self.write_inputs()
        paths["result"].write_text("{broken", encoding="utf-8")
        command = [sys.executable, str(ROOT / "scripts" / "finalize_audit.py"),
                   "--case", str(paths["case"]), "--expected", str(paths["expected"]),
                   "--result", str(paths["result"]), "--output-dir", str(self.output), "--target", "en"]
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8", check=False)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertIn("读取审计输入失败", completed.stdout)


class PackageStaticTests(unittest.TestCase):
    def test_frontmatter_and_three_red_lines_remain(self):
        content = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(content.startswith("---\n"))
        self.assertIn("name: figure-text-correction-typeset", content)
        self.assertIn("description:", content)
        for phrase in ("不擅自翻译", "不删限定语", "不擅自换语种", "首选确定性方式"):
            self.assertIn(phrase, content)

    def test_submission_resources_are_small_utf8_text_without_symlinks(self):
        files = [path for path in ROOT.rglob("*") if path.is_file()]
        self.assertLessEqual(len(files), 50)
        self.assertLessEqual(sum(path.stat().st_size for path in files), 2 * 1024 * 1024)
        for path in files:
            self.assertFalse(path.is_symlink())
            self.assertLessEqual(path.stat().st_size, 500 * 1024)
            self.assertNotIn(path.suffix.lower(), {".png", ".jpg", ".jpeg", ".pdf", ".docx", ".pptx"})
            path.read_text(encoding="utf-8")


if __name__ == "__main__":
    unittest.main()
