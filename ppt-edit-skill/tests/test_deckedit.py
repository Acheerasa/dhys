# -*- coding: utf-8 -*-
"""deckedit.py 的标准库回归测试；不需要 python-pptx。"""

import hashlib
import importlib.util
import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import struct
import sys
import tempfile
import types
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


def make_png(path, width=1, height=1, color=(255, 0, 0, 255)):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(color) * width for _ in range(height))
    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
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
    slide2_rels = slide1_rels.replace("notesSlide1.xml", "notesSlide2.xml")
    notes2_xml = notes_xml.replace("第一页备注", "第二页备注")
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types xmlns='http://schemas.openxmlformats.org/package/2006/content-types'/>")
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", rels)
        archive.writestr("ppt/slides/slide1.xml", slide1)
        archive.writestr("ppt/slides/slide2.xml", slide2)
        if notes:
            archive.writestr("ppt/slides/_rels/slide1.xml.rels", slide1_rels)
            archive.writestr("ppt/slides/_rels/slide2.xml.rels", slide2_rels)
            archive.writestr("ppt/notesSlides/notesSlide1.xml", notes_xml)
            archive.writestr("ppt/notesSlides/notesSlide2.xml", notes2_xml)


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

    def test_png_structure_rejects_truncation_and_crc_damage(self):
        valid = self.root / "valid.png"
        make_png(valid, width=2, height=3)
        report = deckedit._png_report([valid])
        self.assertEqual(report["valid_count"], 1)
        self.assertEqual((report["files"][0]["width"], report["files"][0]["height"]), (2, 3))

        truncated = self.root / "truncated.png"
        truncated.write_bytes(valid.read_bytes()[:24])
        damaged = self.root / "damaged.png"
        raw = bytearray(valid.read_bytes())
        raw[29] ^= 1  # IHDR CRC；保持文件头、payload 和尺寸不变。
        damaged.write_bytes(raw)
        failed = deckedit._png_report([truncated, damaged])
        self.assertEqual(failed["valid_count"], 0)
        self.assertIn("截断", failed["files"][0]["error"])
        self.assertIn("CRC", failed["files"][1]["error"])

    def test_verify_rejects_zero_slides_and_dangling_notes_relationship(self):
        empty = self.root / "empty.pptx"
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("[Content_Types].xml", "<Types/>")
            archive.writestr(
                "ppt/presentation.xml",
                "<p:presentation xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'><p:sldIdLst/></p:presentation>",
            )
            archive.writestr(
                "ppt/_rels/presentation.xml.rels",
                "<Relationships xmlns='http://schemas.openxmlformats.org/package/2006/relationships'/>",
            )
        report = deckedit.verify_artifacts(empty)
        self.assertFalse(report["ok"])
        self.assertIn("不含任何页面", report["issues"][0])

        deck = self.root / "broken-notes.pptx"
        make_pptx(deck)
        with zipfile.ZipFile(deck, "r") as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        del members["ppt/notesSlides/notesSlide2.xml"]
        with zipfile.ZipFile(deck, "w") as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        broken = deckedit.verify_artifacts(deck)
        self.assertFalse(broken["ok"])
        self.assertTrue(any("notesSlide 部件不存在" in issue for issue in broken["issues"]))

    def test_stdlib_notes_ignore_slide_number_and_require_real_body(self):
        ns = {
            "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
            "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        }
        root = deckedit._xml(b"""<p:notes xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'
 xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main'><p:cSld><p:spTree>
 <p:sp><p:nvSpPr><p:nvPr><p:ph type='sldNum'/></p:nvPr></p:nvSpPr>
 <p:txBody><a:p><a:r><a:t>2</a:t></a:r></a:p></p:txBody></p:sp>
 <p:sp><p:nvSpPr><p:nvPr><p:ph type='body'/></p:nvPr></p:nvSpPr>
 <p:txBody><a:p><a:r><a:t>real speaker note</a:t></a:r></a:p></p:txBody></p:sp>
 </p:spTree></p:cSld></p:notes>""")
        self.assertEqual(deckedit._stdlib_notes_texts(root, ns), ["real speaker note"])
        for shape in root.findall(".//p:sp", ns):
            if shape.find("p:nvSpPr/p:nvPr/p:ph", ns).attrib.get("type") == "body":
                root.find(".//p:spTree", ns).remove(shape)
        self.assertEqual(deckedit._stdlib_notes_texts(root, ns), [])

    def test_verify_cli_malformed_png_returns_one_without_touching_success(self):
        deck = self.root / "deck.pptx"
        make_pptx(deck)
        png = self.root / "truncated.png"
        make_png(png)
        png.write_bytes(png.read_bytes()[:24])
        report = self.root / "verification.json"
        previous = self.root / "result.json"
        previous.write_text('{"status":"success"}\n', encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            code = deckedit.main([
                "verify-artifacts", "--deck", str(deck), "--png", str(png),
                "--out", str(report),
            ])
        self.assertEqual(code, 1)
        self.assertFalse(json.loads(report.read_text(encoding="utf-8"))["ok"])
        self.assertEqual(previous.read_text(encoding="utf-8"), '{"status":"success"}\n')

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
            "evidence_map": [
                {"page": 1, "source": "论文 p.1", "verified": True},
                {"page": 2, "source": "论文图2, p.4", "verified": True},
            ],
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

    def test_finalize_requires_notes_and_complete_evidence_on_every_page(self):
        deck = self.root / "deck.pptx"
        make_pptx(deck, notes=False)
        case_path = self.root / "case.json"
        draft_path = self.root / "draft.json"
        write_json(case_path, {"case_id": "C", "output_contract": {"artifacts": ["pptx"]}})
        draft = {
            "case_id": "C", "status": "success", "deck": {"path": str(deck)},
            "evidence_map": [{"page": 1, "source": "p.1"}, {"page": 2, "source": ""}],
        }
        write_json(draft_path, draft)
        result = deckedit.finalize_result(case_path, draft_path, self.root / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertIn("以下页面缺备注：[1, 2]", result["status_reason"])
        self.assertIn("缺非空 source/sources", result["status_reason"])

        make_pptx(deck)
        draft["evidence_map"] = [{"page": 1, "source": "p.1"}]
        write_json(draft_path, draft)
        result = deckedit.finalize_result(case_path, draft_path, self.root / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertIn("evidence_map 未覆盖页面：[2]", result["status_reason"])

        evidence_file = self.root / "evidence.json"
        write_json(evidence_file, {"1": "p.1", "2": "图2, p.4"})
        draft["evidence_map"] = str(evidence_file)
        write_json(draft_path, draft)
        result = deckedit.finalize_result(case_path, draft_path, self.root / "result.json")
        self.assertEqual(result["status"], "success", result.get("status_reason"))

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

    def test_pdf_page_count_prefers_pypdf(self):
        pdf = self.root / "deck.pdf"
        make_pdf(pdf, 1)
        reader = mock.Mock(return_value=types.SimpleNamespace(pages=[object(), object(), object()]))
        fake = types.SimpleNamespace(PdfReader=reader)
        with mock.patch.dict(sys.modules, {"pypdf": fake}):
            result = deckedit._pdf_page_count(pdf)
        self.assertTrue(result["ok"])
        self.assertEqual(result["page_count"], 3)
        self.assertEqual(result["method"], "pypdf")
        reader.assert_called_once_with(str(pdf))

    def test_pdf_page_count_uses_pymupdf_when_pypdf_unavailable(self):
        pdf = self.root / "deck.pdf"
        make_pdf(pdf, 1)

        class Document:
            page_count = 2

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        fake = types.SimpleNamespace(open=mock.Mock(return_value=Document()))
        with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": fake}):
            result = deckedit._pdf_page_count(pdf)
        self.assertTrue(result["ok"])
        self.assertEqual(result["page_count"], 2)
        self.assertEqual(result["method"], "PyMuPDF")
        self.assertEqual(result["attempts"][0]["backend"], "pypdf")

    def test_pdf_page_count_uses_pdfinfo_before_regex(self):
        pdf = self.root / "deck.pdf"
        make_pdf(pdf, 1)
        completed = types.SimpleNamespace(returncode=0, stdout="Title: x\nPages: 4\n", stderr="")
        with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": None}):
            with mock.patch.object(deckedit.shutil, "which", return_value="pdfinfo"):
                with mock.patch.object(deckedit.subprocess, "run", return_value=completed) as run:
                    result = deckedit._pdf_page_count(pdf)
        self.assertTrue(result["ok"])
        self.assertEqual(result["page_count"], 4)
        self.assertEqual(result["method"], "pdfinfo")
        self.assertEqual(run.call_args.kwargs["timeout"], 60)

    def test_pdf_regex_fallback_is_limited_and_can_fail_closed(self):
        pdf = self.root / "deck.pdf"
        make_pdf(pdf, 2)
        with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": None}):
            with mock.patch.object(deckedit.shutil, "which", return_value=None):
                result = deckedit._pdf_page_count(pdf)
                self.assertTrue(result["ok"])
                self.assertEqual(result["page_count"], 2)
                self.assertIn("压缩对象流", result["limitation"])
                pdf.write_bytes(b"%PDF-1.7\ncompressed object streams only\n%%EOF")
                failed = deckedit._pdf_page_count(pdf)
        self.assertFalse(failed["ok"])
        self.assertIsNone(failed["page_count"])
        self.assertIn("未找到", failed["error"])

    def test_build_geometry_fix_applies_to_placeholder_and_fallback(self):
        prs = types.SimpleNamespace(slide_width=1000, slide_height=500)
        for fallback in (False, True):
            with self.subTest(fallback=fallback):
                body = types.SimpleNamespace(
                    left=900, top=10, width=900, height=400, rotation=15
                )
                fix = deckedit._fix_build_body_geometry(body, prs, True, fallback)
                self.assertEqual((body.left, body.top, body.width, body.height), (70, 110, 520, 330))
                self.assertEqual(body.rotation, 0)
                self.assertEqual(fix["placeholder"], not fallback)
                self.assertTrue(fix["changed"])
                self.assertLess(body.left + body.width, deckedit._build_image_area(prs)[0])
        untouched = types.SimpleNamespace(left=1, top=2, width=3, height=4, rotation=0)
        self.assertIsNone(deckedit._fix_build_body_geometry(untouched, prs, False, False))
        self.assertEqual(untouched.width, 3)

    def test_build_saved_geometry_check_accepts_separate_body_and_picture(self):
        fix = {"expected_area": {"left": 70, "top": 110, "width": 520, "height": 330}}
        page = {
            "page": 1,
            "body": {"shape_id": 2, "geometry_fix": fix},
            "images": {"items": [{"inserted": True, "shape_id": 3}]},
        }
        shapes = {
            2: {"geometry": {"left": 70, "top": 110, "width": 520, "height": 330, "rotation": 0}},
            3: {"geometry": {"left": 630, "top": 110, "width": 300, "height": 330, "rotation": 0}},
        }
        deviations = []
        deckedit._verify_built_geometry(page, shapes, deviations)
        self.assertEqual(deviations, [])
        self.assertTrue(page["body"]["geometry_ok"])
        self.assertFalse(page["images"]["geometry_checks"][0]["overlap"])

    def test_build_saved_geometry_check_records_overlap_deviation_and_fix(self):
        fix = {"expected_area": {"left": 70, "top": 110, "width": 720, "height": 330}}
        page = {
            "page": 1,
            "body": {"shape_id": 2, "geometry_fix": fix},
            "images": {"items": [{"inserted": True, "shape_id": 3}]},
        }
        shapes = {
            2: {"geometry": {"left": 70, "top": 110, "width": 720, "height": 330, "rotation": 0}},
            3: {"geometry": {"left": 630, "top": 110, "width": 300, "height": 330, "rotation": 0}},
        }
        deviations = []
        deckedit._verify_built_geometry(page, shapes, deviations)
        self.assertEqual([item["kind"] for item in deviations], ["body_image_overlap"])
        self.assertIs(deviations[0]["fix"], fix)
        self.assertFalse(page["body"]["geometry_ok"])

    def test_apply_diff_allows_only_declared_image_shape_replacement(self):
        diff = {
            "slides": {
                "added": [], "removed": [], "reordered": False,
                "changed": [{
                    "slide_id": 256, "fields": {},
                    "shapes": {"added": [{"shape_id": 9}], "removed": [{"shape_id": 2}], "changed": []},
                }],
            },
            "dimensions": {},
        }
        operations = [{"op": "replace_image", "slide_id": 256, "shape_id": 2}]
        replacements = [{"slide_id": 256, "old_shape_id": 2, "new_shape_id": 9}]
        deckedit._validate_apply_diff(diff, operations, replacements)
        diff["slides"]["changed"][0]["shapes"]["added"].append({"shape_id": 10})
        with self.assertRaises(ValueError):
            deckedit._validate_apply_diff(diff, operations, replacements)

    def test_replacement_image_rejects_missing_file_before_modification(self):
        with self.assertRaisesRegex(ValueError, "不存在"):
            deckedit._replacement_image("missing.png", self.root)

    def test_replacement_image_parser_success_and_failure_are_explicit(self):
        image = self.root / "new.bin"
        image.write_bytes(b"real-image-bytes")
        parser = mock.Mock()
        parser.from_file.return_value = types.SimpleNamespace(size=(100, 50))
        pptx_module = types.ModuleType("pptx")
        parts_module = types.ModuleType("pptx.parts")
        image_module = types.ModuleType("pptx.parts.image")
        image_module.Image = parser
        with mock.patch.dict(sys.modules, {
            "pptx": pptx_module, "pptx.parts": parts_module, "pptx.parts.image": image_module,
        }):
            resolved = deckedit._replacement_image("new.bin", self.root)
            self.assertEqual((resolved["native_width"], resolved["native_height"]), (100, 50))
            self.assertEqual(resolved["sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
            parser.from_file.side_effect = ValueError("bad image")
            with self.assertRaisesRegex(ValueError, "不可读或格式不受支持"):
                deckedit._replacement_image("new.bin", self.root)

    def test_build_cli_ok_false_returns_one_and_preserves_report(self):
        expected = {"ok": False, "deviations": [{"kind": "missing_image"}]}

        def fake_build(outline, out, template, report):
            write_json(report, expected)
            return expected

        report = self.root / "build.json"
        with mock.patch.object(deckedit, "build_deck", side_effect=fake_build):
            with redirect_stdout(io.StringIO()):
                code = deckedit.main([
                    "build", "--outline", str(self.root / "outline.json"),
                    "--out", str(self.root / "deck.pptx"), "--report", str(report),
                ])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8")), expected)
        self.assertFalse((self.root / "result.json").exists())

    def test_apply_cli_ok_false_returns_one_and_writes_report(self):
        expected = {"ok": False, "reopened_verified": False}
        report = self.root / "apply.json"
        with mock.patch.object(deckedit, "apply_operations", return_value=expected):
            with redirect_stdout(io.StringIO()):
                code = deckedit.main([
                    "apply", "--deck", str(self.root / "start.pptx"),
                    "--operations", str(self.root / "operations.json"),
                    "--out", str(self.root / "deck.pptx"), "--report", str(report),
                ])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(report.read_text(encoding="utf-8")), expected)
        self.assertFalse((self.root / "result.json").exists())

    def test_verify_cli_ok_false_returns_one_and_writes_report(self):
        report = self.root / "verification.json"
        with redirect_stdout(io.StringIO()):
            code = deckedit.main([
                "verify-artifacts", "--deck", str(self.root / "missing.pptx"), "--out", str(report)
            ])
        self.assertEqual(code, 1)
        written = json.loads(report.read_text(encoding="utf-8"))
        self.assertFalse(written["ok"])
        self.assertIn("PPTX 不存在", written["issues"][0])
        self.assertFalse((self.root / "result.json").exists())

    def test_finalize_partial_exit_semantics_unchanged(self):
        partial = {"status": "partial", "status_reason": "expected"}
        with mock.patch.object(deckedit, "finalize_result", return_value=partial):
            with redirect_stdout(io.StringIO()):
                code = deckedit.main([
                    "finalize", "--case", str(self.root / "case.json"),
                    "--draft", str(self.root / "draft.json"), "--output", str(self.root / "result.json"),
                ])
        self.assertEqual(code, 0)

    def test_finalize_input_failure_preserves_previous_success_bytes(self):
        output = self.root / "result.json"
        previous = b'{"case_id":"C","status":"success"}\n'
        output.write_bytes(previous)
        write_json(self.root / "case.json", {
            "case_id": "C", "output_contract": {"artifacts": ["pptx"]}
        })
        (self.root / "draft.json").write_text("{broken", encoding="utf-8")
        with self.assertRaises(json.JSONDecodeError):
            deckedit.finalize_result(
                self.root / "case.json", self.root / "draft.json", output
            )
        self.assertEqual(output.read_bytes(), previous)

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
            {"page": 2, "title": "补槽标题", "body": "正文文本", "layout_index": blank_index,
             "images": ["pixel.png"]},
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
        self.assertEqual(len(report["geometry_fixes"]), 2)
        for page in report["pages"]:
            self.assertTrue(page["body"]["geometry_ok"], page)
            self.assertTrue(page["images"]["geometry_ok"], page)
            self.assertTrue(all(not item["overlap"] for item in page["images"]["geometry_checks"]))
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


@unittest.skipUnless(importlib.util.find_spec("pptx") is not None, "python-pptx 未安装；跳过 PPTX 集成测试")
class ApplyIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make_deck(self):
        from pptx import Presentation

        make_png(self.root / "old.png")
        prs = Presentation()
        blank = next(layout for layout in prs.slide_layouts if not any(deckedit._layout_capabilities(layout).values()))
        first = prs.slides.add_slide(blank)
        second = prs.slides.add_slide(blank)
        target = first.shapes.add_picture(str(self.root / "old.png"), 100, 120, 400, 200)
        text = first.shapes.add_textbox(100, 400, 500, 100)
        text.text = "old text"
        other = second.shapes.add_picture(str(self.root / "old.png"), 200, 200)
        deck = self.root / "start.pptx"
        prs.save(deck)
        return deck, int(first.slide_id), int(second.slide_id), target, text, other

    def test_replace_image_reopens_hash_geometry_and_non_target_slide(self):
        deck, sid, other_sid, target, _, _ = self.make_deck()
        old_hash = hashlib.sha256(target.image.blob).hexdigest()
        old_geometry = deckedit._geometry(target)
        make_png(self.root / "new.png", width=1, height=2, color=(0, 0, 255, 255))
        operations = self.root / "operations.json"
        write_json(operations, {"operations": [{
            "op": "replace_image", "slide_id": sid, "shape_id": int(target.shape_id),
            "expected_old_sha256": old_hash, "new_image": "new.png",
        }]})
        out = self.root / "deck.pptx"
        result = deckedit.apply_operations(deck, operations, out)
        self.assertTrue(result["ok"])
        self.assertTrue(result["reopened_verified"])
        record = result["image_replacements"][0]
        self.assertEqual(record["old_sha256"], old_hash)
        self.assertEqual(record["original_box"], old_geometry)
        self.assertEqual(record["fit"], "contain")
        self.assertEqual(record["new_geometry"]["width"], 100)
        self.assertEqual(record["new_geometry"]["height"], 200)
        self.assertEqual(record["new_geometry"]["left"], 250)
        self.assertNotEqual(record["new_shape_id"], record["old_shape_id"])
        after = deckedit.inspect_pptx(out)
        target_slide = next(slide for slide in after["slides"] if slide["slide_id"] == sid)
        shapes = deckedit._flatten_shapes(target_slide["shapes"])
        self.assertNotIn(record["old_shape_id"], shapes)
        self.assertEqual(shapes[record["new_shape_id"]]["images"][0]["sha256"], record["new_sha256"])
        changed = {item["slide_id"] for item in result["diff"]["slides"]["changed"]}
        self.assertEqual(changed, {sid})
        self.assertNotIn(other_sid, changed)

    def test_any_failed_guard_leaves_entire_batch_and_out_untouched(self):
        deck, sid, _, target, text, _ = self.make_deck()
        operations = self.root / "operations.json"
        write_json(operations, {"operations": [
            {"op": "set_text", "slide_id": sid, "shape_id": int(text.shape_id),
             "expected_old_text": "old text", "new_text": "must not be saved"},
            {"op": "replace_image", "slide_id": sid, "shape_id": int(target.shape_id),
             "expected_old_sha256": "0" * 64, "new_image": "old.png"},
        ]})
        out = self.root / "deck.pptx"
        out.write_bytes(b"existing-output-must-not-change")
        with self.assertRaisesRegex(ValueError, "expected_old_sha256"):
            deckedit.apply_operations(deck, operations, out)
        self.assertEqual(out.read_bytes(), b"existing-output-must-not-change")
        reopened = deckedit.inspect_pptx(deck)
        slide = next(item for item in reopened["slides"] if item["slide_id"] == sid)
        self.assertEqual(deckedit._flatten_shapes(slide["shapes"])[int(text.shape_id)]["text"], "old text")


if __name__ == "__main__":
    unittest.main()
