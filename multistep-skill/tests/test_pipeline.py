import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pipeline.py"


class PipelineCliTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "output"; self.work = self.root / "work"
        self.output.mkdir(); self.work.mkdir()
        self.data = self.root / "small.csv"
        self.data.write_text("x,y,group\n1,2,a\n2,4,a\n3,,b\n4,8,b\n5,10,b\n", encoding="utf-8")
        self.case = self.root / "case.json"
        self.case.write_text(json.dumps({
            "case_id": "multi-e2e",
            "output_contract": {"required": ["case_id", "status", "pipeline", "figures", "report"]}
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

    def run_pipeline(self):
        return self.run_cli("run", "--case", self.case, "--data", self.data,
                            "--work", self.work, "--output", self.output)

    def test_five_stage_run_resume_and_finalize(self):
        self.run_pipeline()
        self.assertFalse(self.result.exists(), "run must not auto-write result.json")
        for name in ("import", "clean", "stats", "visualize", "report"):
            checkpoint = json.loads((self.work / "checkpoints" / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(checkpoint["status"], "complete")
            self.assertTrue(checkpoint["inputs"])
            self.assertTrue(checkpoint["outputs"])
            self.assertIsInstance(checkpoint["n_rows"], int)
            self.assertIsInstance(checkpoint["rows_before"], int)
            self.assertIsInstance(checkpoint["rows_after"], int)
            for artifact in checkpoint["outputs"]:
                self.assertEqual(len(artifact["sha256"]), 64)
        stats = json.loads((self.work / "stats.json").read_text(encoding="utf-8"))
        self.assertEqual(stats["inferential_tests"], [])
        correlation = next(item for item in stats["correlations"] if item["x"] == "x" and item["y"] == "y")
        self.assertEqual(correlation["complete_case_n"], 4)
        self.assertIsNone(correlation["p_value"])
        self.assertIn("pairwise complete", stats["correlation_policy"])
        with Image.open(self.output / "analysis_figure.png") as image:
            image.verify()
        with Image.open(self.output / "analysis_figure.png") as image:
            self.assertAlmostEqual(image.info["dpi"][0], 300, delta=0.1)
        self.assertTrue((self.output / "analysis_figure.pdf").read_bytes().startswith(b"%PDF-"))
        self.assertTrue((self.output / "analysis_figure.py").is_file())
        self.assertIn("No automatic hypothesis test", (self.output / "report.md").read_text(encoding="utf-8"))

        resumed = self.run_cli("resume", "--case", self.case, "--data", self.data,
                               "--work", self.work, "--output", self.output)
        self.assertEqual(resumed.stdout.count("resume: skip"), 5, resumed.stdout)
        stats_path = self.work / "stats.json"
        stats_path.write_text(stats_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        resumed = self.run_cli("resume", "--case", self.case, "--data", self.data,
                               "--work", self.work, "--output", self.output)
        self.assertIn("resume: rerun stats", resumed.stdout)

        finalized = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                 "--output", self.result)
        result = json.loads(finalized.stdout)
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["finalization"]["reread_verified"])

    def test_json_runner_path(self):
        json_data = self.root / "small.json"
        json_data.write_text(json.dumps({"records": [{"x": 1, "y": 2}, {"x": 2, "y": 4}, {"x": 3, "y": None}]}), encoding="utf-8")
        work = self.root / "json_work"; output = self.root / "json_output"
        self.run_cli("run", "--case", self.case, "--data", json_data,
                     "--work", work, "--output", output)
        stats = json.loads((work / "stats.json").read_text(encoding="utf-8"))
        self.assertEqual(stats["correlations"][0]["complete_case_n"], 2)
        self.assertTrue((output / "analysis_figure.png").is_file())
        self.assertFalse((output / "result.json").exists())

    def test_unresolved_and_ambiguous_report_placeholders_are_partial(self):
        template = self.root / "template.md"
        data = self.root / "values.json"
        report = self.output / "backfilled.md"
        template.write_text("known={{known}} missing={{unknown}}\n", encoding="utf-8")
        data.write_text(json.dumps({"known": 3}), encoding="utf-8")
        completed = self.run_cli("report", "--template", template, "--data", data,
                                 "--out", report, expected=1)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["filled"])
        self.assertEqual(payload["status"], "partial")
        self.assertIn("{{unknown}}", report.read_text(encoding="utf-8"))
        self.assertIn("residual", payload["status_reason"])
        self.assertFalse(self.result.exists())

        template.write_text("ambiguous={{value}}\n", encoding="utf-8")
        data.write_text(json.dumps({"a": {"value": 1}, "b": {"value": 2}}), encoding="utf-8")
        completed = self.run_cli("report", "--template", template, "--data", data,
                                 "--out", report, expected=1)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["filled"])
        self.assertIn("ambiguous", payload["status_reason"])

    def test_finalize_rejects_residual_report_and_incomplete_stages(self):
        self.run_pipeline()
        report = self.output / "report.md"
        report.write_text(report.read_text(encoding="utf-8") + "\n{{unresolved}}\n", encoding="utf-8")
        completed = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                 "--output", self.result, expected=1)
        result = json.loads(completed.stdout)
        self.assertEqual(result["status"], "partial")
        self.assertIn("residual", result["status_reason"])


if __name__ == "__main__":
    unittest.main()
