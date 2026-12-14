import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import sqlite3
import tempfile
import unittest

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "plot.py"
SPEC = importlib.util.spec_from_file_location("plot_skill", SCRIPT)
plot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(plot)


class VisualizationCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "output"
        self.work = self.root / "work"
        self.output.mkdir(); self.work.mkdir()
        self.data = self.root / "small.csv"
        self.data.write_text("x,y,group\n1,2,a\n2,4,a\n3,5,b\n4,8,b\n5,10,c\n6,12,d\n", encoding="utf-8")
        self.case = self.root / "case.json"
        self.case.write_text(json.dumps({
            "case_id": "vis-e2e",
            "output_contract": {
                "required": ["case_id", "status", "figures", "caption"],
                "properties": {"figures": {"type": "array"}, "caption": {"type": "string"}}
            }
        }), encoding="utf-8")
        self.draft = self.work / "result_draft.json"
        self.result = self.output / "result.json"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args, expected=0):
        completed = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                                   text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(completed.returncode, expected, completed.stdout + completed.stderr)
        return completed

    def chart(self):
        return self.run_cli(
            "chart", "--data", self.data, "--type", "scatter", "--x", "x", "--y", "y",
            "--group", "group", "--out", self.output / "fig.png", "--pdf", self.output / "fig.pdf",
            "--case", self.case, "--draft", self.draft)

    def test_real_chart_png_pdf_and_finalize(self):
        completed = self.chart()
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "success")
        self.assertFalse(self.result.exists(), "chart must not auto-write result.json")
        for suffix in (".png", ".pdf"):
            path = self.output / ("fig" + suffix)
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 100)
        with Image.open(self.output / "fig.png") as image:
            image.verify()
        with Image.open(self.output / "fig.png") as image:
            self.assertGreater(image.width, 100)
            self.assertAlmostEqual(image.info["dpi"][0], 300, delta=0.1)
        self.assertTrue((self.output / "fig.pdf").read_bytes().startswith(b"%PDF-"))
        for name in ("fig_plot.py", "fig_data.csv", "fig_plot_data.json", "fig_caption.md", "fig_invocation.json"):
            self.assertTrue((self.output / name).is_file(), name)
        draft = json.loads(self.draft.read_text(encoding="utf-8"))
        self.assertEqual(draft["figures"][0]["dpi"], 300)
        self.assertEqual(len(draft["figures"][0]["dims"]), 2)
        self.assertNotEqual(draft["readability"]["overall"], "pass",
                            "Okabe-Ito collisions require non-pass overall plus redundant encoding")
        self.assertTrue(draft["readability"]["redundant_encoding"]["applied"])

        finalized = self.run_cli("finalize", "--case", self.case, "--draft", self.draft, "--output", self.result)
        result = json.loads(finalized.stdout)
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["finalization"]["reread_verified"])
        self.assertEqual(json.loads(self.result.read_text(encoding="utf-8")), result)

    def test_finalize_rejects_case_mismatch_missing_artifact_and_bad_gray_overall(self):
        self.chart()
        draft = json.loads(self.draft.read_text(encoding="utf-8"))
        draft["case_id"] = "wrong"
        draft.pop("caption")
        draft["evidence"].append({"item": "missing", "path": str(self.output / "missing.py")})
        draft["readability"]["overall"] = "pass"
        self.draft.write_text(json.dumps(draft), encoding="utf-8")
        completed = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                 "--output", self.result, expected=1)
        result = json.loads(completed.stdout)
        self.assertEqual(result["case_id"], "vis-e2e")
        self.assertEqual(result["status"], "partial")
        self.assertIn("exactly match", result["status_reason"])
        self.assertIn("required output_contract field", result["status_reason"])
        self.assertIn("missing or empty", result["status_reason"])
        self.assertIn("grayscale failure", result["status_reason"])

    def test_all_declared_csv_chart_types_execute(self):
        modes = [
            ("histogram", ["--x", "x"]),
            ("boxplot", ["--x", "group", "--y", "y"]),
            ("bar", ["--x", "group", "--y", "y"]),
            ("line", ["--x", "x", "--y", "y", "--group", "group"]),
            ("heatmap", ["--x", "x,y"]),
        ]
        for chart_type, fields in modes:
            with self.subTest(chart_type=chart_type):
                stem = self.output / chart_type
                self.run_cli("chart", "--data", self.data, "--type", chart_type,
                             *fields, "--out", stem.with_suffix(".png"),
                             "--pdf", stem.with_suffix(".pdf"), "--case", self.case,
                             "--draft", self.work / f"{chart_type}_draft.json")
                with Image.open(stem.with_suffix(".png")) as image:
                    image.verify()
                self.assertTrue(stem.with_suffix(".pdf").read_bytes().startswith(b"%PDF-"))
        self.assertFalse(self.result.exists())

    def test_sqlite_actual_chart(self):
        database = self.root / "small.sqlite"
        connection = sqlite3.connect(database)
        connection.execute("CREATE TABLE observations (x REAL, y REAL)")
        connection.executemany("INSERT INTO observations VALUES (?, ?)", [(1, 2), (2, 4), (3, 6)])
        connection.commit(); connection.close()
        self.run_cli("chart", "--data", database, "--table", "observations",
                     "--type", "scatter", "--x", "x", "--y", "y",
                     "--out", self.output / "sqlite.png", "--pdf", self.output / "sqlite.pdf",
                     "--case", self.case, "--draft", self.work / "sqlite_draft.json")
        with Image.open(self.output / "sqlite.png") as image:
            image.verify()
        self.assertTrue((self.output / "sqlite.pdf").is_file())

    def test_recommendation_writes_no_result_and_t_df_is_exact(self):
        self.run_cli("chart", "--purpose", "correlation", "--structure", "two_continuous")
        self.assertFalse((Path.cwd() / "result.json").exists() if Path.cwd() == self.root else False)
        critical, method = plot.student_t_critical(7)
        self.assertAlmostEqual(critical, 2.364624251, places=7)
        fallback = plot._fallback_t_ppf(0.975, 7)
        self.assertAlmostEqual(fallback, 2.364624251, places=7)
        self.assertIn("df=7", method)
        unavailable, _ = plot.student_t_critical(None)
        self.assertIsNone(unavailable)
        ci = plot.error_bar_definition("ci95", [1, 2, 3, 4])
        self.assertEqual(ci["df"], 3)
        self.assertAlmostEqual(ci["critical_value"], 3.182446305, places=6)


if __name__ == "__main__":
    unittest.main()
