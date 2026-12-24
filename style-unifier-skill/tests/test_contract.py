# -*- coding: utf-8 -*-
"""No-install tests: textual SVG fixtures and real binary PNGs made in temp dirs."""
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from contract import audit_delivery, execute, parse_png, parse_svg  # noqa: E402
from style import check_consistency, init_style  # noqa: E402


def png_chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)


def real_png(path, width=2, height=2):
    """Create a genuine non-interlaced RGB PNG; no placeholder or external package."""
    rows = []
    for y in range(height):
        rows.append(b"\x00" + bytes([(40 + y * 20) % 255, 90, 160, 200, 120, 60])[:width * 3])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    data = b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr)
    data += png_chunk(b"IDAT", zlib.compress(b"".join(rows))) + png_chunk(b"IEND", b"")
    Path(path).write_bytes(data)


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "output"
        self.work = self.root / "work"
        self.input = self.root / "input"
        for directory in (self.output, self.work, self.input, self.output / "assets"):
            directory.mkdir(parents=True, exist_ok=True)
        self.case = {
            "case_id": "case-test",
            "figures": [{"id": "fig1", "node_count": 2, "orientation": "horizontal",
                         "object_counts": {"objectA": 2}}],
            "output_contract": {
                "required": ["case_id", "status", "style_config", "asset_map", "figures", "evidence", "uncertainty"],
                "required_artifacts": ["fig1.svg", "fig1.png", "style.json", "asset_map.json"],
            },
        }
        self.case_path = self.input / "case.json"
        self.case_path.write_text(json.dumps(self.case), encoding="utf-8")
        self.style = {
            "style_id": "test-style", "source": "self-contained test case",
            "palette": {"background": "#FFFFFF", "text": "#000000", "series": ["#0072B2"]},
            "font": {"family": "Arial", "title_pt": 12, "label_pt": 10, "tick_pt": 8},
            "stroke": {"width": 1.5, "corner": "round", "dash": []},
            "asset_map": {"objectA": "assets/asset.svg#icon"},
            "rules": ["keep scientific content, node count and orientation"],
        }
        (self.output / "style.json").write_text(json.dumps(self.style), encoding="utf-8")
        mapping = {"style_config": "style.json", "mapping": [
            {"object": "objectA", "asset": "assets/asset.svg#icon", "stages": {"fig1": 2}}
        ]}
        (self.output / "asset_map.json").write_text(json.dumps(mapping), encoding="utf-8")
        shutil.copyfile(ROOT / "tests" / "fixtures" / "figure.svg", self.output / "fig1.svg")
        shutil.copyfile(ROOT / "tests" / "fixtures" / "asset.svg", self.output / "assets" / "asset.svg")
        real_png(self.output / "fig1.png")
        review = {key: True for key in ("reviewed", "scientific_content_preserved", "layout_preserved",
                                        "node_count_preserved", "specified_objects_and_asset_counts_match")}
        review["notes"] = "fixture labels A/B and connecting path visually retained"
        self.manifest = {
            "case_id": "case-test", "style_config": {"path": "style.json", "style_id": "test-style"},
            "asset_map": "asset_map.json",
            "figures": [{"id": "fig1", "svg": "fig1.svg", "png": "fig1.png",
                         "baseline": {"case_pointer": "/figures/0"}, "visual_review": review}],
            "evidence": [{"claim": "two marked nodes", "source": "fig1.svg"}], "uncertainty": [],
        }
        self.manifest_path = self.work / "delivery.json"
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def codes(self, report):
        return {item["code"] for item in report["errors"]}

    def make_series(self, roles=True):
        """Add a legitimately different second stage without changing either baseline."""
        self.case["figures"].append({"id": "fig2", "node_count": 1, "orientation": "vertical",
                                     "object_counts": {"objectA": 1}})
        self.case["output_contract"]["required_artifacts"].extend(["fig2.svg", "fig2.png"])
        review = dict(self.manifest["figures"][0]["visual_review"])
        self.manifest["figures"].append({"id": "fig2", "svg": "fig2.svg", "png": "fig2.png",
                                         "baseline": {"case_pointer": "/figures/1"}, "visual_review": review})
        role_attributes = ""
        if roles:
            self.style["palette"]["roles"] = {"primary": "#0072B2", "secondary": "#E69F00"}
            self.style["font"]["roles"] = {"label": {"family": "Arial", "size_pt": 10}}
            self.style["asset_map"]["objectA"] = {"asset": "assets/asset.svg#icon",
                                                   "roles": {"palette": "primary", "font": "label"}}
            role_attributes = (' data-palette-role="primary" data-font-role="label" fill="#0072B2"'
                               ' font-family="Arial" font-size="10pt"')
            figure1 = (self.output / "fig1.svg").read_text(encoding="utf-8")
            figure1 = figure1.replace('data-asset="assets/asset.svg#icon"',
                                      'data-asset="assets/asset.svg#icon"' + role_attributes)
            (self.output / "fig1.svg").write_text(figure1, encoding="utf-8")
        figure2 = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 200"
     data-figure-id="fig2" data-style-id="test-style" data-orientation="vertical" font-family="Arial">
  <rect x="0" y="0" width="100" height="200" fill="#FFFFFF"/>
  <g data-node-id="n1" data-object="objectA" data-asset="assets/asset.svg#icon"{role_attributes}>
    <use href="assets/asset.svg#icon" x="35" y="30" width="24" height="24"/>
    <text x="47" y="70" font-size="10">A</text>
  </g>
