#!/usr/bin/env python3
"""Real CLI tests; no third-party test runner and no checked-in binary artifacts."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PACKAGE = Path(__file__).resolve().parents[1]
ROOT_ENTRY = PACKAGE / "export_artwork.py"
FIGURE = r'''
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

def make_figure():
    fig, ax = plt.subplots(figsize=(4.0, 3.0))
    x = np.linspace(0, 2 * np.pi, 80)
    ax.plot(x, np.sin(x), linewidth=0.2, alpha=0.55, label="signal")
    ax.fill_between(x, -0.2, 0.2, alpha=0.3)
    ax.grid(True, linewidth=0.15, alpha=0.4)
    ax.set_title("Export test")
    ax.set_xlabel("Time (s)")
    ax.set_ylabel("Amplitude")
    ax.legend()
    return fig
'''
BASE = {
    "journal": "Example Energy Letters",
    "file_name": "figure.tiff",
    "format": "TIFF",
    "width_mm": 89,
    "max_height_mm": 120,
    "dpi": 300,
    "color_mode": "RGB",
    "compression": "LZW",
    "transparency_allowed": False,
    "fonts": None,
    "min_line_width_pt": None,
    "max_file_size_mb": 5,
}
COMMON = {"format", "width_mm", "height_mm", "file_size_mb", "transparency"}


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="export-skill-test-")
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        # Deliberately copy only the root entry: it must not need scripts/ or cwd.
        self.isolated = self.work / "isolated"
        self.isolated.mkdir()
        self.entry = self.isolated / ROOT_ENTRY.name
        shutil.copyfile(ROOT_ENTRY, self.entry)
        self.unrelated_cwd = self.work / "unrelated-cwd"
        self.unrelated_cwd.mkdir()
        self.figure = self.work / "make_figure.py"
        self.figure.write_text(FIGURE, encoding="utf-8")

    def requirements(self, fmt, font_mode="embed"):
        req = dict(BASE)
        req["format"] = fmt
        req["file_name"] = {"TIFF": "figure.tiff", "PDF": "figure.pdf", "EPS": "figure.eps"}[fmt]
        if fmt != "TIFF":
            req.update(color_mode=None, compression=None, fonts=font_mode, min_line_width_pt=0.5)
        return req

    def run_cli(self, req, entry=None, figure=None):
        case = self.work / ("case-" + req["format"] + "-" + str(req.get("fonts")) + "-" + str(req.get("color_mode")))
        case.mkdir(exist_ok=True)
        request = case / "requirements.json"
        request.write_text(json.dumps(req), encoding="utf-8")
        output = case / "output"
        command = [sys.executable, "-X", "utf8", str(entry or self.entry),
                   str(request), str(figure or self.figure), str(output)]
        completed = subprocess.run(command, cwd=self.unrelated_cwd, text=True,
                                   encoding="utf-8", capture_output=True, timeout=110)
        self.addCleanup(lambda: None if completed.returncode == 0 else print(completed.stdout, completed.stderr))
        return completed, output

    def assert_schema(self, report, fmt):
        self.assertIn("file", report)
        self.assertIsInstance(report["all_pass"], bool)
        expected = set(COMMON)
        if fmt == "TIFF":
            expected |= {"dpi", "color_mode"}
            if "compression" in report["checks"]:
                expected.add("compression")  # Required only for requested LZW.
        else:
            expected |= {"fonts", "min_line_width_pt"}
        if fmt == "PDF" and "dpi" in report["checks"]:
            expected.add("dpi")  # Required exactly when the PDF contains a bitmap.
        self.assertEqual(set(report["checks"]), expected)
        for check in report["checks"].values():
            self.assertEqual(set(check), {"required", "measured", "pass"})
            self.assertIsInstance(check["pass"], bool)
        self.assertEqual(report["all_pass"], all(c["pass"] for c in report["checks"].values()))

    def check_success(self, fmt, font_mode="embed"):
        completed, output = self.run_cli(self.requirements(fmt, font_mode))
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        report = json.loads((output / "preflight.json").read_text(encoding="utf-8"))
        self.assert_schema(report, fmt)
        self.assertTrue(report["all_pass"], json.dumps(report, ensure_ascii=False, indent=2))
        result = json.loads((output / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")
        self.assertTrue((output / BASE["file_name"].replace("tiff", fmt.lower())).exists() if fmt != "TIFF" else (output / "figure.tiff").exists())
        return report

    def test_01_tiff_real_root_cli(self):
        report = self.check_success("TIFF")
        self.assertEqual(report["checks"]["dpi"]["measured"], 300)
        self.assertEqual(report["checks"]["color_mode"]["measured"], "RGB")
        self.assertEqual(report["checks"]["compression"]["measured"], "LZW")
        self.assertAlmostEqual(report["checks"]["width_mm"]["measured"], 89, delta=0.5)

    def test_02_pdf_embed_real_root_cli(self):
        report = self.check_success("PDF")
        self.assertIn("TrueType", report["checks"]["fonts"]["measured"])
        self.assertGreaterEqual(report["checks"]["min_line_width_pt"]["measured"], 0.5)

    def test_03_eps_embed_real_root_cli(self):
        report = self.check_success("EPS")
        self.assertIn("TrueType", report["checks"]["fonts"]["measured"])
        self.assertGreaterEqual(report["checks"]["min_line_width_pt"]["measured"], 0.5)

    def test_04_pdf_outline_real_root_cli(self):
        report = self.check_success("PDF", "outline")
        self.assertEqual(report["checks"]["fonts"]["measured"], "none")

    def test_05_eps_outline_real_root_cli(self):
        report = self.check_success("EPS", "outline")
        self.assertEqual(report["checks"]["fonts"]["measured"], "none")

    def test_06_legacy_scripts_entry(self):
        completed, output = self.run_cli(self.requirements("TIFF"), PACKAGE / "scripts" / "export_artwork.py")
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        self.assertTrue(json.loads((output / "preflight.json").read_text(encoding="utf-8"))["all_pass"])

    def test_07_missing_make_figure_failure_is_reported(self):
        bad = self.work / "bad_figure.py"
        bad.write_text("value = 1\n", encoding="utf-8")
        completed, output = self.run_cli(self.requirements("PDF"), figure=bad)
        self.assertEqual(completed.returncode, 1)
        report = json.loads((output / "preflight.json").read_text(encoding="utf-8"))
        self.assert_schema(report, "PDF")
        self.assertFalse(report["all_pass"])
        self.assertIn("make_figure", report["unreported"][-1])
        self.assertEqual(json.loads((output / "result.json").read_text(encoding="utf-8"))["status"], "partial")

    def test_08_missing_matplotlib_failure_is_reported(self):
        case = self.work / "missing-mpl"
        case.mkdir()
        request = case / "requirements.json"
        request.write_text(json.dumps(self.requirements("PDF")), encoding="utf-8")
        output = case / "output"
        driver = r'''
import builtins, runpy, sys
original = builtins.__import__
def blocked(name, *args, **kwargs):
    if name == "matplotlib" or name.startswith("matplotlib."):
        raise ModuleNotFoundError("simulated missing matplotlib")
    return original(name, *args, **kwargs)
builtins.__import__ = blocked
sys.argv = [sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]]
runpy.run_path(sys.argv[0], run_name="__main__")
'''
        driver_path = case / "driver.py"
        driver_path.write_text(driver, encoding="utf-8")
        completed = subprocess.run([sys.executable, "-X", "utf8", str(driver_path), str(self.entry),
                                    str(request), str(self.figure), str(output)], cwd=self.unrelated_cwd,
                                   text=True, encoding="utf-8", capture_output=True, timeout=110)
        self.assertEqual(completed.returncode, 1, completed.stdout + completed.stderr)
        self.assertTrue((output / "preflight.json").exists(), completed.stdout + completed.stderr)
        report = json.loads((output / "preflight.json").read_text(encoding="utf-8"))
        self.assert_schema(report, "PDF")
        self.assertFalse(report["all_pass"])
        self.assertIn("matplotlib", report["unreported"][-1])

    def test_09_pdf_embedded_bitmap_effective_dpi(self):
        figure = self.work / "bitmap_figure.py"
        figure.write_text('''\nimport matplotlib\nmatplotlib.use("Agg")\nimport matplotlib.pyplot as plt\nimport numpy as np\ndef make_figure():\n    fig, ax = plt.subplots(figsize=(4, 3))\n    ax.imshow(np.arange(100).reshape(10, 10), interpolation="none")\n    ax.set_title("Bitmap")\n    return fig\n''', encoding="utf-8")
        completed, output = self.run_cli(self.requirements("PDF"), figure=figure)
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
        report = json.loads((output / "preflight.json").read_text(encoding="utf-8"))
        self.assert_schema(report, "PDF")
        self.assertIn("dpi", report["checks"])
        self.assertGreaterEqual(report["checks"]["dpi"]["measured"], 300)
        self.assertTrue(report["all_pass"], json.dumps(report, ensure_ascii=False, indent=2))

    def test_10_tiff_cmyk_and_grayscale(self):
        for mode, compression in (("CMYK", "LZW"), ("Grayscale", None)):
            with self.subTest(mode=mode):
                req = self.requirements("TIFF")
                req.update(color_mode=mode, compression=compression)
                completed, output = self.run_cli(req)
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                report = json.loads((output / "preflight.json").read_text(encoding="utf-8"))
                self.assert_schema(report, "TIFF")
                self.assertEqual(report["checks"]["color_mode"]["measured"], mode)
                self.assertTrue(report["all_pass"], json.dumps(report, ensure_ascii=False, indent=2))

    @unittest.skipIf(importlib.util.find_spec("fitz") is None, "pymupdf 本机不可用：跳过独立 PDF 渲染复核")
    def test_11_pymupdf_independent_pdf_render(self):
        import fitz
        _, output = self.run_cli(self.requirements("PDF"))
        with fitz.open(output / "figure.pdf") as document:
            self.assertEqual(document.page_count, 1)
            self.assertTrue(document[0].get_text().strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
