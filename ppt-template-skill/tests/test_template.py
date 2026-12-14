# -*- coding: utf-8 -*-
"""无第三方依赖的确定性测试；PPTX 集成测试需要运行时 python-pptx。"""

import base64
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "template.py"
SPEC = importlib.util.spec_from_file_location("template_helper", SCRIPT)
template = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(template)


class FitFigureTests(unittest.TestCase):
    def test_contain_has_letterbox_not_crop(self):
        result = template.fit_figure(1200, 800, 10, 6, mode="contain")
        self.assertAlmostEqual(result["scale"], 0.0075)
        self.assertEqual(result["new_size"], (9.0, 6.0))
        self.assertFalse(result["crop_needed"])
        self.assertTrue(result["letterbox"])
        self.assertEqual(result["offset"], {"x": 0.5, "y": 0.0})
        self.assertEqual(result["padding"]["left"], 0.5)
        self.assertEqual(result["crop"], {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0})

    def test_fill_uses_max_and_symmetric_crop(self):
        result = template.fit_figure(1200, 800, 10, 6, mode="fill")
        self.assertAlmostEqual(result["scale"], 1 / 120)
        self.assertEqual(result["new_size"], (10.0, 6.666667))
        self.assertTrue(result["crop_needed"])
        self.assertFalse(result["letterbox"])
        self.assertAlmostEqual(result["crop"]["top"], 0.05)
        self.assertAlmostEqual(result["crop"]["bottom"], 0.05)
        self.assertEqual(result["crop"]["left"], 0.0)

    def test_exact_aspect_needs_no_crop(self):
        result = template.fit_figure(1200, 800, 9, 6, mode="fill")
        self.assertFalse(result["crop_needed"])

    def test_rejects_nonpositive_and_nonfinite_dimensions(self):
        for values in ((0, 1, 1, 1), (1, -1, 1, 1), (1, 1, float("nan"), 1)):
            with self.subTest(values=values), self.assertRaises(ValueError):
                template.fit_figure(*values)


class ConsistencyTests(unittest.TestCase):
    def page(self, number, layout="Content", role="content", **changes):
        value = {
            "page": number, "layout": layout, "role": role,
            "footer": True, "page_number": True, "title_pos": "left",
            "title_pt": 28, "body_pt": 18,
        }
        value.update(changes)
        return value

    def test_empty_fails(self):
        result = template.check_consistency([])
        self.assertFalse(result["consistent"])
        self.assertTrue(result["problems"])

    def test_missing_field_fails(self):
        page = self.page(1)
        del page["body_pt"]
        result = template.check_consistency([page])
        self.assertFalse(result["consistent"])
        self.assertIn("body_pt", result["problems"][0])

    def test_cover_is_not_baseline_for_content(self):
        result = template.check_consistency([
            self.page(1, "Cover", "cover", title_pos="center", title_pt=32),
            self.page(2),
            self.page(3),
        ])
        self.assertTrue(result["consistent"], result["problems"])
        self.assertEqual(len(result["groups"]), 2)

    def test_same_layout_and_role_mismatch_fails(self):
        result = template.check_consistency([self.page(1), self.page(2, title_pt=24)])
        self.assertFalse(result["consistent"])
        self.assertIn("title_pt", result["problems"][0])


class FinalizeTests(unittest.TestCase):
    def make_case(self, root):
        root = Path(root)
        (root / "deck.pptx").write_bytes(b"real-test-artifact")
        case = {
            "case_id": "case-42",
            "output_contract": {
                "required_files": ["deck.pptx"],
                "required_fields": ["case_id", "status", "deck.path"],
            },
        }
        draft = {"case_id": "case-42", "status": "success", "deck": {"path": "deck.pptx"}}
        (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
        (root / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
        return root / "case.json", root / "draft.json", root / "result.json"

    def test_success_requires_real_artifact_and_exact_case(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            readbacks = []
            real_load_json = template._load_json

            def tracked_load_json(path):
                value = real_load_json(path)
                if Path(path).resolve() == output.resolve():
                    readbacks.append(value)
                return value

            with mock.patch.object(template, "_load_json", side_effect=tracked_load_json):
                result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["case_id"], "case-42")
            self.assertTrue(output.exists())
            self.assertTrue(result["finalization"]["reread_verified"])
            self.assertEqual(len(readbacks), 2)
            self.assertFalse(readbacks[0]["finalization"]["reread_verified"])
            self.assertEqual(readbacks[1], result)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)

    def test_case_mismatch_is_partial_with_reason(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            data = json.loads(draft.read_text(encoding="utf-8"))
            data["case_id"] = "wrong"
            draft.write_text(json.dumps(data), encoding="utf-8")
            result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "partial")
            self.assertIn("case_id 不一致", result["status_reason"])
            self.assertEqual(result["case_id"], "case-42")

    def test_missing_artifact_is_partial(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            (Path(root) / "deck.pptx").unlink()
            result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "partial")
            self.assertIn("不存在或为空", result["status_reason"])

    def test_unrecognized_contract_and_default_success_fail(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            case_data = json.loads(case.read_text(encoding="utf-8"))
            case_data["output_contract"] = {"description": "make it nice"}
            case.write_text(json.dumps(case_data), encoding="utf-8")
            draft_data = json.loads(draft.read_text(encoding="utf-8"))
            del draft_data["status"]
            draft.write_text(json.dumps(draft_data), encoding="utf-8")
            result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "partial")
            self.assertIn("不会默认 success", result["status_reason"])
            self.assertIn("不可识别", result["status_reason"])


class BinaryArtifactTests(unittest.TestCase):
    def test_pdf_fallback_counts_actual_page_objects(self):
        payload = b"""%PDF-1.4
1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj
2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj
3 0 obj << /Type /Page /Parent 2 0 R >> endobj
4 0 obj << /Type /Page /Parent 2 0 R >> endobj
%%EOF
"""
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "two.pdf"
            path.write_bytes(payload)
            with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": None}), \
                    mock.patch.object(template.shutil, "which", return_value=None):
                result = template._pdf_page_count(path)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["page_count"], 2)
            self.assertEqual(result["method"], "binary-page-object-scan")
            self.assertIn("limitation", result)

    def test_png_validation_checks_real_binary(self):
        encoded = b"iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9WlS8AAAAASUVORK5CYII="
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "page1.png"
            path.write_bytes(base64.b64decode(encoded))
            result = template._validate_png(path)
            self.assertTrue(result["ok"], result)
            self.assertEqual((result["width"], result["height"]), (1, 1))
            path.write_bytes(b"not a png")
            self.assertFalse(template._validate_png(path)["ok"])


class CommandTests(unittest.TestCase):
    def test_diagnostic_does_not_write_result_json(self):
        with tempfile.TemporaryDirectory() as root:
            previous = Path.cwd()
            try:
                import os
                os.chdir(root)
                with contextlib.redirect_stdout(io.StringIO()):
                    code = template.main(["font-scale", "--text", "标题", "--width-cm", "12"])
                self.assertEqual(code, 0)
                self.assertFalse((Path(root) / "result.json").exists())
            finally:
                os.chdir(previous)


@unittest.skipUnless(importlib.util.find_spec("pptx"), "本地无 python-pptx；未执行 PPTX 集成测试")
class PptxIntegrationTests(unittest.TestCase):
    def test_dependency_is_available_when_not_skipped(self):
        self.assertTrue(importlib.util.find_spec("pptx"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
