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
