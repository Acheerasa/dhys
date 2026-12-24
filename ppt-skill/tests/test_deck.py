# -*- coding: utf-8 -*-
"""deck.py 标准库回归测试；python-pptx 缺失时仅集成类明确 skip。"""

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


MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "deck.py"
SPEC = importlib.util.spec_from_file_location("paper_ppt_deck", MODULE_PATH)
deck = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(deck)


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def valid_outline(title="方法在指定数据集上降低误差", notes=None):
    return {
        "narrative": {
            "question": "Q", "method": "M", "evidence": ["E"],
            "conclusion": "C", "limitations": "L",
        },
        "pages": [{
            "page": 1, "title": title,
            "points": ["误差下降 2%", "保留全部对照"],
            "notes": notes or "过渡：解释基线选择；强调：适用边界；补充：说明置信区间。",
            "source": {"type": "section", "ref": "Sec. 2", "page": 3},
            "figure_refs": [],
        }],
    }


def make_pdf(path, pages):
    objects = [
        f"{index + 1} 0 obj\n<< /Type /Page /Parent 99 0 R >>\nendobj\n".encode()
        for index in range(pages)
    ]
    Path(path).write_bytes(b"%PDF-1.4\n" + b"".join(objects) + b"%%EOF\n")


def make_png(path, width=1, height=1):
    def chunk(kind, payload):
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\xff\x00\x00\xff" * width for _ in range(height))
    Path(path).write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def make_pptx(path, notes=True):
    presentation = """<?xml version="1.0" encoding="UTF-8"?>
<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
 <p:sldIdLst><p:sldId id="256" r:id="rId1"/><p:sldId id="257" r:id="rId2"/></p:sldIdLst>
</p:presentation>"""
    rels = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
 <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>
</Relationships>"""
    group = """<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
 <p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/>
 <a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>"""
    shape = """<p:sp><p:nvSpPr><p:cNvPr id="2" name="Text"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>
 <p:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="1000000" cy="1000000"/></a:xfrm>
 <a:prstGeom prst="rect"><a:avLst/></a:prstGeom></p:spPr>
 <p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:r><a:t>{text}</a:t></a:r></a:p></p:txBody></p:sp>"""
    slide1 = """<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>
 """ + group + shape.format(text="标题一") + """
 </p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>"""
    slide2 = slide1.replace("标题一", "标题二")
    slide1_rels = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>
</Relationships>"""
    notes_shape = shape.replace("<p:nvPr/>", '<p:nvPr><p:ph type="body" idx="1"/></p:nvPr>')
    notes_xml = """<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><p:cSld><p:spTree>
 """ + group + notes_shape.format(text="第一页备注") + """
 </p:spTree></p:cSld></p:notes>"""
    root_rels = """<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
</Relationships>"""
    content_types = """<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="xml" ContentType="application/xml"/>
 <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
 <Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
 <Override PartName="/ppt/slides/slide2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
""" + (""" <Override PartName="/ppt/notesSlides/notesSlide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>
 <Override PartName="/ppt/notesSlides/notesSlide2.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>
""" if notes else "") + "</Types>"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", root_rels)
        archive.writestr("ppt/presentation.xml", presentation)
        archive.writestr("ppt/_rels/presentation.xml.rels", rels)
        archive.writestr("ppt/slides/slide1.xml", slide1)
        archive.writestr("ppt/slides/slide2.xml", slide2)
        if notes:
            archive.writestr("ppt/slides/_rels/slide1.xml.rels", slide1_rels)
            archive.writestr("ppt/slides/_rels/slide2.xml.rels", slide1_rels.replace("notesSlide1", "notesSlide2"))
            archive.writestr("ppt/notesSlides/notesSlide1.xml", notes_xml)
            archive.writestr("ppt/notesSlides/notesSlide2.xml", notes_xml.replace("第一页", "第二页"))


class DeckUnitTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make_delivery(self):
        pptx = self.root / "deck.pptx"
        pdf = self.root / "deck.pdf"
        png_dir = self.root / "png"
        png_dir.mkdir(exist_ok=True)
        make_pptx(pptx)
        make_pdf(pdf, 2)
        make_png(png_dir / "1.png")
        make_png(png_dir / "2.png")
        evidence = self.root / "evidence.json"
        write_json(evidence, [
            {"page": 1, "source": "图1, p.3", "verified": True},
            {"page": 2, "source": {"type": "section", "ref": "Discussion", "page": 8}, "verified": True},
        ])
        return pptx, pdf, png_dir, evidence

    def test_validate_preserves_narrative_notes_and_source_gates(self):
        result = deck.validate_outline({"narrative": {}, "pages": []})
        self.assertFalse(result["valid"])
        for field in ("question", "method", "evidence", "conclusion", "limitations"):
            self.assertTrue(any(field in issue for issue in result["issues"]))

    def test_generic_titles_require_claims_except_explicit_cover_section(self):
        for title in ("方法", "结果", "讨论", "结论", "Methods", "Results"):
            with self.subTest(title=title):
                outline = valid_outline(title=title)
                validated = deck.validate_outline(outline)
                checked = deck.check_outline(outline, {"figures": [], "tables": []})
                self.assertFalse(validated["valid"])
                self.assertFalse(checked["consistent"])
                self.assertIn("页级主张", "；".join(validated["issues"] + checked["problems"]))
        for role in ("cover", "section"):
            with self.subTest(role=role):
                outline = valid_outline(title="Methods")
                outline["pages"][0]["role"] = role
                self.assertTrue(deck.validate_outline(outline)["valid"])
                self.assertTrue(deck.check_outline(outline, {"figures": [], "tables": []})["consistent"])

    def test_notes_cannot_be_an_incomplete_copy_of_visible_text(self):
        for notes in ("误差下降", "误差下降 2%", "方法在指定数据集上降低误差\n保留全部对照", "强调：误差下降"):
            with self.subTest(notes=notes):
                outline = valid_outline(notes=notes)
                self.assertFalse(deck.validate_outline(outline)["valid"])
                checked = deck.check_outline(outline, {"figures": [], "tables": []})
                self.assertFalse(checked["consistent"])
                self.assertIn("不完整重复", "；".join(checked["problems"]))
        good = valid_outline(notes="过渡：先解释基线；强调：误差下降 2% 仅限当前数据集；补充：说明置信区间。")
        self.assertTrue(deck.validate_outline(good)["valid"])
        self.assertTrue(deck.check_outline(good, {"figures": [], "tables": []})["consistent"])

    def test_check_body_string_and_evidence_source_keep_figure_table_types_aligned(self):
        outline = valid_outline()
        page = outline["pages"][0]
        page.pop("points")
        page["body"] = "表1 给出全部对照结果"
        page["figure_refs"] = ["图1"]
        page["source"] = {"type": "figure", "ref": "图1", "page": 4}
        paper = {"figures": ["图1"], "tables": ["表1"]}
        wrong_body = deck.check_outline(outline, paper)
        self.assertFalse(wrong_body["consistent"])
        self.assertIn("图/表类型必须一致", "；".join(wrong_body["problems"]))
        page["figure_refs"] = ["表1"]
        page["source"] = {"type": "figure", "ref": "表1", "page": 4}
        wrong_source = deck.check_outline(outline, paper)
        self.assertFalse(wrong_source["consistent"])
        self.assertIn("source.type=figure", "；".join(wrong_source["problems"]))
        page["source"]["type"] = "table"
        self.assertTrue(deck.check_outline(outline, paper)["consistent"])

    def test_evidence_distinguishes_figure_and_table_with_same_number(self):
        outline = {"pages": [{"page": 1, "figure_refs": ["图1", "表1"]}]}
        good = deck.check_evidence(outline, {"figures": ["Figure 1"], "tables": ["Table 1"]})
        self.assertTrue(good["consistent"], good["problems"])
        bad = deck.check_evidence(outline, {"figures": ["1"], "tables": []})
        self.assertFalse(bad["consistent"])
        self.assertIn("表1", bad["problems"][0])

    def test_check_reports_undeclared_body_reference(self):
        outline = {"pages": [{"page": 1, "title": "T", "points": ["见图2"], "figure_refs": []}]}
        result = deck.check_outline(outline, {"figures": ["2"], "tables": []})
        self.assertFalse(result["consistent"])
        self.assertIn("未在 figure_refs 声明", result["problems"][0])

    def test_verify_artifacts_checks_real_files_pages_notes_and_evidence(self):
        pptx, pdf, png_dir, evidence = self.make_delivery()
        report = deck.verify_artifacts(
            pptx, pdf=pdf, png_dir=png_dir, evidence_map=evidence,
            expected_slides=2, require_pdf=True, require_png=True,
            require_notes=True, require_evidence=True,
        )
        self.assertTrue(report["ok"], report["issues"])
        self.assertEqual(report["slide_count"], 2)
        self.assertTrue(report["reopened"])
        self.assertTrue(report["editable"])
        self.assertTrue(report["render_ok"])
        self.assertFalse(report["visual_qc"])
        self.assertEqual(report["evidence"]["covered_pages"], [1, 2])
        (png_dir / "2.png").unlink()
        failed = deck.verify_artifacts(pptx, pdf=pdf, png_dir=png_dir, evidence_map=evidence)
        self.assertFalse(failed["ok"])
        self.assertFalse(failed["render_ok"])

    def test_verify_rejects_missing_notes_and_incomplete_evidence(self):
        pptx, pdf, png_dir, _ = self.make_delivery()
        evidence = self.root / "bad-evidence.json"
        write_json(evidence, [{"page": 1, "source": "图1", "verified": "true"}])
        report = deck.verify_artifacts(pptx, pdf=pdf, png_dir=png_dir, evidence_map=evidence, require_evidence=True)
        self.assertFalse(report["ok"])
        self.assertIn("verified 必须是 JSON 布尔值", "；".join(report["issues"]))
        self.assertIn("未覆盖页面：[2]", "；".join(report["issues"]))
        without_notes = self.root / "without-notes.pptx"
        make_pptx(without_notes, notes=False)
        failed = deck.verify_artifacts(without_notes, require_notes=True)
        self.assertIn("缺备注", "；".join(failed["issues"]))

    def test_pdf_page_count_prefers_pypdf(self):
        pdf = self.root / "deck.pdf"
        make_pdf(pdf, 1)
        reader = mock.Mock(return_value=types.SimpleNamespace(pages=[object(), object(), object()]))
        fake = types.SimpleNamespace(PdfReader=reader)
        with mock.patch.dict(sys.modules, {"pypdf": fake}):
            result = deck._pdf_page_count(pdf)
        self.assertEqual((result["ok"], result["page_count"], result["method"]), (True, 3, "pypdf"))

    def test_pdf_page_count_uses_pymupdf_then_pdfinfo(self):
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
            result = deck._pdf_page_count(pdf)
        self.assertEqual((result["page_count"], result["method"]), (2, "PyMuPDF"))
        completed = types.SimpleNamespace(returncode=0, stdout="Title: x\nPages: 4\n", stderr="")
        with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": None}):
            with mock.patch.object(deck.shutil, "which", return_value="pdfinfo"):
                with mock.patch.object(deck.subprocess, "run", return_value=completed) as run:
                    result = deck._pdf_page_count(pdf)
        self.assertEqual((result["page_count"], result["method"]), (4, "pdfinfo"))
        self.assertEqual(run.call_args.kwargs["timeout"], 60)

    def test_pdf_regex_fallback_is_limited_and_fails_closed(self):
        pdf = self.root / "deck.pdf"
        make_pdf(pdf, 2)
        with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": None}):
            with mock.patch.object(deck.shutil, "which", return_value=None):
                result = deck._pdf_page_count(pdf)
                self.assertEqual(result["page_count"], 2)
                self.assertIn("压缩对象流", result["limitation"])
                pdf.write_bytes(b"%PDF-1.7\ncompressed object streams only\n%%EOF")
                failed = deck._pdf_page_count(pdf)
        self.assertFalse(failed["ok"])
        self.assertIsNone(failed["page_count"])

    def test_finalize_success_uses_actual_counts_and_writes_readback(self):
        pptx, pdf, png_dir, evidence = self.make_delivery()
        case = {
            "case_id": "CASE-1",
            "output_contract": {"required_fields": ["narrative", "deck.path"], "artifacts": ["pptx", "pdf", "png"], "slide_count": 2},
            "custom_case_metadata": "must not replace draft",
        }
        draft = {
            "case_id": "CASE-1", "status": "success",
            "narrative": {"question": "Q", "method": "M", "evidence": ["图1"], "conclusion": "C", "limitations": "L"},
            "outline": [
                {"page": 1, "title": "标题一", "source": "图1"},
                {"page": 2, "title": "标题二", "source": "Discussion"},
            ],
            "deck": {"path": str(pptx), "slide_count": 2, "editable": True},
            "export": {"path": str(pdf), "png_dir": str(png_dir), "render_ok": True},
            "evidence_map": str(evidence), "custom_original_field": {"kept": True},
        }
        write_json(self.root / "case.json", case)
        write_json(self.root / "draft.json", draft)
        result = deck.finalize_result(self.root / "case.json", self.root / "draft.json", self.root / "result.json")
        self.assertEqual(result["status"], "success", result.get("status_reason"))
        self.assertEqual(result["deck"]["slide_count"], 2)
        self.assertTrue(result["verification"]["render_ok"])
        self.assertEqual(result["custom_original_field"], {"kept": True})
        self.assertEqual(json.loads((self.root / "result.json").read_text(encoding="utf-8")), result)

    def test_finalize_failures_are_partial_and_specific(self):
        pptx, pdf, png_dir, evidence = self.make_delivery()
        case = {"case_id": "C", "output_contract": {"artifacts": ["pptx", "pdf"], "slide_count": 2}}
        draft = {
            "case_id": "OTHER", "status": "success",
            "deck": {"path": str(pptx), "slide_count": 99},
            "export": {"path": str(pdf), "png_dir": str(png_dir), "render_ok": True},
            "evidence_map": str(evidence),
        }
        write_json(self.root / "case.json", case)
        write_json(self.root / "draft.json", draft)
        result = deck.finalize_result(self.root / "case.json", self.root / "draft.json", self.root / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertIn("case_id 严格不匹配", result["status_reason"])
        self.assertIn("slide_count=99", result["status_reason"])
        self.assertEqual(result["deck"]["slide_count"], 2)
        draft["case_id"] = "C"
        draft["deck"]["slide_count"] = 2
        draft["export"]["path"] = str(self.root / "missing.pdf")
        write_json(self.root / "draft.json", draft)
        missing = deck.finalize_result(self.root / "case.json", self.root / "draft.json", self.root / "result.json")
        self.assertEqual(missing["status"], "partial")
        self.assertIn("PDF 不存在", missing["status_reason"])
        self.assertFalse(missing["export"]["render_ok"])

    def test_finalize_rejects_unknown_contract_and_corrupt_pptx(self):
        bad = self.root / "bad.pptx"
        bad.write_bytes(b"not a zip")
        write_json(self.root / "case.json", {"case_id": "C", "output_contract": {"unknown": True}})
        write_json(self.root / "draft.json", {
            "case_id": "C", "status": "success", "deck": {"path": str(bad)},
            "export": {"path": "missing.pdf", "png_dir": "missing"},
            "evidence_map": [],
        })
        result = deck.finalize_result(self.root / "case.json", self.root / "draft.json", self.root / "result.json")
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["output_contract_recognized"])
        self.assertIn("ZIP/XML", result["status_reason"])

    def test_validate_and_build_do_not_write_result_json(self):
        outline = self.root / "outline.json"
        write_json(outline, {"narrative": {}, "pages": []})
        with redirect_stdout(io.StringIO()):
            self.assertEqual(deck.main(["validate", str(outline)]), 1)
        self.assertFalse((self.root / "result.json").exists())
        with mock.patch.object(deck, "build_deck", return_value={"ok": True}):
            with redirect_stdout(io.StringIO()):
                code = deck.main(["build", str(outline), "--out", str(self.root / "result.json")])
        self.assertEqual(code, 2)
        self.assertFalse((self.root / "result.json").exists())

    def test_build_cli_supports_legacy_positional_and_output_directory(self):
        expected = {"ok": True, "deviations": []}
        with mock.patch.object(deck, "build_deck", return_value=expected) as build:
            with redirect_stdout(io.StringIO()):
                code = deck.main([
                    "build", "/app/work/outline.json", "--template", "/input/t.pptx",
                    "--out", "/app/output", "--report", "/app/work/build.json",
                ])
        self.assertEqual(code, 0)
        build.assert_called_once_with(
            "/app/work/outline.json", "/app/output", "/input/t.pptx", "/app/work/build.json", None
        )
        self.assertEqual(deck._deck_output_path("/app/output"), Path("/app/output/deck.pptx"))

    def test_build_cli_supports_named_outline_and_missing_dependency_is_honest(self):
        outline = self.root / "outline.json"
        write_json(outline, {"pages": [{"title": "T", "points": ["P"]}]})
        with mock.patch.object(deck, "build_deck", side_effect=deck.PptxDependencyError("python-pptx unavailable")) as build:
            stderr = io.StringIO()
            with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
                code = deck.main(["build", "--outline", str(outline), "--out", str(self.root / "deck.pptx")])
        self.assertEqual(code, 2)
        build.assert_called_once()
        self.assertIn("python-pptx", stderr.getvalue())
        self.assertFalse((self.root / "deck.pptx").exists())
        self.assertFalse((self.root / "result.json").exists())

    def test_slide_contract_aliases_and_dict_bounds(self):
        self.assertEqual(deck._slide_bounds({"slide_count": {"exact": 8, "max": 10}}), (8, 10))
        self.assertEqual(deck._slide_bounds({"slides": {"count": 6, "max": 9}}), (6, 9))
        self.assertEqual(deck._slide_bounds({"max_slides": 12}), (None, 12))
        self.assertEqual(deck._slide_bounds({"slide_count": True, "page_limit": "12"}), (None, None))

    def test_default_layout_uses_real_placeholders_not_fixed_index(self):
        def layout(name, kinds):
            item = mock.Mock()
            item.name = name
            item.placeholders = []
            for kind in kinds:
                shape = mock.Mock()
                shape.placeholder_format.type = kind
                item.placeholders.append(shape)
            return item

        prs = mock.Mock()
        prs.slide_layouts = [layout("Blank", []), layout("Title", [13]), layout("Content", [13, 7])]
        selected, record = deck._select_build_layout(prs, {})
        self.assertEqual(record["index"], 2)
        self.assertEqual(selected.name, "Content")
        with self.assertRaises(ValueError):
            deck._select_build_layout(prs, {"layout_index": True})

    def test_contain_picture_preserves_aspect_ratio(self):
        picture = mock.Mock()
        picture.width, picture.height = 200, 100
        deck._contain_picture(picture, (10, 20, 300, 300))
        self.assertEqual((picture.width, picture.height, picture.left, picture.top), (300, 150, 10, 95))


