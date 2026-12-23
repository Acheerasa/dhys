import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from matplotlib.axes import Axes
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
        self.output.mkdir()
        self.work.mkdir()
        self.rows = [
            {"x": 1, "y": 2, "group": "a"},
            {"x": 2, "y": 4, "group": "a"},
            {"x": 3, "y": 5, "group": "b"},
            {"x": 4, "y": 8, "group": "b"},
            {"x": 5, "y": 10, "group": "c"},
            {"x": 6, "y": 12, "group": "d"},
        ]
        self.data = self.root / "small.csv"
        self.data.write_text(
            "x,y,group\n1,2,a\n2,4,a\n3,5,b\n4,8,b\n5,10,c\n6,12,d\n",
            encoding="utf-8",
        )
        self.case = self.root / "case.json"
        self.case.write_text(json.dumps({
            "case_id": "vis-e2e",
            "output_contract": {
                "required": ["case_id", "status", "figures", "caption"],
                "properties": {
                    "figures": {"type": "array"},
                    "caption": {"type": "string"},
                },
            },
        }), encoding="utf-8")
        self.draft = self.work / "result_draft.json"
        self.result = self.output / "result.json"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args, expected=0):
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), *map(str, args)],
            text=True,
            encoding="utf-8",
            capture_output=True,
        )
        self.assertEqual(completed.returncode, expected, completed.stdout + completed.stderr)
        return completed

    def chart(self):
        return self.run_cli(
            "chart", "--data", self.data, "--type", "scatter", "--x", "x", "--y", "y",
            "--group", "group", "--out", self.output / "fig.png", "--pdf", self.output / "fig.pdf",
            "--case", self.case, "--draft", self.draft,
        )

    def assert_real_artifacts(self, stem, draft_path, source):
        draft = json.loads(draft_path.read_text(encoding="utf-8"))
        self.assertEqual(draft["case_id"], "vis-e2e")
        self.assertEqual(draft["status"], "success")
        self.assertEqual(draft["data_summary"]["n_rows"], 6)
        self.assertEqual(draft["data_summary"]["n_plotted"], 6)
        self.assertEqual(len(draft["figures"]), 2)

        png = self.output / f"{stem}.png"
        pdf = self.output / f"{stem}.pdf"
        with Image.open(png) as image:
            image.verify()
        with Image.open(png) as image:
            self.assertEqual([image.width, image.height], draft["figures"][0]["dims"])
            self.assertAlmostEqual(image.info["dpi"][0], 300, delta=0.1)
        self.assertTrue(pdf.read_bytes().startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", pdf.read_bytes()[-2048:])
        for figure in draft["figures"]:
            path = Path(figure["path"])
            self.assertEqual(figure["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(figure["bytes"], path.stat().st_size)

        suffix = source.suffix.lower()
        snapshot = self.output / f"{stem}_data{suffix}"
        self.assertEqual(snapshot.read_bytes(), source.read_bytes())
        caption_path = Path(draft["annotation"]["caption_path"])
        self.assertEqual(caption_path, self.output / f"{stem}_caption.md")
        self.assertEqual(caption_path.read_text(encoding="utf-8").strip(), draft["caption"])
        self.assertIn("source rows=6, plotted rows=6", draft["caption"])

        plot_data = json.loads((self.output / f"{stem}_plot_data.json").read_text(encoding="utf-8"))
        self.assertEqual(plot_data["n_rows"], 6)
        self.assertEqual(len(plot_data["rows"]), 6)
        evidence_items = {entry["item"] for entry in draft["evidence"]}
        self.assertEqual(evidence_items, {
            "executed plotting source",
            "raw input snapshot",
            "actual plotted complete-case data",
            "actual invocation",
        })
        for entry in draft["evidence"]:
            path = Path(entry["path"])
            self.assertTrue(path.is_file(), path)
            self.assertGreater(path.stat().st_size, 0)
            self.assertEqual(entry["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        for name in (f"{stem}_plot.py", f"{stem}_invocation.json"):
            self.assertTrue((self.output / name).is_file(), name)
        return draft

    def test_one_call_execute_success_and_real_artifacts(self):
        completed = self.run_cli(
            "execute", "--case", self.case, "--data", self.data, "--type", "scatter",
            "--x", "x", "--y", "y", "--group", "group",
            "--out", self.output / "fig.png", "--pdf", self.output / "fig.pdf",
            "--draft", self.draft, "--output", self.result,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["finalization"]["written_by"], "finalize")
        self.assertTrue(result["finalization"]["reread_verified"])
        self.assertEqual(json.loads(self.result.read_text(encoding="utf-8")), result)
        draft = self.assert_real_artifacts("fig", self.draft, self.data)
        self.assertFalse(draft["readability"]["grayscale"]["distinguishable"])
        self.assertEqual(draft["readability"]["overall"], "redundant_encoding_applied")
        self.assertTrue(draft["readability"]["redundant_encoding"]["applied"])
        self.assertEqual(draft["readability"]["redundant_encoding"]["kind"], "marker")

    def test_one_call_execute_failure_still_finalizes_partial(self):
        completed = self.run_cli(
            "execute", "--case", self.case, "--data", self.data, "--type", "scatter",
            "--x", "not_a_column", "--y", "y", "--out", self.output / "bad.png",
            "--pdf", self.output / "bad.pdf", "--draft", self.draft,
            "--output", self.result, expected=1,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["figures"], [])
        self.assertIn("column not found", result["status_reason"])
        self.assertIn("required output_contract field", result["status_reason"])
        self.assertTrue(result["finalization"]["reread_verified"])
        self.assertFalse((self.output / "bad.png").exists())

    def test_csv_json_sqlite_all_six_real_chart_types(self):
        json_data = self.root / "small.json"
        json_data.write_text(json.dumps({"records": self.rows}), encoding="utf-8")
        database = self.root / "small.sqlite"
        connection = sqlite3.connect(database)
        connection.execute("CREATE TABLE observations (x REAL, y REAL, \"group\" TEXT)")
        connection.executemany(
            "INSERT INTO observations VALUES (?, ?, ?)",
            [(row["x"], row["y"], row["group"]) for row in self.rows],
        )
        connection.commit()
        connection.close()
        sources = [
            ("csv", self.data, []),
            ("json", json_data, []),
            ("sqlite", database, ["--table", "observations"]),
        ]
        modes = [
            ("histogram", ["--x", "x", "--group", "group"]),
            ("boxplot", ["--x", "group", "--y", "y"]),
            ("bar", ["--x", "group", "--y", "y"]),
            ("line", ["--x", "x", "--y", "y", "--group", "group"]),
            ("scatter", ["--x", "x", "--y", "y", "--group", "group"]),
            ("heatmap", ["--x", "x,y"]),
        ]
        for source_name, source, source_args in sources:
            for chart_type, fields in modes:
                with self.subTest(source=source_name, chart_type=chart_type):
                    stem = f"{source_name}_{chart_type}"
                    draft_path = self.work / f"{stem}_draft.json"
                    result_path = self.output / f"{stem}_result.json"
                    self.run_cli(
                        "chart", "--data", source, *source_args, "--type", chart_type, *fields,
                        "--out", self.output / f"{stem}.png", "--pdf", self.output / f"{stem}.pdf",
                        "--case", self.case, "--draft", draft_path,
                    )
                    draft = self.assert_real_artifacts(stem, draft_path, source)
                    if chart_type == "bar":
                        self.assertIn("zero baseline", draft["caption"])
                    if chart_type in {"histogram", "line", "scatter"}:
                        self.assertEqual(draft["readability"]["overall"], "redundant_encoding_applied")
                        self.assertTrue(draft["readability"]["redundant_encoding"]["applied"])
                    finalized = self.run_cli(
                        "finalize", "--case", self.case, "--draft", draft_path,
                        "--output", result_path,
                    )
                    result = json.loads(finalized.stdout)
                    self.assertEqual(result["status"], "success")
                    self.assertTrue(result["finalization"]["reread_verified"])
        self.assertFalse(self.result.exists(), "chart/finalize must only write the requested output path")

    def test_finalize_rejects_case_missing_artifact_and_bad_grayscale(self):
        self.chart()
        draft = json.loads(self.draft.read_text(encoding="utf-8"))
        draft["case_id"] = "wrong"
        draft.pop("caption")
        draft["evidence"].append({"item": "missing", "path": str(self.output / "missing.py")})
        draft["readability"]["overall"] = "pass"
        self.draft.write_text(json.dumps(draft), encoding="utf-8")
        completed = self.run_cli(
            "finalize", "--case", self.case, "--draft", self.draft,
            "--output", self.result, expected=1,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["case_id"], "vis-e2e")
        self.assertEqual(result["status"], "partial")
        self.assertIn("exactly match", result["status_reason"])
        self.assertIn("required output_contract field", result["status_reason"])
        self.assertIn("missing or empty", result["status_reason"])
        self.assertIn("grayscale failure", result["status_reason"])

    def test_finalize_rejects_tampered_snapshot_hash(self):
        self.chart()
        snapshot = self.output / "fig_data.csv"
        snapshot.write_bytes(snapshot.read_bytes() + b"tampered\n")
        completed = self.run_cli(
            "finalize", "--case", self.case, "--draft", self.draft,
            "--output", self.result, expected=1,
        )
        result = json.loads(completed.stdout)
        self.assertEqual(result["status"], "partial")
        self.assertIn("referenced artifact sha256 differs from file", result["status_reason"])
        self.assertIn("fig_data.csv", result["status_reason"])

    def test_zero_baseline_is_actual_bar_behavior_not_scatter(self):
        original_set_ylim = Axes.set_ylim

        def run_and_record(chart_type, fields):
            calls = []

            def recording_set_ylim(axis, *args, **kwargs):
                calls.append(kwargs)
                return original_set_ylim(axis, *args, **kwargs)

            args = argparse.Namespace(
                data=str(self.data), table=None, query=None, type=chart_type,
                x=fields[0], y=fields[1], group=None,
                out=str(self.output / f"baseline_{chart_type}.png"),
                pdf=str(self.output / f"baseline_{chart_type}.pdf"),
                width=3.5, height=2.8, dpi=300, errorbar=None,
                case=str(self.case), draft=str(self.work / f"baseline_{chart_type}.json"),
            )
            with mock.patch.object(Axes, "set_ylim", new=recording_set_ylim):
                plot.execute_chart(args)
            return calls

        bar_calls = run_and_record("bar", ("group", "y"))
        scatter_calls = run_and_record("scatter", ("x", "y"))
        self.assertTrue(any(call.get("bottom") == 0 for call in bar_calls))
        self.assertFalse(any(call.get("bottom") == 0 for call in scatter_calls))

    def test_recommendation_and_t_critical_values(self):
        completed = self.run_cli(
            "chart", "--purpose", "correlation", "--structure", "two_continuous",
        )
        self.assertIn("scatter", json.loads(completed.stdout)["choose"])
        self.assertFalse(self.result.exists())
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
        self.assertEqual(plot.error_bar_definition("ci95", [1])["status"], "unavailable")


if __name__ == "__main__":
    unittest.main()
