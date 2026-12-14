# -*- coding: utf-8 -*-
import csv
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "clean.py"
spec = importlib.util.spec_from_file_location("clean_helper", SCRIPT)
clean = importlib.util.module_from_spec(spec)
spec.loader.exec_module(clean)


class ParsingTests(unittest.TestCase):
    def test_numeric_sentinels_require_field_rule(self):
        self.assertTrue(clean.parse_number("9999")[0])
        self.assertEqual(clean.parse_number("9999")[1], 9999.0)
        self.assertEqual(clean.parse_number("-999")[1], -999.0)
        parsed = clean.parse_number("9999", {"missing_sentinels": [9999]})
        self.assertFalse(parsed[0])
        self.assertEqual(parsed[3], "missing")
        flags = clean.detect_outliers_series(["1", "2", "3", "4", "9999"],
                                             field_rule={"missing_sentinels": [9999]})
        self.assertEqual(flags, {})

    def test_censored_is_not_ordinary_missing(self):
        parsed = clean.parse_number("<0.01")
        self.assertFalse(parsed[0])
        self.assertEqual(parsed[3], "censored")
        status = clean.classify_missing("低于检出限")
        self.assertTrue(status["censored"])
        self.assertFalse(status["missing"])
        not_measured = clean.classify_missing("未检测")
        self.assertEqual(not_measured["status"], "not_measured")
        self.assertTrue(not_measured["missing"])
        self.assertFalse(not_measured["censored"])

    def test_units_and_percent_keep_raw_scale_and_metadata(self):
        pct = clean.parse_number("12%")
        self.assertEqual(pct[:4], (True, 12.0, "%", "numeric"))
        unit = clean.parse_number("2.3 mg/L")
        self.assertEqual(unit[:4], (True, 2.3, "mg/L", "numeric"))
        bad = clean.parse_number("12,34 mg")
        self.assertEqual(bad[3], "parse_error")
        self.assertEqual(bad[4], "invalid_thousands_separator")


class DedupTests(unittest.TestCase):
    def setUp(self):
        self.table = {"headers": ["id", "value"], "rows": [
            ["A", "1"], ["A", "2"], ["", "3"], ["", "3"], ["B", "4"]]}

    def test_no_rule_reports_without_merging(self):
        kept, groups, log = clean.dedup_rows(self.table, ["id"])
        self.assertEqual(kept, self.table["rows"])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["action"], "report_only")
        self.assertEqual(sum(x["action"] == "retain_missing_key" for x in log), 2)

    def test_explicit_keep_merges_only_complete_keys(self):
        kept, groups, log = clean.dedup_rows(self.table, ["id"], "first")
        self.assertEqual(len(kept), 4)
        self.assertEqual(groups[0]["source_rows"], [2, 3])
        self.assertEqual(groups[0]["retained_source_row"], 2)
        self.assertEqual([r for r in kept if r[0] == ""], [["", "3"], ["", "3"]])
        self.assertTrue(any(x.get("source_row") == 3 for x in log))

    def test_every_key_column_must_exist(self):
        with self.assertRaises(ValueError):
            clean.dedup_rows(self.table, ["id", "absent"], "first")


