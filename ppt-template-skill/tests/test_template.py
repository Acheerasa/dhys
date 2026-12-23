# -*- coding: utf-8 -*-
"""无第三方依赖的确定性测试；PPTX 集成测试需要运行时 python-pptx。"""

import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
import zlib


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "template.py"
SPEC = importlib.util.spec_from_file_location("template_helper", SCRIPT)
template = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(template)


def png_chunk(kind, payload):
    return len(payload).to_bytes(4, "big") + kind + payload + (zlib.crc32(kind + payload) & 0xFFFFFFFF).to_bytes(4, "big")


PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n"
    + png_chunk(b"IHDR", (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00")
    + png_chunk(b"IDAT", zlib.compress(b"\x00\xff\xff\xff\xff"))
    + png_chunk(b"IEND", b"")
)


def write_minimal_pptx(path):
    """用标准库构造含一页、slide→layout→master 关系的有效 OOXML 包。"""
    path = Path(path)
    parts = {
        "[Content_Types].xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
 <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
 <Default Extension="xml" ContentType="application/xml"/>
 <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
 <Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>
 <Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>
 <Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
</Types>""",
        "_rels/.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
</Relationships>""",
        "ppt/presentation.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
 <p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst>
 <p:sldIdLst><p:sldId id="256" r:id="rId2"/></p:sldIdLst>
 <p:sldSz cx="9144000" cy="5143500"/><p:notesSz cx="5143500" cy="9144000"/>
</p:presentation>""",
        "ppt/_rels/presentation.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>
 <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
</Relationships>""",
        "ppt/slideMasters/slideMaster1.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
 <p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld>
 <p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
 <p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
</p:sldMaster>""",
        "ppt/slideMasters/_rels/slideMaster1.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
</Relationships>""",
        "ppt/slideLayouts/slideLayout1.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" type="blank" preserve="1">
 <p:cSld name="Blank"><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMapOvr><a:overrideClrMapping bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/></p:clrMapOvr>
</p:sldLayout>""",
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>
</Relationships>""",
        "ppt/slides/slide1.xml": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
 <p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr></p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sld>""",
        "ppt/slides/_rels/slide1.xml.rels": """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
 <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
</Relationships>""",
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text.encode("utf-8"))
    return path


def successful_verification(**kwargs):
    return {
        "ok": True, "status": "success", "problems": [],
        "pptx": {"ok": True, "path": kwargs.get("pptx"), "reopened": True},
        "render_ok": None, "matches_pptx": None, "visual_qc": None,
        "evidence_scope": {"pptx": "test double; real verification covered by conditional integration"},
    }


class FakeCell:
    def __init__(self, text=""):
        self.text = text


class FakeRow:
    def __init__(self, cells):
        self.cells = cells


class FakeTable:
    def __init__(self, cells):
        self.cells = [[FakeCell(value) for value in row] for row in cells]
        self.rows = [FakeRow(row) for row in self.cells]
        self.columns = [object() for _ in cells[0]]

    def cell(self, row, column):
        return self.cells[row][column]


class FakeTableShape:
    shape_type = 19
    shape_id = 2
    name = "Source Table"
    has_table = True
    has_text_frame = False

    def __init__(self, cells, box):
        self.table = FakeTable(cells)
        self.left, self.top, self.width, self.height = box


class FakePictureShape:
    shape_type = 13
    shape_id = 3
    name = "Picture"
    has_table = False
    has_text_frame = False

    def __init__(self, box):
        self.left, self.top, self.width, self.height = box


class FakeShapes:
    def __init__(self, shapes=()):
        self.items = list(shapes)
        self.title = None

    def __iter__(self):
        return iter(self.items)

    def add_table(self, rows, columns, left, top, width, height):
        shape = FakeTableShape([[""] * columns for _ in range(rows)], [left, top, width, height])
        self.items.append(shape)
        return shape


class FakeSlide:
    def __init__(self, shapes):
        self.shapes = shapes
        self.slide_layout = type("Layout", (), {"name": "Fake"})()
        self.notes_slide = type("Notes", (), {
            "notes_text_frame": type("Frame", (), {"text": ""})(),
        })()


class FakePresentation:
    slide_width = 1000
    slide_height = 500

    def __init__(self, slide):
        self.slides = [slide]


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


class TableAndGeometryTests(unittest.TestCase):
    def test_table_extract_rebuild_and_cell_geometry_verification(self):
        cells = [["指标", "数值"], ["准确率", "98.6%"]]
        source_shape = FakeTableShape(cells, [100, 50, 400, 200])
        extracted = template._extract_slide(FakeSlide(FakeShapes([source_shape])), 1000, 500)
        self.assertEqual(extracted["body"], "")
        self.assertEqual(extracted["tables"][0]["cells"], cells)
        target_slide = FakeSlide(FakeShapes())
        record = template._rebuild_table(
            target_slide, extracted["tables"][0], [0, 0, 1000, 500],
            FakePresentation(target_slide), lambda value: value,
        )
        self.assertEqual(record["expected_box"], [100, 50, 400, 200])
        self.assertEqual(template._table_actual(target_slide.shapes.items[-1])["cells"], cells)

        expected = [{
            "expected_text": [], "expected_image_count": 0, "expected_table_count": 1,
            "expected_tables": [record],
        }]
        with tempfile.TemporaryDirectory() as root:
            fixture = write_minimal_pptx(Path(root) / "valid.pptx")
            with mock.patch.object(template, "_require_pptx", return_value=(lambda path: FakePresentation(target_slide), None)):
                verified = template.verify_pptx(fixture, expected)
                self.assertTrue(verified["ok"], verified["problems"])
                wrong = json.loads(json.dumps(expected))
                wrong[0]["expected_tables"][0]["cells"][1][1] = "0%"
                failed = template.verify_pptx(fixture, wrong)
            self.assertFalse(failed["ok"])
            self.assertTrue(any("单元格 (2,2) 文本不一致" in problem for problem in failed["problems"]))

    def test_verify_shape_bounds_failure_with_fake_slide_only(self):
        shape = FakeTableShape([["x"]], [14000, 0, 100, 100])
        slide = FakeSlide(FakeShapes([shape]))
        with tempfile.TemporaryDirectory() as root:
            fixture = write_minimal_pptx(Path(root) / "valid.pptx")
            with mock.patch.object(template, "_require_pptx", return_value=(lambda path: FakePresentation(slide), None)):
                result = template.verify_pptx(fixture)
        self.assertFalse(result["ok"])
        self.assertTrue(any("严重越界" in problem for problem in result["problems"]))
        self.assertEqual(result["shape_bounds"]["scope"].split("；")[0], "仅逐页 slide.shapes 顶层 shape")

    def test_table_picture_overlap_check_ignores_grid_and_rounding(self):
        table = FakeTableShape([["x"]], [0, 0, 100000, 100000])
        separate = FakePictureShape([100000, 0, 100000, 100000])
        self.assertEqual(template._table_picture_overlap_issues([table, separate]), [])
        rounding = FakePictureShape([100000 - template.CONTENT_OVERLAP_TOLERANCE_EMU, 0, 100000, 100000])
        self.assertEqual(template._table_picture_overlap_issues([table, rounding]), [])
        overlap = FakePictureShape([50000, 50000, 100000, 100000])
        issues = template._table_picture_overlap_issues([table, overlap])
        self.assertEqual(len(issues), 1)
        self.assertIn("重叠", issues[0])

    def test_overlap_gate_is_limited_to_generated_page_expectations(self):
        table = FakeTableShape([["x"]], [0, 0, 100000, 100000])
        picture = FakePictureShape([50000, 50000, 100000, 100000])
        slide = FakeSlide(FakeShapes([table, picture]))
        inventory = template._slide_actual(slide, 1)
        self.assertFalse(any("重叠" in issue for issue in inventory["issues"]))
        generated = template._slide_actual(slide, 1, {"images": [], "tables": []})
        self.assertTrue(any("重叠" in issue for issue in generated["issues"]))

    def test_explicit_slide_count_is_not_overridden_by_expectations(self):
        slide = FakeSlide(FakeShapes())
        with tempfile.TemporaryDirectory() as root:
            fixture = write_minimal_pptx(Path(root) / "valid.pptx")
            with mock.patch.object(template, "_require_pptx", return_value=(lambda path: FakePresentation(slide), None)):
                result = template.verify_pptx(fixture, expected_slides=[{}], expected_slide_count=2)
        self.assertFalse(result["ok"])
        self.assertTrue(any("显式预期 2" in problem for problem in result["problems"]))


class FinalizeTests(unittest.TestCase):
    def make_case(self, root):
        root = Path(root)
        write_minimal_pptx(root / "deck.pptx")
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

            self.assertTrue(template._zip_integrity(Path(root) / "deck.pptx")["ok"])
            # 本测试只隔离 finalize 状态/重读逻辑；真实复验由条件集成测试执行。
            with mock.patch.object(template, "verify_artifacts", side_effect=successful_verification) as verified, \
                    mock.patch.object(template, "_load_json", side_effect=tracked_load_json):
                result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "success")
            self.assertEqual(verified.call_args.kwargs["pptx"], str(Path(root) / "deck.pptx"))
            self.assertTrue(result["verification"]["ok"])
            self.assertEqual(result["case_id"], "case-42")
            self.assertTrue(output.exists())
            self.assertTrue(result["finalization"]["reread_verified"])
            self.assertEqual(len(readbacks), 2)
            self.assertFalse(readbacks[0]["finalization"]["reread_verified"])
            self.assertEqual(readbacks[1], result)
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)

    def test_fake_pptx_is_partial_and_still_double_reread(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            (Path(root) / "deck.pptx").write_bytes(b"fake-pptx-bytes")
            result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "partial")
            self.assertFalse(result["verification"]["ok"])
            self.assertIn("独立 verify-artifacts 核验失败", result["status_reason"])
            self.assertTrue(result["finalization"]["reread_verified"])
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)

    def test_finalize_verifies_declared_pdf_and_png_and_overwrites_claims(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            root = Path(root)
            (root / "deck.pdf").write_bytes(b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n%%EOF\n")
            (root / "png").mkdir()
            (root / "png" / "page1.png").write_bytes(PNG_1X1)
            case_data = json.loads(case.read_text(encoding="utf-8"))
            case_data["output_contract"]["required_files"] += ["deck.pdf", "png"]
            case.write_text(json.dumps(case_data), encoding="utf-8")
            draft_data = json.loads(draft.read_text(encoding="utf-8"))
            draft_data.update({
                "export": {"path": "deck.pdf", "render_ok": True, "matches_pptx": True},
                "png_dir": "png", "verification": {"ok": True, "visual_qc": True},
            })
            draft.write_text(json.dumps(draft_data), encoding="utf-8")
            with mock.patch.object(template, "verify_artifacts", side_effect=successful_verification) as verified:
                result = template.finalize_result(case, draft, output)
            self.assertEqual(result["status"], "success")
            self.assertEqual(verified.call_args.kwargs["pdf"], str(root / "deck.pdf"))
            self.assertEqual(verified.call_args.kwargs["png_dir"], str(root / "png"))
            self.assertIsNone(result["verification"]["visual_qc"])
            self.assertIn("declared_inputs", result["verification"]["finalize_evidence"])

    def test_finalize_forwards_explicit_content_template_and_slide_count(self):
        with tempfile.TemporaryDirectory() as root:
            case, draft, output = self.make_case(root)
            root = Path(root)
            for name in ("source.pptx", "template.pptx", "top.json", "nested.json", "verification.json"):
                (root / name).write_text("declared evidence", encoding="utf-8")
            variants = (
                ({"adaptation_report": "top.json", "expected_slides": 1}, "top.json"),
                ({"report": {"adaptation_report": {"path": "nested.json"}}}, "nested.json"),
            )
            for additions, expected_report in variants:
                with self.subTest(expected_report=expected_report):
                    draft_data = {
                        "case_id": "case-42", "status": "success",
                        "deck": {"path": "deck.pptx", "slide_count": 1},
                        "source": {"path": "source.pptx"}, "template": "template.pptx",
                        "verification": {"path": "verification.json"},
                    }
                    draft_data.update(additions)
                    draft.write_text(json.dumps(draft_data), encoding="utf-8")
                    with mock.patch.object(template, "verify_artifacts", side_effect=successful_verification) as verified:
                        result = template.finalize_result(case, draft, output)
                    self.assertEqual(result["status"], "success")
                    kwargs = verified.call_args.kwargs
                    self.assertEqual(kwargs["source"], str(root / "source.pptx"))
                    self.assertEqual(kwargs["expectations"], str(root / expected_report))
                    self.assertNotEqual(kwargs["expectations"], str(root / "verification.json"))
                    self.assertEqual(kwargs["template"], str(root / "template.pptx"))
                    self.assertEqual(kwargs["expected_slides"], 1)
                    self.assertFalse(kwargs["_allow_implicit_expectations"])
                    self.assertEqual(
                        result["verification"]["finalize_evidence"]["declared_inputs"]["expectations"],
                        str(root / expected_report),
                    )

    def test_declared_missing_source_or_expectations_is_partial(self):
        for draft_key, argument, filename in (
            ("source", "source", "missing-source.pptx"),
            ("adaptation_report", "expectations", "missing-expectations.json"),
        ):
            with self.subTest(argument=argument), tempfile.TemporaryDirectory() as root:
                case, draft, output = self.make_case(root)
                root = Path(root)
                draft_data = json.loads(draft.read_text(encoding="utf-8"))
                draft_data[draft_key] = filename
                draft.write_text(json.dumps(draft_data), encoding="utf-8")
                deck_result = {"ok": True, "problems": [], "slide_count": 1, "reopened": True}
                with mock.patch.object(template, "verify_pptx", return_value=deck_result):
                    direct = template.verify_artifacts(
                        str(root / "deck.pptx"), **{argument: str(root / filename)},
                    )
                    result = template.finalize_result(case, draft, output)
                self.assertEqual(direct["status"], "partial")
                self.assertTrue(any(filename in problem for problem in direct["problems"]))
                self.assertEqual(result["status"], "partial")
                self.assertIn(filename, result["status_reason"])
                self.assertIn("独立 verify-artifacts 核验失败", result["status_reason"])
                self.assertTrue(result["finalization"]["reread_verified"])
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


class ExecutePipelineTests(unittest.TestCase):
    def make_inputs(self, root):
        root = Path(root)
        write_minimal_pptx(root / "deck.pptx")
        (root / "source.pptx").write_text("source", encoding="utf-8")
        (root / "template.pptx").write_text("template", encoding="utf-8")
        (root / "mapping.json").write_text(json.dumps({"layouts": {"default": "Title and Content"}}), encoding="utf-8")
        (root / "deck.pdf").write_bytes(b"%PDF-1.4\n")
        (root / "png").mkdir()
        (root / "png" / "page1.png").write_bytes(PNG_1X1)
        case = {
            "case_id": "execute-case",
            "output_contract": {
                "required_files": ["deck.pptx", "deck.pdf", "png", "adaptation.json", "verification.json", "template_map.json"],
                "required_fields": [
                    "case_id", "status", "source.path", "template.path", "mapping.path",
                    "adaptation_report.path", "deck.path", "export.path", "verification.ok",
                ],
            },
        }
        (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
        return root

    def test_execute_supplies_evidence_and_finalizes(self):
        with tempfile.TemporaryDirectory() as root:
            root = self.make_inputs(root)
            adaptation = {
                "ok": True, "slide_count": 1, "slides": [{}], "deviations": [],
                "inheritance_ok": True,
            }

            def fake_adapt(source, template_path, mapping, out, outline, report):
                template._write_json(report, adaptation)
                template._write_json(Path(out).parent / "template_map.json", {"inheritance_ok": True})
                return adaptation

            def verified(**kwargs):
                value = successful_verification(**kwargs)
                value.update({"render_ok": True, "matches_pptx": True})
                return value

            with mock.patch.object(template, "adapt_deck", side_effect=fake_adapt) as adapted, \
                    mock.patch.object(template, "verify_artifacts", side_effect=verified) as checked:
                result = template.execute_pipeline(
                    source=root / "source.pptx", template=root / "template.pptx",
                    mapping=root / "mapping.json", case=root / "case.json",
                    pdf=root / "deck.pdf", png_dir=root / "png", out=root / "deck.pptx",
                    report=root / "adaptation.json", draft=root / "draft.json",
                    verification=root / "verification.json", result=root / "result.json",
                )
            self.assertEqual(result["status"], "success", result.get("status_reason"))
            self.assertEqual(adapted.call_count, 1)
            self.assertEqual(checked.call_count, 2)
            self.assertEqual(checked.call_args.kwargs["source"], str(root / "source.pptx"))
            self.assertEqual(checked.call_args.kwargs["expectations"], str(root / "adaptation.json"))
            self.assertEqual(checked.call_args.kwargs["template"], str(root / "template.pptx"))
            self.assertEqual(checked.call_args.kwargs["expected_slides"], 1)
            self.assertFalse(checked.call_args.kwargs["_allow_implicit_expectations"])
            draft = json.loads((root / "draft.json").read_text(encoding="utf-8"))
            for key in ("source", "template", "mapping", "adaptation_report"):
                self.assertIn("path", draft[key])
            self.assertEqual(draft["adaptation_report"]["path"], str(root / "adaptation.json"))
            self.assertTrue(result["finalization"]["reread_verified"])
            self.assertEqual(json.loads((root / "result.json").read_text(encoding="utf-8")), result)

    def test_execute_adapt_failure_still_writes_partial_result(self):
        with tempfile.TemporaryDirectory() as root:
            root = self.make_inputs(root)
            (root / "deck.pptx").unlink()
            with mock.patch.object(template, "adapt_deck", side_effect=RuntimeError("adapt boom")):
                result = template.execute_pipeline(
                    source=root / "source.pptx", template=root / "template.pptx",
                    mapping=root / "mapping.json", case=root / "case.json",
                    pdf=root / "missing.pdf", png_dir=root / "missing-png",
                    out=root / "deck.pptx", report=root / "adaptation.json",
                    draft=root / "draft.json", verification=root / "verification.json",
                    result=root / "result.json",
                )
            self.assertEqual(result["status"], "partial")
            self.assertIn("adapt boom", result["status_reason"])
            self.assertTrue((root / "adaptation.json").is_file())
            self.assertTrue((root / "verification.json").is_file())
            self.assertTrue(result["finalization"]["reread_verified"])
            self.assertEqual(json.loads((root / "result.json").read_text(encoding="utf-8")), result)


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

    def test_pdf_fallback_ignores_page_marker_inside_stream(self):
        payload = b"""%PDF-1.4
1 0 obj << /Type /Page >> endobj
2 0 obj << /Length 24 >> stream
/Type /Page not a page
endstream endobj
%%EOF
"""
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "stream.pdf"
            path.write_bytes(payload)
            with mock.patch.dict(sys.modules, {"pypdf": None, "fitz": None}), \
                    mock.patch.object(template.shutil, "which", return_value=None):
                result = template._pdf_page_count(path)
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["page_count"], 1)

    def test_png_validation_checks_real_binary(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "page1.png"
            path.write_bytes(PNG_1X1)
            result = template._validate_png(path)
            self.assertTrue(result["ok"], result)
            self.assertEqual((result["width"], result["height"]), (1, 1))
            self.assertEqual(result["method"], "chunk-structure-and-crc")
            path.write_bytes(b"not a png")
            self.assertFalse(template._validate_png(path)["ok"])

    def test_png_validation_rejects_crc_corruption_and_truncation(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "page1.png"
            corrupted = bytearray(PNG_1X1)
            corrupted[45] ^= 1  # IDAT payload；旧实现只看 signature/IEND 会误收。
            path.write_bytes(corrupted)
            result = template._validate_png(path)
            self.assertFalse(result["ok"])
            self.assertIn("CRC", result["error"])
            path.write_bytes(PNG_1X1[:-3])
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

    def test_adapt_rebuilds_table_and_preserves_long_body_picture_notes(self):
        from pptx import Presentation
        from pptx.util import Cm
        from pptx.enum.text import MSO_AUTO_SIZE

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source_path, template_path = root / "source.pptx", root / "template.pptx"
            output_path = root / "deck.pptx"
            source = Presentation()
            slide = source.slides.add_slide(source.slide_layouts[1])
            slide.shapes.title.text = "表格与长正文"
            long_body = "第一行完整保留。\n" + ("长正文不截断；" * 80)
            slide.placeholders[1].text_frame.text = long_body
            source_table = slide.shapes.add_table(2, 2, Cm(1), Cm(8), Cm(8), Cm(4)).table
            cells = [["指标", "数值"], ["准确率", "98.6%"]]
            for row in range(2):
                for column in range(2):
                    source_table.cell(row, column).text = cells[row][column]
            image_path = root / "pixel.png"
            image_path.write_bytes(PNG_1X1)
            slide.shapes.add_picture(str(image_path), Cm(20), Cm(8), width=Cm(2), height=Cm(2))
            slide.notes_slide.notes_text_frame.text = "完整演讲备注"
            source.save(str(source_path))
            template_deck = Presentation()
            template_deck.save(str(template_path))
            mapping_path = root / "mapping.json"
            mapping_path.write_text(json.dumps({
                "layouts": {"content": "Title and Content", "default": "Title and Content"},
                "pages": [{"page": 1, "layout": "Title and Content", "role": "content"}],
            }), encoding="utf-8")

            report = template.adapt_deck(source_path, template_path, mapping_path, output_path)
            self.assertTrue(report["ok"], report.get("verification", {}).get("problems"))
            self.assertEqual(report["slides"][0]["expected_table_count"], 1)
            self.assertEqual(report["slides"][0]["tables"][0]["cells"], cells)
            self.assertEqual(
                report["slides"][0]["tables"][0]["expected_box"],
                report["slides"][0]["tables"][0]["actual_box"],
            )
            reopened = Presentation(str(output_path))
            actual_slide = reopened.slides[0]
            actual_tables = [shape.table for shape in actual_slide.shapes if shape.has_table]
            self.assertEqual(len(actual_tables), 1)
            self.assertEqual(
                [[actual_tables[0].cell(row, column).text for column in range(2)] for row in range(2)],
                cells,
            )
            actual_body = next(shape for shape in actual_slide.shapes if shape.has_text_frame and long_body in shape.text)
            self.assertTrue(actual_body.text_frame.word_wrap)
            self.assertEqual(actual_body.text_frame.auto_size, MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE)
            self.assertEqual(actual_slide.notes_slide.notes_text_frame.text, "完整演讲备注")
            self.assertEqual(report["verification"]["slides"][0]["picture_count"], 1)
            self.assertFalse(report["verification"]["slides"][0]["pictures"][0]["stretch_suspected"])

    def test_verify_rejects_slide_shape_out_of_bounds_not_master_decorations(self):
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / "bounds.pptx"
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            shape = slide.shapes.add_textbox(
                int(deck.slide_width) + 2 * template.SHAPE_BOUNDS_TOLERANCE_EMU,
                0, 100000, 100000,
            )
            shape.text = "越界"
            deck.save(str(path))
            result = template.verify_pptx(path)
            self.assertFalse(result["ok"])
            self.assertTrue(any("严重越界" in problem for problem in result["problems"]))
            self.assertEqual(len(result["shape_bounds"]["slides"][0]["shapes"]), 1)
            self.assertEqual(result["shape_bounds"]["tolerance_emu"], 12700)

    def test_picture_stretch_detected_and_fill_crop_distinguished(self):
        from pptx import Presentation
        from pptx.util import Cm

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            image_path = root / "pixel.png"
            image_path.write_bytes(PNG_1X1)
            stretched_path = root / "stretched.pptx"
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            picture = slide.shapes.add_picture(str(image_path), Cm(1), Cm(1), width=Cm(2), height=Cm(2))
            picture.width = Cm(4)
            deck.save(str(stretched_path))
            stretched = template.verify_pptx(stretched_path)
            self.assertFalse(stretched["ok"])
            self.assertTrue(stretched["slides"][0]["pictures"][0]["stretch_suspected"])

            cropped_path = root / "cropped.pptx"
            deck = Presentation()
            slide = deck.slides.add_slide(deck.slide_layouts[6])
            picture = slide.shapes.add_picture(str(image_path), Cm(1), Cm(1), width=Cm(4), height=Cm(2))
            picture.crop_top = picture.crop_bottom = 0.25
            deck.save(str(cropped_path))
            expected = [{
                "expected_text": [], "expected_image_count": 1, "expected_table_count": 0,
                "images": [{"fit": {"mode": "fill", "crop": {"left": 0, "right": 0, "top": 0.25, "bottom": 0.25}}}],
            }]
            cropped = template.verify_pptx(cropped_path, expected)
            self.assertTrue(cropped["ok"], cropped["problems"])
            self.assertTrue(cropped["slides"][0]["pictures"][0]["intentional_crop"])
            self.assertFalse(cropped["slides"][0]["pictures"][0]["stretch_suspected"])

    def test_finalize_really_reopens_pptx_and_rereads_result(self):
        from pptx import Presentation

        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            deck = Presentation()
            deck.slides.add_slide(deck.slide_layouts[6])
            deck.save(str(root / "deck.pptx"))
            case = {
                "case_id": "real-finalize",
                "output_contract": {
                    "required_files": ["deck.pptx"],
                    "required_fields": ["case_id", "status", "deck.path", "verification.ok"],
                },
            }
            draft = {"case_id": "real-finalize", "status": "success", "deck": {"path": "deck.pptx"}}
            (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
            (root / "draft.json").write_text(json.dumps(draft), encoding="utf-8")
            result = template.finalize_result(root / "case.json", root / "draft.json", root / "result.json")
            self.assertEqual(result["status"], "success", result.get("status_reason"))
            self.assertTrue(result["verification"]["pptx"]["reopened"])
            self.assertTrue(result["finalization"]["reread_verified"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
