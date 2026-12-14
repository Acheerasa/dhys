# -*- coding: utf-8 -*-
"""deckedit.py 的标准库回归测试；不需要 python-pptx。"""

import hashlib
import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock
import zipfile
import zlib


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "deckedit.py"
SPEC = importlib.util.spec_from_file_location("deckedit", MODULE_PATH)
deckedit = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deckedit)


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def make_png(path):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = b"\x00\xff\x00\x00\xff"
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )
    Path(path).write_bytes(data)


def make_pdf(path, pages):
    objects = []
    for index in range(pages):
        objects.append(
            f"{index + 1} 0 obj\n<< /Type /Page /Parent 99 0 R >>\nendobj\n".encode()
        )
    Path(path).write_bytes(b"%PDF-1.4\n" + b"".join(objects) + b"%%EOF\n")


def make_pptx(path, notes=True):
    presentation = """<?xml version="1.0" encoding="UTF-8"?>
<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <p:sldIdLst><p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/></p:sldIdLst>
</p:presentation>"""
    rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
 <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>
</Relationships>"""
    slide1 = """<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>
 <p:sp><p:txBody><a:p><a:r><a:t>标题一</a:t></a:r></a:p></p:txBody></p:sp>
 </p:spTree></p:cSld></p:sld>"""
    slide2 = slide1.replace("标题一", "标题二")
    slide1_rels = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>
</Relationships>"""
    notes_xml = """<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>
 <p:sp><p:txBody><a:p><a:r><a:t>第一页备注</a:t></a:r></a:p></p:txBody></p:sp>
 </p:spTree></p:cSld></p:notes>"""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>")
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", rels)
        archive.writestr("ppt/slides/slide1.xml", slide1)
        archive.writestr("ppt/slides/slide2.xml", slide2)
        if notes:
            archive.writestr("ppt/slides/_rels/slide1.xml.rels", slide1_rels)
            archive.writestr("ppt/notesSlides/notesSlide1.xml", notes_xml)


class DeckEditTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_figure_plan_has_four_honest_states(self):
        outline = {"pages": [{"page": 1, "figure_refs": ["r", "c", "m", "u", "sf", "absent"]}]}
        figures = {
            "r": {"has_data": True},
            "c": {"has_data": False, "original_available": True},
            "m": {"has_data": False},
            "u": {"has_data": "unknown", "original_available": True},
            "sf": {"has_data": "false", "original_available": True},
        }
        plan = deckedit.figure_plan(outline, figures)["figure_plan"]
        states = {item["ref"]: item["disposition"] for item in plan}
        self.assertEqual(states["r"], "redraw_ready")
        self.assertEqual(states["c"], "cite_original")
        self.assertEqual(states["m"], "missing_source")
        self.assertEqual(states["u"], "uncertain")
        self.assertEqual(states["sf"], "cite_original")
        self.assertEqual(states["absent"], "missing_source")

    def test_figure_plan_does_not_cite_nonexistent_asset(self):
        outline = {"pages": [{"page": 1, "figure_refs": ["图1"]}]}
        figures = {"图1": {"has_data": False, "path": str(self.root / "absent.png")}}
        item = deckedit.figure_plan(outline, figures)["figure_plan"][0]
        self.assertEqual(item["disposition"], "missing_source")

    def test_snapshot_and_rollback_verify_real_bytes(self):
        deck = self.root / "source.pptx"
        make_pptx(deck)
        snapped = deckedit.snapshot(deck, self.root / "versions" / "v1", delivery=True)
        self.assertTrue(snapped["manifest"]["delivery"])
        self.assertEqual(snapped["manifest"]["delivery_version"], "v1")
        restored = self.root / "restored.pptx"
        rolled = deckedit.rollback(self.root / "versions" / "v1", restored)
        self.assertEqual(restored.read_bytes(), deck.read_bytes())
        self.assertEqual(rolled["sha256"], hashlib.sha256(deck.read_bytes()).hexdigest())
        (self.root / "versions" / "v1" / "deck.pptx").write_bytes(b"tampered")
        with self.assertRaises(ValueError):
            deckedit.rollback(self.root / "versions" / "v1", self.root / "bad.pptx")

    def test_semantic_diff_covers_text_geometry_notes_and_images(self):
        base_slide = {
            "index": 1,
            "slide_id": 256,
            "partname": "/ppt/slides/slide1.xml",
            "layout": {"name": "L", "partname": "/ppt/slideLayouts/slideLayout1.xml"},
            "master": {"name": "M", "partname": "/ppt/slideMasters/slideMaster1.xml"},
            "notes": "old note",
            "shapes": [{
                "shape_id": 2,
                "name": "Title",
                "shape_type": "PLACEHOLDER",
                "text": "old",
                "geometry": {"left": 1, "top": 2, "width": 3, "height": 4, "rotation": 0},
                "images": [{"sha256": "a"}],
            }],
        }
        old = {"slide_count": 1, "slide_width": 10, "slide_height": 20, "slides": [base_slide]}
        new_slide = json.loads(json.dumps(base_slide))
        new_slide["notes"] = "new note"
        new_slide["shapes"][0]["text"] = "new"
        new_slide["shapes"][0]["geometry"]["left"] = 9
        new_slide["shapes"][0]["images"][0]["sha256"] = "b"
        new = {"slide_count": 1, "slide_width": 10, "slide_height": 20, "slides": [new_slide]}
        diff = deckedit.diff_inspections(old, new)
        changed = diff["slides"]["changed"][0]
        self.assertIn("notes", changed["fields"])
        self.assertEqual(set(changed["shapes"]["changed"][0]["fields"]), {"text", "geometry", "images"})
        self.assertIn("PPTX 语义 diff", deckedit.diff_pptx_markdown(diff))

    def test_verify_artifacts_reopens_and_counts_real_files(self):
        deck = self.root / "deck.pptx"
        pdf = self.root / "deck.pdf"
        make_pptx(deck)
        make_pdf(pdf, 2)
        png_dir = self.root / "png"
        png_dir.mkdir()
        make_png(png_dir / "1.png")
        make_png(png_dir / "2.png")
        report = deckedit.verify_artifacts(
            deck, pdf=pdf, png_dir=png_dir, expected_slides=2, require_pdf=True, require_png=True
        )
        self.assertTrue(report["ok"], report["issues"])
        self.assertTrue(report["reopened"])
        self.assertEqual(report["slide_count"], 2)
        self.assertEqual(report["slides"][0]["text"], "标题一")
        self.assertIn("第一页备注", report["slides"][0]["notes"])
        self.assertTrue(report["render_ok"])
        self.assertTrue(report["matches_pptx"])
        self.assertFalse(report["visual_qc"])
        (png_dir / "2.png").unlink()
        failed = deckedit.verify_artifacts(deck, pdf=pdf, png_dir=png_dir, require_pdf=True, require_png=True)
        self.assertFalse(failed["ok"])
        self.assertFalse(failed["render_ok"])

    def test_finalize_success_and_strict_failures(self):
        deck = self.root / "deck.pptx"
        make_pptx(deck)
        case = {
            "case_id": "CASE-1",
            "output_contract": {
                "required_fields": ["narrative", "deck.path"],
                "artifacts": ["pptx"],
                "slide_count": 2,
            },
        }
        draft = {
            "case_id": "CASE-1",
            "status": "success",
            "narrative": {"question": "Q", "method": "M", "conclusion": "C"},
            "deck": {"path": str(deck), "slide_count": 2, "editable": True},
        }
        case_path, draft_path = self.root / "case.json", self.root / "draft.json"
        write_json(case_path, case)
        write_json(draft_path, draft)
        output = self.root / "result.json"
        result = deckedit.finalize_result(case_path, draft_path, output)
        self.assertEqual(result["status"], "success", result.get("status_reason"))
        self.assertTrue(result["verification"]["reopened"])
        self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)

        draft["deck"]["slide_count"] = 99
        write_json(draft_path, draft)
        wrong_count = deckedit.finalize_result(case_path, draft_path, output)
        self.assertEqual(wrong_count["status"], "partial")
        self.assertIn("deck.slide_count=99", wrong_count["status_reason"])
        draft["deck"]["slide_count"] = 2

        draft["case_id"] = "OTHER"
        write_json(draft_path, draft)
        mismatch = deckedit.finalize_result(case_path, draft_path, output)
        self.assertEqual(mismatch["status"], "partial")
        self.assertIn("case_id 严格不匹配", mismatch["status_reason"])

        case["case_id"] = "OTHER"
        case["output_contract"] = {"unknown_custom_key": True}
        write_json(case_path, case)
        unrecognized = deckedit.finalize_result(case_path, draft_path, output)
        self.assertEqual(unrecognized["status"], "partial")
        self.assertIn("output_contract", unrecognized["status_reason"])

    def test_finalize_rejects_missing_export_and_self_reported_render_success(self):
        deck = self.root / "deck.pptx"
        make_pptx(deck)
        case = {"case_id": "C", "output_contract": {"artifacts": ["pptx", "pdf"]}}
        draft = {
            "case_id": "C",
            "status": "success",
            "deck": {"path": str(deck)},
            "visual_qc": True,
            "export": {"path": str(self.root / "missing.pdf"), "render_ok": True},
        }
        write_json(self.root / "case.json", case)
        write_json(self.root / "draft.json", draft)
        result = deckedit.finalize_result(self.root / "case.json", self.root / "draft.json", self.root / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertIn("PDF 不存在", result["status_reason"])
        self.assertIn("result.visual_qc=true 未通过独立核验", result["status_reason"])
        self.assertFalse(result["verification"]["render_ok"])

    def test_validate_does_not_write_result_json(self):
        outline = self.root / "outline.json"
        write_json(outline, {"narrative": {}, "pages": []})
        self.assertEqual(deckedit.main(["validate", str(outline)]), 0)
        self.assertFalse((self.root / "result.json").exists())

    def test_ordinary_command_cannot_explicitly_write_result_json(self):
        output = self.root / "result.json"
        code = deckedit.main([
            "verify-artifacts", "--deck", str(self.root / "missing.pptx"), "--out", str(output)
        ])
        self.assertEqual(code, 2)
        self.assertFalse(output.exists())

    def test_build_cli_accepts_exact_arguments(self):
        expected = {"ok": True, "deviations": []}
        with mock.patch.object(deckedit, "build_deck", return_value=expected) as build:
            with redirect_stdout(io.StringIO()):
                code = deckedit.main([
                    "build", "--outline", "/app/work/outline.json",
                    "--out", "/app/output/deck.pptx",
                    "--template", "/input/template.pptx",
                    "--report", "/app/work/build.json",
                ])
        self.assertEqual(code, 0)
        build.assert_called_once_with(
            "/app/work/outline.json", "/app/output/deck.pptx",
            "/input/template.pptx", "/app/work/build.json",
        )

    def test_build_missing_dependency_is_honest_and_writes_no_result(self):
        outline = self.root / "outline.json"
        write_json(outline, {"pages": [{"title": "T", "points": ["P"]}]})
        deck = self.root / "deck.pptx"
        report = self.root / "build.json"
        stderr = io.StringIO()
        with mock.patch.object(
            deckedit, "_pptx_presentation",
            side_effect=deckedit.PptxDependencyError("python-pptx unavailable"),
        ):
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                code = deckedit.main([
                    "build", "--outline", str(outline), "--out", str(deck), "--report", str(report)
                ])
        self.assertEqual(code, 2)
        self.assertIn("PptxDependencyError", stderr.getvalue())
        self.assertIn("python-pptx", stderr.getvalue())
        self.assertFalse(deck.exists())
        self.assertFalse(report.exists())
        self.assertFalse((self.root / "result.json").exists())

    def test_build_cannot_write_result_json(self):
        for option in ("--out", "--report"):
            with self.subTest(option=option):
                args = [
                    "build", "--outline", str(self.root / "outline.json"),
                    "--out", str(self.root / "deck.pptx"),
                ]
                if option == "--report":
                    args.extend([option, str(self.root / "result.json")])
                else:
                    args[args.index("--out") + 1] = str(self.root / "result.json")
                with mock.patch.object(deckedit, "build_deck") as build:
                    with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                        code = deckedit.main(args)
                self.assertEqual(code, 2)
                build.assert_not_called()
                self.assertFalse((self.root / "result.json").exists())

    def test_default_layout_selection_uses_real_placeholders_not_fixed_index(self):
        def layout(name, placeholder_types):
            item = mock.Mock()
            item.name = name
            item.placeholders = []
            for kind in placeholder_types:
                shape = mock.Mock()
                shape.placeholder_format.type = kind
                item.placeholders.append(shape)
            return item

        prs = mock.Mock()
        prs.slide_layouts = [layout("Blank", []), layout("Title", [13]), layout("Content", [13, 7])]
        selected, record = deckedit._select_build_layout(prs, {})
        self.assertEqual(record["index"], 2)
        self.assertEqual(selected.name, "Content")
        self.assertEqual(record["source"], "default_placeholder_scan")
        selected, record = deckedit._select_build_layout(prs, {"layout": "Title"})
        self.assertEqual(record["index"], 1)
        self.assertEqual(selected.name, "Title")
        with self.assertRaises(ValueError):
            deckedit._select_build_layout(prs, {"layout_index": True})
        with self.assertRaises(ValueError):
            deckedit._select_build_layout(prs, {"layout": "Title", "layout_index": 1})

    def test_build_verification_never_accepts_omitted_content(self):
        generated = [{
            "page": 1,
            "title": {"shape_id": 2, "expected": "expected title"},
            "body": {"shape_id": 3, "expected": "expected body"},
            "notes": {"expected": "expected notes"},
            "images": {"inserted_count": 1},
        }]
        inspection = {
            "slide_count": 1,
            "slides": [{
                "notes": "wrong notes",
                "shapes": [
                    {"shape_id": 2, "text": "wrong title"},
                    {"shape_id": 3, "text": "expected body", "images": []},
                ],
            }],
        }
        deviations = []
        deckedit._verify_built_content(inspection, generated, deviations)
        self.assertEqual(
            {item["kind"] for item in deviations}, {"title", "notes", "image_count"}
        )
        self.assertTrue(generated[0]["body"]["ok"])
        self.assertFalse(generated[0]["title"]["ok"])

    def test_contained_picture_preserves_aspect_ratio(self):
        picture = mock.Mock()
        picture.width = 200
        picture.height = 100
        slide = mock.Mock()
        slide.shapes.add_picture.return_value = picture
        deckedit._add_contained_picture(slide, "image.png", (10, 20, 300, 300))
        self.assertEqual((picture.width, picture.height), (300, 150))
        self.assertEqual((picture.left, picture.top), (10, 95))

    def test_finalize_turns_corrupt_pptx_into_partial(self):
        deck = self.root / "bad.pptx"
        deck.write_bytes(b"not a zip")
        write_json(self.root / "case.json", {
            "case_id": "C", "output_contract": {"artifacts": ["pptx"]}
        })
        write_json(self.root / "draft.json", {
            "case_id": "C", "status": "success", "deck": {"path": str(deck)}
        })
        result = deckedit.finalize_result(
            self.root / "case.json", self.root / "draft.json", self.root / "result.json"
        )
        self.assertEqual(result["status"], "partial")
        self.assertIn("ZIP/XML", result["status_reason"])
        self.assertFalse(result["verification"]["render_ok"])


@unittest.skipUnless(importlib.util.find_spec("pptx") is not None, "python-pptx 未安装；跳过 PPTX 集成测试")
class BuildIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_build_reopens_content_images_notes_and_fallback_textboxes(self):
        from pptx import Presentation

        make_png(self.root / "pixel.png")
        prs = Presentation()
        blank_index = next(
            index for index, layout in enumerate(prs.slide_layouts)
            if not any(deckedit._layout_capabilities(layout).values())
        )
        outline = self.root / "outline.json"
        write_json(outline, {"pages": [
            {"page": 1, "title": "真实标题", "points": ["甲", "乙"],
             "notes": "真实备注", "images": ["pixel.png"]},
            {"page": 2, "title": "补槽标题", "body": "正文文本", "layout_index": blank_index},
        ]})
        report_path = self.root / "build.json"
        report = deckedit.build_deck(
            outline, self.root / "deck.pptx", report_path=report_path
        )
        self.assertTrue(report["ok"], report["deviations"])
        self.assertEqual(report["actual_slide_count"], 2)
        self.assertTrue(report["reopened"])
        self.assertEqual(report["pages"][0]["images"]["actual_count"], 1)
        self.assertEqual(report["pages"][0]["notes"]["actual"], "真实备注")
        self.assertTrue(report["pages"][1]["title"]["fallback_textbox"])
        self.assertTrue(report["pages"][1]["body"]["fallback_textbox"])
        self.assertEqual(json.loads(report_path.read_text(encoding="utf-8")), report)
        self.assertEqual(deckedit.inspect_pptx(self.root / "deck.pptx")["slide_count"], 2)

    def test_build_template_removes_examples_and_uses_explicit_layout(self):
        from pptx import Presentation

        prs = Presentation()
        content_index = next(
            index for index, layout in enumerate(prs.slide_layouts)
            if all(deckedit._layout_capabilities(layout).values())
        )
        prs.slides.add_slide(prs.slide_layouts[content_index])
        template = self.root / "template.pptx"
        prs.save(template)
        outline = self.root / "outline.json"
        write_json(outline, {"pages": [{
            "title": "模板页", "body": ["一", "二"], "layout_index": content_index,
            "images": ["missing.png"],
        }]})
        report = deckedit.build_deck(outline, self.root / "deck.pptx", template_path=template)
        self.assertFalse(report["ok"])
        self.assertEqual(report["removed_template_slides"], 1)
        self.assertEqual(report["actual_slide_count"], 1)
        self.assertEqual(report["pages"][0]["layout"]["index"], content_index)
        self.assertEqual(report["pages"][0]["layout"]["source"], "explicit_index")
        self.assertEqual(report["deviations"][0]["kind"], "missing_image")
        self.assertTrue(template.is_file())


if __name__ == "__main__":
    unittest.main()