@unittest.skipUnless(importlib.util.find_spec("pptx") is not None, "python-pptx 未安装；跳过真实 PPTX 集成测试")
class BuildIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_build_reopens_real_pptx_and_persists_notes_evidence_and_images(self):
        make_png(self.root / "pixel.png")
        outline = self.root / "outline.json"
        write_json(outline, {"pages": [{
            "page": 1, "title": "方法降低误差", "points": ["误差下降", "保留对照"],
            "notes": "过渡：接着说明误差来源；强调：结论只适用于本数据集。",
            "source": {"type": "figure", "ref": "图3", "page": 5},
            "figure_refs": ["图3"], "images": [{"path": "pixel.png", "ref": "图3"}],
        }]})
        report_path = self.root / "build.json"
        report = deck.build_deck(outline, self.root / "deck.pptx", report_path=report_path)
        self.assertTrue(report["ok"], report["deviations"])
        self.assertEqual(report["actual_slide_count"], 1)
        self.assertEqual(report["notes_pages"], 1)
        self.assertIn("过渡", report["pages"][0]["actual_notes"])
        self.assertEqual(report["pages"][0]["actual_image_count"], 1)
        self.assertTrue(Path(report["evidence_map"]).is_file())
        # build 只生成待科学核验的映射；结构核验不能把它误当作 verified=true。
        verification = deck.verify_artifacts(
            self.root / "deck.pptx", expected_slides=1,
            evidence_map=report["evidence_map"], require_notes=True,
        )
        self.assertTrue(verification["ok"], verification["issues"])
        self.assertIn("过渡", verification["slides"][0]["notes"])
        self.assertFalse(verification["evidence"]["scientific_accuracy_certified"])
        pending = deck.verify_artifacts(
            self.root / "deck.pptx", evidence_map=report["evidence_map"], require_evidence=True,
        )
        self.assertFalse(pending["ok"])
        self.assertIn("verified 必须为 true", "；".join(pending["issues"]))

    def test_saved_geometry_checks_content_bounds_and_allows_background(self):
        from pptx import Presentation
        make_png(self.root / "pixel.png")
        prs = Presentation()
        blank = next((layout for layout in prs.slide_layouts if not layout.placeholders), prs.slide_layouts[-1])
        slide = prs.slides.add_slide(blank)
        # 越界模板式背景不是本次正文/插图，不应误报。
        slide.shapes.add_picture(
            str(self.root / "pixel.png"), -5000, 0,
            width=int(prs.slide_width) + 10000, height=int(prs.slide_height),
        )
        body = slide.shapes.add_textbox(-1, 100, 1000, 1000)
        picture = slide.shapes.add_picture(
            str(self.root / "pixel.png"), int(prs.slide_width) - 10, 100, width=100, height=100,
        )
        body_id, picture_id = int(body.shape_id), int(picture.shape_id)
        path = self.root / "geometry.pptx"
        prs.save(path)
        reopened = Presentation(str(path))
        expected = [{
            "page": 1, "body_shape_id": body_id,
            "images": [{"inserted": True, "shape_id": picture_id}],
        }]
        deviations = deck._content_geometry_deviations(reopened, expected)
        self.assertEqual({item["kind"] for item in deviations}, {"body_out_of_bounds", "image_out_of_bounds"})
        self.assertEqual(
            deviations[0]["slide_size_emu"],
            {"width": int(reopened.slide_width), "height": int(reopened.slide_height)},
        )

    def test_template_examples_removed_and_layout_master_retained(self):
        from pptx import Presentation
        prs = Presentation()
        content_index = next(
            index for index, layout in enumerate(prs.slide_layouts)
            if all(deck._layout_capabilities(layout).values())
        )
        prs.slides.add_slide(prs.slide_layouts[content_index])
        template = self.root / "template.pptx"
        prs.save(template)
        outline = self.root / "outline.json"
        write_json(outline, {"pages": [{
            "title": "模板页", "points": ["一"], "notes": "补充证据。",
            "source": "Sec. 2", "layout_index": content_index,
        }]})
        report = deck.build_deck(outline, self.root / "deck.pptx", template_path=template)
        self.assertTrue(report["ok"], report["deviations"])
        self.assertEqual(report["removed_template_slides"], 1)
        self.assertEqual(report["actual_slide_count"], 1)
        reopened = Presentation(str(self.root / "deck.pptx"))
        self.assertEqual(len(reopened.slide_masters), len(prs.slide_masters))
        self.assertEqual(reopened.slides[0].slide_layout.name, prs.slide_layouts[content_index].name)


if __name__ == "__main__":
    unittest.main()