class RunAndReportTests(unittest.TestCase):
    def test_end_to_end_and_reconciliation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "raw.csv"
            source.write_text("id,conc\nA,1 g\nA,2 g\n,3 g\n,3 g\nB,9999\nC,<LOD\n", encoding="utf-8")
            self.assertFalse(source.read_bytes().startswith(b"\xef\xbb\xbf"))
            rules = root / "rules.json"
            rules.write_text(json.dumps({
                "field_rules": {"conc": {"target_unit": "mg", "missing_sentinels": [9999]}},
                "dedup": {"keys": ["id"], "keep": "first"}
            }), encoding="utf-8")
            cleaned_path = root / "cleaned_data.csv"
            report_path = root / "quality.json"
            summary = clean.run_cleaning(str(source), str(rules), str(cleaned_path), str(report_path))
            self.assertEqual(summary["row_totals"], {"raw": 6, "cleaned": 5, "dropped": 0, "merged": 1})
            report = json.loads(report_path.read_text(encoding="utf-8"))
            conc = next(f for f in report["fields"] if f["field"] == "conc")
            self.assertEqual(conc["missing"], 1)
            self.assertEqual(conc["censored"], 1)
            self.assertEqual(conc["conversions"], 4)
            self.assertEqual(conc["duplicate_groups"], 0)
            self.assertEqual(report["row_totals"]["merged"], 1)
            with cleaned_path.open(encoding="utf-8", newline="") as fh:
                rows = list(csv.reader(fh))
            self.assertEqual(len(rows), 6)
            self.assertEqual(sum(r[0] == "" for r in rows[1:]), 2)
            self.assertIn("1000", rows[1][1])
            proc = subprocess.run([sys.executable, str(SCRIPT), "run", str(source), "--rules", str(rules),
                                   "--cleaned", str(cleaned_path), "--report", str(report_path)],
                                  capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            bad_rules = root / "bad_rules.json"
            bad_rules.write_text(json.dumps({"dedup": {"keys": ["absent"], "keep": "first"}}), encoding="utf-8")
            failed = subprocess.run([sys.executable, str(SCRIPT), "run", str(source), "--rules", str(bad_rules),
                                     "--cleaned", str(root / "bad.csv"), "--report", str(root / "bad.json")],
                                    capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(failed.returncode, 0)
            self.assertFalse((root / "bad.csv").exists())


class FinalizeAndCliTests(unittest.TestCase):
    def test_finalize_success_partial_artifact_and_unmapped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            artifact = root / "cleaned.csv"
            artifact.write_text("x\n1\n", encoding="utf-8")
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "real-case", "output_contract": {
                "required": ["case_id", "quality_report"],
                "required_artifacts": ["cleaned.csv"]}}), encoding="utf-8")
            draft = root / "draft.json"
            draft.write_text(json.dumps({"case_id": "wrong", "quality_report": {"fields": []},
                                         "status": "success"}), encoding="utf-8")
            output = root / "result.json"
            result = clean.finalize_result(str(case), str(draft), str(output))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["case_id"], "real-case")
            self.assertEqual(json.loads(output.read_text(encoding="utf-8")), result)

            draft.write_text(json.dumps({"quality_report": None}), encoding="utf-8")
            result = clean.finalize_result(str(case), str(draft), str(output))
            self.assertEqual(result["status"], "partial")
            self.assertIn("empty", result["status_reason"])

            artifact.unlink()
            draft.write_text(json.dumps({"quality_report": {"ok": True}}), encoding="utf-8")
            result = clean.finalize_result(str(case), str(draft), str(output))
            self.assertEqual(result["status"], "partial")
            self.assertIn("artifact", result["status_reason"])

            case.write_text(json.dumps({"case_id": "x", "output_contract": {"arbitrary": True}}), encoding="utf-8")
            result = clean.finalize_result(str(case), str(draft), str(output))
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["unmapped"])

    def test_finalize_requires_explicit_valid_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "c", "output_contract": {
                "required": ["case_id", "quality_report"]}}), encoding="utf-8")
            draft = root / "draft.json"
            output = root / "result.json"
            for label, content, expected in [
                ("missing", {"quality_report": {"fields": []}}, "missing"),
                ("invalid", {"quality_report": {"fields": []}, "status": "done"}, "invalid"),
            ]:
                with self.subTest(label=label):
                    draft.write_text(json.dumps(content), encoding="utf-8")
                    result = clean.finalize_result(str(case), str(draft), str(output))
                    self.assertEqual(result["status"], "partial")
                    self.assertIn("draft status", result["status_reason"])
                    self.assertIn(expected, result["status_reason"])

    def test_finalize_allows_empty_required_uncertainty(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "c", "output_contract": {
                "required": ["case_id", "quality_report", "uncertainty"]}}), encoding="utf-8")
            draft = root / "draft.json"
            draft.write_text(json.dumps({"status": "success", "quality_report": {"fields": []},
                                         "uncertainty": []}), encoding="utf-8")
            result = clean.finalize_result(str(case), str(draft), str(root / "result.json"))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["uncertainty"], [])

    def test_diagnostic_does_not_overwrite_result_and_failures_are_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            table = root / "table.json"
            table.write_text(json.dumps({"headers": ["x"], "rows": [["1"]]}), encoding="utf-8")
            result_path = root / "result.json"
            sentinel = '{"do_not_touch": true}\n'
            result_path.write_text(sentinel, encoding="utf-8")
            ok = subprocess.run([sys.executable, str(SCRIPT), "report", str(table)],
                                cwd=root, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(result_path.read_text(encoding="utf-8"), sentinel)
            bad = subprocess.run([sys.executable, str(SCRIPT), "report", str(root / "missing.json")],
                                 cwd=root, capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(bad.returncode, 0)
            self.assertEqual(result_path.read_text(encoding="utf-8"), sentinel)

    def test_finalize_cli_partial_exit_two(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "case.json").write_text(json.dumps({"case_id": "c", "output_contract": ["case_id", "needed"]}), encoding="utf-8")
            (root / "draft.json").write_text("{}", encoding="utf-8")
            proc = subprocess.run([sys.executable, str(SCRIPT), "finalize", "--case", str(root / "case.json"),
                                   "--draft", str(root / "draft.json"), "--output", str(root / "result.json")],
                                  capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 2, proc.stderr)
            result = json.loads((root / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["case_id"], "c")


if __name__ == "__main__":
    unittest.main()
