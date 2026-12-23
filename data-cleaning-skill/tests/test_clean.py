# -*- coding: utf-8 -*-
import csv
import importlib.util
import json
import shutil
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

    def test_nonblank_missing_tokens_require_field_rule(self):
        for token in ("NA", "ND", "N/A", "null", "None", "-", "."):
            with self.subTest(token=token):
                self.assertEqual(clean.classify_missing(token)["status"], "valid")
                self.assertFalse(clean.parse_number(token)[0])
                self.assertEqual(clean.parse_number(token)[3], "parse_error")
                explicit = clean.classify_missing(token, {"missing_sentinels": [token]})
                self.assertEqual(explicit["status"], "missing")
        self.assertEqual(clean.classify_missing("  ")["status"], "missing")

    def test_censored_is_not_ordinary_missing(self):
        parsed = clean.parse_number("<0.01")
        self.assertFalse(parsed[0])
        self.assertEqual(parsed[3], "censored")
        self.assertEqual(clean.parse_number("<0.01 mg/L")[3], "censored")
        self.assertEqual(clean.parse_number("<not-a-number")[3], "parse_error")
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
        grouped = clean.parse_number("1,234.5 mg")
        self.assertEqual(grouped[:4], (True, 1234.5, "mg", "numeric"))
        molar = clean.parse_number("1 M")
        self.assertEqual(molar[:4], (True, 1.0, "M", "numeric"))
        table = {"headers": ["x"], "rows": [["1 M"], ["1 mM"]], "meta": {}}
        converted, _, _ = clean.apply_field_rules(table, {"x": {"target_unit": "mM"}})
        self.assertEqual(converted["rows"][0][0], "1000")
        self.assertEqual(converted["rows"][1][0], "1")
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

    def test_near_duplicate_normalization_is_explicit(self):
        table = {"headers": ["id", "value"], "rows": [[" A ", "1"], ["a", "2"]]}
        kept, groups, _ = clean.dedup_rows(table, ["id"], "first")
        self.assertEqual(len(kept), 2)
        self.assertEqual(groups, [])
        kept, groups, _ = clean.dedup_rows(table, ["id"], "first", normalize=True)
        self.assertEqual(len(kept), 1)
        self.assertTrue(groups[0]["normalized"])

    def test_declared_missing_key_sentinel_is_not_merged(self):
        table = {"headers": ["id", "value"], "rows": [["-999", "1"], ["-999", "2"]]}
        rules = {"id": {"missing_sentinels": [-999]}}
        kept, groups, log = clean.dedup_rows(table, ["id"], "first", field_rules=rules)
        self.assertEqual(len(kept), 2)
        self.assertEqual(groups, [])
        self.assertEqual(sum(x["action"] == "retain_missing_key" for x in log), 2)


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
            # The removed duplicate's conversion stays in the raw processing log,
            # but the field total counts only conversions represented in cleaned rows.
            self.assertEqual(len(report["conversion_log"]), 4)
            self.assertEqual(conc["conversions"], 3)
            self.assertEqual(conc["duplicate_groups"], 0)
            self.assertEqual(conc["outlier_scope"], "not_requested")
            self.assertEqual(report["row_totals"]["merged"], 1)
            self.assertEqual(len(report["cell_audit"]), 10)
            removed = next(c for c in report["cell_audit"]
                           if c["source_row"] == 2 and c["field"] == "conc")
            self.assertEqual(removed["raw_value"], "1 g")
            self.assertEqual(removed["value"], "1000")
            self.assertEqual(removed["source_unit"], "g")
            self.assertIsNone(removed["error"])
            missing = next(c for c in report["cell_audit"]
                           if c["source_row"] == 6 and c["field"] == "conc")
            self.assertEqual(missing["status"], "missing")
            self.assertEqual(missing["raw_value"], "9999")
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
            original_bytes = source.read_bytes()
            overwrite = subprocess.run([sys.executable, str(SCRIPT), "run", str(source),
                                        "--rules", str(rules), "--cleaned", str(source),
                                        "--report", str(root / "unused.json")],
                                       capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(overwrite.returncode, 0)
            self.assertEqual(source.read_bytes(), original_bytes)

    def test_explicit_qc_and_text_fields_reconcile(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "raw.csv"
            source.write_text("id,conc,note\nA,1 g,NA\nB,4 g,ND\n", encoding="utf-8")
            rules = root / "rules.json"
            rules.write_text(json.dumps({
                "field_rules": {
                    "conc": {"data_type": "numeric", "target_unit": "mg",
                             "value_range": [0, 2500]},
                    "note": {"data_type": "text"},
                }
            }), encoding="utf-8")
            report_path = root / "quality.json"
            summary = clean.run_cleaning(str(source), str(rules), str(root / "clean.csv"), str(report_path))
            self.assertFalse(summary["merges_applied"])
            report = json.loads(report_path.read_text(encoding="utf-8"))
            conc = next(f for f in report["fields"] if f["field"] == "conc")
            self.assertEqual(conc["outliers"], 1)
            self.assertEqual(conc["outlier_scope"], "explicit_value_range")
            self.assertEqual(conc["outlier_rows"], [3])
            self.assertEqual(conc["conversions"], 2)
            note = next(f for f in report["fields"] if f["field"] == "note")
            self.assertEqual(note["missing"], 0)
            self.assertEqual(note["parse_errors"], 0)
            cells = [c for c in report["cell_audit"] if c["field"] == "note"]
            self.assertEqual([(c["raw_value"], c["status"], c["error"]) for c in cells],
                             [("NA", "text", None), ("ND", "text", None)])
            outlier = next(c for c in report["cell_audit"]
                           if c["field"] == "conc" and c["source_row"] == 3)
            self.assertEqual(outlier["outlier"], "physical")
            self.assertEqual(outlier["value"], "4000")

    def test_source_row_only_audit_entries_do_not_crash_report(self):
        table = {"headers": ["x"], "rows": [["1"]]}
        audit = {"change_log": [{"field": "x", "source_row": 2, "action": "flag"}],
                 "conversion_log": [], "duplicate_groups": []}
        report = clean.field_report(table, audit)
        self.assertEqual(report[0]["affected_rows"], [2])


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

    def test_explicit_workorder_execute_runs_and_finalizes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "example"
            shutil.copytree(ROOT / "examples", root)
            workorder = root / "workorder.json"
            proc = subprocess.run([sys.executable, str(SCRIPT), "execute", "--workorder", str(workorder)],
                                  cwd=Path(td), capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(proc.returncode, 0, proc.stderr)
            console = json.loads(proc.stdout)
            self.assertEqual(console["status"], "success")
            self.assertNotIn("cell_audit", console)
            result_path = root / "out" / "result.json"
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["case_id"], "example-only-explicit-workorder")
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["quality_report"]["row_totals"],
                             {"raw": 6, "cleaned": 5, "dropped": 0, "merged": 1})
            self.assertEqual(len(result["cell_audit"]), 15)
            self.assertTrue((root / "out" / "result_draft.json").is_file())
            self.assertTrue((root / "out" / "cleaned_data.csv").is_file())
            conc = next(f for f in result["quality_report"]["fields"] if f["field"] == "conc")
            self.assertEqual(conc["conversions"], 2)
            self.assertEqual(conc["outliers"], 1)
            notes = [c for c in result["cell_audit"] if c["field"] == "note"]
            self.assertEqual([c["raw_value"] for c in notes], ["NA", "ND", "null", "-", "."])
            self.assertTrue(all(c["status"] == "text" and c["error"] is None for c in notes))

            rules = json.loads((root / "rules.json").read_text(encoding="utf-8"))
            rules["field_rules"]["conc"]["target_unit"] = "kg"
            (root / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
            unavailable = subprocess.run([sys.executable, str(SCRIPT), "execute", "--workorder", str(workorder)],
                                         cwd=Path(td), capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(unavailable.returncode, 2, unavailable.stderr)
            partial = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(partial["status"], "partial")
            self.assertIn("conversion unavailable", partial["status_reason"])
            self.assertTrue(any(u.get("item") == "unit_conversion" for u in partial["uncertainty"]))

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