</svg>
'''
        (self.output / "fig2.svg").write_text(figure2, encoding="utf-8")
        real_png(self.output / "fig2.png")
        mapping = json.loads((self.output / "asset_map.json").read_text(encoding="utf-8"))
        mapping["mapping"][0]["stages"]["fig2"] = 1
        if roles:
            mapping["mapping"][0]["roles"] = {"palette": "primary", "font": "label"}
        self.save_configs(mapping)

    def save_configs(self, mapping=None):
        (self.output / "style.json").write_text(json.dumps(self.style), encoding="utf-8")
        if mapping is not None:
            (self.output / "asset_map.json").write_text(json.dumps(mapping), encoding="utf-8")
        self.case_path.write_text(json.dumps(self.case), encoding="utf-8")
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")

    def execute_series(self):
        return execute(str(self.case_path), str(self.manifest_path), str(self.output))

    def test_execute_cli_finalizes_valid_real_files(self):
        command = [sys.executable, str(SCRIPTS / "style.py"), "execute", "--case", str(self.case_path),
                   "--manifest", str(self.manifest_path), "--output-dir", str(self.output)]
        completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        result = json.loads((self.output / "result.json").read_text(encoding="utf-8"))
        report = json.loads((self.output / "contract_audit.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["figures"][0]["nodes"], 2)
        self.assertEqual(result["figures"][0]["baseline_nodes"], 2)
        self.assertEqual(result["figures"][0]["orientation"], "horizontal")
        self.assertTrue(report["ok"])
        self.assertEqual(report["output_contract"]["missing"], [])
        self.assertEqual(parse_png(self.output / "fig1.png")["width"], 2)
        self.assertEqual(parse_svg(self.output / "fig1.svg")["node_count"], 2)

    def test_missing_png_case_id_and_contract_field_fail_closed(self):
        (self.output / "fig1.png").unlink()
        self.manifest["case_id"] = "wrong-case"
        del self.manifest["evidence"]
        report = audit_delivery(self.case, dict(self.manifest, status="success"), str(self.output))
        self.assertFalse(report["ok"])
        self.assertTrue({"png_missing", "case_id_mismatch", "required_field_missing",
                         "required_artifact_missing"}.issubset(self.codes(report)))

    def test_bad_svg_counts_orientation_and_asset_are_rejected(self):
        bad = (ROOT / "tests" / "fixtures" / "figure.svg").read_text(encoding="utf-8")
        bad = bad.replace('data-orientation="horizontal"', 'data-orientation="vertical"')
        start = bad.index('  <g data-node-id="n2"')
        end = bad.index("  </g>", start) + len("  </g>\n")
        bad = bad[:start] + bad[end:]
        (self.output / "fig1.svg").write_text(bad, encoding="utf-8")
        (self.output / "assets" / "asset.svg").unlink()
        report = audit_delivery(self.case, dict(self.manifest, status="success"), str(self.output))
        self.assertFalse(report["ok"])
        expected = {"node_count_mismatch", "orientation_mismatch", "case_object_count",
                    "asset_reference", "asset_count_mismatch"}
        self.assertTrue(expected.issubset(self.codes(report)), report["errors"])

    def test_png_crc_and_raster_only_svg_are_rejected(self):
        data = bytearray((self.output / "fig1.png").read_bytes())
        data[29] ^= 1  # IHDR payload, leaving its old CRC invalid
        (self.output / "fig1.png").write_bytes(data)
        with self.assertRaisesRegex(ValueError, "CRC"):
            parse_png(self.output / "fig1.png")
        raster = '<svg xmlns="http://www.w3.org/2000/svg"><image href="data:image/png;base64,AA=="/></svg>'
        (self.output / "raster.svg").write_text(raster, encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "可编辑"):
            parse_svg(self.output / "raster.svg")

    def test_execute_still_finalizes_malformed_manifest(self):
        self.manifest_path.write_text("{not-json", encoding="utf-8")
        report = execute(str(self.case_path), str(self.manifest_path), str(self.output))
        self.assertFalse(report["ok"])
        result = json.loads((self.output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["case_id"], "case-test")
        self.assertEqual(result["status"], "partial")
        self.assertIn("manifest", result["status_reason"])
        self.assertTrue((self.output / "contract_audit.json").is_file())

    def test_two_figures_reuse_asset_and_semantic_roles_successfully(self):
        self.make_series(roles=True)
        report = self.execute_series()
        self.assertTrue(report["ok"], report["errors"])
        result = json.loads((self.output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")
        self.assertEqual([(f["nodes"], f["orientation"]) for f in result["figures"]],
                         [(2, "horizontal"), (1, "vertical")])

    def test_same_object_and_stage_with_conflicting_asset_and_roles_is_partial(self):
        self.make_series(roles=True)
        alternate = (ROOT / "tests" / "fixtures" / "asset.svg").read_text(encoding="utf-8").replace(
            'id="icon"', 'id="alternate"')
        (self.output / "assets" / "alternate.svg").write_text(alternate, encoding="utf-8")
        path = self.output / "fig1.svg"
        svg = path.read_text(encoding="utf-8")
        old = ('<g data-node-id="n2" data-object="objectA" data-asset="assets/asset.svg#icon" '
               'data-palette-role="primary" data-font-role="label" fill="#0072B2" '
               'font-family="Arial" font-size="10pt">')
        new = old.replace('data-palette-role="primary"', 'data-palette-role="secondary"').replace(
            'data-asset="assets/asset.svg#icon"', 'data-asset="assets/alternate.svg#alternate"').replace(
            'fill="#0072B2"', 'fill="#E69F00"')
        self.assertIn(old, svg)
        path.write_text(svg.replace(old, new), encoding="utf-8")
        report = self.execute_series()
        self.assertFalse(report["ok"])
        self.assertTrue({"asset_stage_conflict", "semantic_role_stage_conflict", "semantic_role_mismatch"}.issubset(
            self.codes(report)), report["errors"])
        result = json.loads((self.output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "partial")
        self.assertIn("fig1/objectA", result["status_reason"])

    def test_explicit_stage_exception_allows_asset_and_role_change(self):
        self.make_series(roles=True)
        alternate = (ROOT / "tests" / "fixtures" / "asset.svg").read_text(encoding="utf-8").replace(
            'id="icon"', 'id="alternate"')
        (self.output / "assets" / "alternate.svg").write_text(alternate, encoding="utf-8")
        path = self.output / "fig2.svg"
        svg = path.read_text(encoding="utf-8").replace("assets/asset.svg#icon", "assets/alternate.svg#alternate")
        svg = svg.replace('data-palette-role="primary"', 'data-palette-role="secondary"').replace(
            'fill="#0072B2"', 'fill="#E69F00"')
        path.write_text(svg, encoding="utf-8")
        mapping = json.loads((self.output / "asset_map.json").read_text(encoding="utf-8"))
        mapping["mapping"][0]["exceptions"] = [{
            "stage": "fig2", "asset": "assets/alternate.svg#alternate",
            "roles": {"palette": "secondary"}, "reason": "case declares a stage-specific alternate icon"
        }]
        self.save_configs(mapping)
        report = self.execute_series()
        self.assertTrue(report["ok"], report["errors"])
        result = json.loads((self.output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")
        self.assertEqual([(f["nodes"], f["orientation"]) for f in result["figures"]],
                         [(2, "horizontal"), (1, "vertical")])

    def test_optional_roles_and_exceptions_absent_do_not_trigger(self):
        self.make_series(roles=False)
        report = self.execute_series()
        self.assertTrue(report["ok"], report["errors"])
        self.assertFalse(any(code.startswith("semantic_role") for code in self.codes(report)))

    def test_cross_figure_role_drift_without_default_binding_is_rejected(self):
        self.make_series(roles=True)
        self.style["asset_map"]["objectA"] = "assets/asset.svg#icon"
        mapping = json.loads((self.output / "asset_map.json").read_text(encoding="utf-8"))
        mapping["mapping"][0].pop("roles")
        self.save_configs(mapping)
        path = self.output / "fig2.svg"
        svg = path.read_text(encoding="utf-8").replace('data-palette-role="primary"',
                                                       'data-palette-role="secondary"').replace(
            'fill="#0072B2"', 'fill="#E69F00"')
        path.write_text(svg, encoding="utf-8")
        report = self.execute_series()
        self.assertFalse(report["ok"])
        self.assertIn("cross_figure_role_conflict", self.codes(report))
        conflict = next(item for item in report["errors"] if item["code"] == "cross_figure_role_conflict")
        self.assertIn("fig1/objectA[0]", conflict["message"])
        self.assertIn("fig2/objectA[0]", conflict["message"])

    def test_unknown_role_and_concrete_font_palette_mismatches_are_located(self):
        self.make_series(roles=True)
        mapping = json.loads((self.output / "asset_map.json").read_text(encoding="utf-8"))
        mapping["mapping"][0]["roles"]["palette"] = "missing-role"
        self.save_configs(mapping)
        path = self.output / "fig1.svg"
        svg = path.read_text(encoding="utf-8").replace('fill="#0072B2"', 'fill="#E69F00"').replace(
            'font-size="10pt"', 'font-size="11pt"')
        path.write_text(svg, encoding="utf-8")
        report = audit_delivery(self.case, dict(self.manifest, status="success"), str(self.output))
        self.assertFalse(report["ok"])
        self.assertTrue({"semantic_role_unknown", "style_role_conflict", "palette_role_value_mismatch",
                         "font_role_value_mismatch"}.issubset(self.codes(report)), report["errors"])
        self.assertTrue(any("fig1/objectA[0]" in item["message"] for item in report["errors"]
                            if item["code"] == "font_role_value_mismatch"))

    def test_legacy_check_catches_nonhex_and_baseline_mismatch(self):
        style = init_style("legacy")
        figures = {"figures": [{"id": "f", "colors": ["red"], "fonts": ["Arial"], "objects": [],
                                "nodes": 3, "source_nodes": 2,
                                "orientation": "vertical", "source_orientation": "horizontal"}]}
        report = check_consistency(style, figures)
        self.assertFalse(report["consistent"])
        checks = report["figures"][0]["checks"]
        self.assertFalse(checks["palette_match"])
        self.assertFalse(checks["node_count_match"])
        self.assertFalse(checks["orientation_match"])


if __name__ == "__main__":
    unittest.main()
