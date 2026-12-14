# -*- coding: utf-8 -*-
import importlib.util
import json
import math
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "stats.py"
spec = importlib.util.spec_from_file_location("stats_helper", SCRIPT)
stats = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stats)


class DistributionTests(unittest.TestCase):
    def test_distribution_against_published_reference_values(self):
        # chi-square_1(3.841458820694124) has upper tail 0.05; F_1,1(1) has tail 0.5.
        self.assertAlmostEqual(stats._chisq_pvalue(3.841458820694124, 1), 0.05, places=12)
        self.assertAlmostEqual(stats._f_pvalue(1.0, 1, 1), 0.5, places=12)
        # t_11,0.975 = 2.200985160082949 (NIST/R reference value).
        self.assertAlmostEqual(stats._t_critical(11, 0.95), 2.200985160082949, places=10)

    @unittest.skipUnless(stats._HAVE_SCIPY, "SciPy reference unavailable")
    def test_chisq_and_f_upper_tails_match_scipy(self):
        for chi2, df in [(0.2, 1), (3.84, 1), (7.2, 3), (25.0, 12)]:
            self.assertAlmostEqual(stats._chisq_pvalue(chi2, df), float(stats.st.chi2.sf(chi2, df)), places=12)
        for f, df1, df2 in [(0.5, 2, 10), (2.0, 3, 20), (10.0, 1, 5)]:
            self.assertAlmostEqual(stats._f_pvalue(f, df1, df2), float(stats.st.f.sf(f, df1, df2)), places=12)

    @unittest.skipUnless(stats._HAVE_SCIPY, "SciPy reference unavailable")
    def test_mean_ci_uses_actual_t_quantile(self):
        xs = [1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0, 128.0, 256.0, 512.0, 1024.0, 2048.0]
        actual = stats.mean_ci(xs)
        critical = float(stats.st.t.ppf(0.975, len(xs) - 1))
        se = stats.sd(xs) / math.sqrt(len(xs))
        expected = [stats.mean(xs) - critical * se, stats.mean(xs) + critical * se]
        for a, e in zip(actual, expected):
            self.assertAlmostEqual(a, e, places=12)


class CorrelationAndCategoricalTests(unittest.TestCase):
    def test_correlation_uses_joint_original_rows(self):
        result = stats.correlate(["1", None, "3", "4", "5"], ["2", "100", None, "8", "10"])
        self.assertEqual(result["n"], 3)
        self.assertEqual(result["complete_case_indices"], [0, 3, 4])
        self.assertEqual([r["row_index"] for r in result["excluded_rows"]], [1, 2])
        self.assertAlmostEqual(result["r"], 1.0)
        with self.assertRaises(ValueError):
            stats.correlate([1, 2], [1])

    def test_non_square_table_and_zero_effect(self):
        result = stats.categorical_test(list("AAABBB"), ["x", "y", "z", "x", "y", "z"])
        self.assertEqual(result["row_categories"], ["A", "B"])
        self.assertEqual(result["col_categories"], ["x", "y", "z"])
        self.assertEqual(result["contingency"], [[1, 1, 1], [1, 1, 1]])
        self.assertEqual(result["df"], 2)
        self.assertAlmostEqual(result["pearson_chi2"], 0.0)
        self.assertEqual(result["effect_size"]["value"], 0.0)
        self.assertNotEqual(result["effect_size"]["magnitude"], "large")
        self.assertAlmostEqual(result["p"], 1.0)

    def test_cramers_v_uses_pearson_not_fisher_odds_ratio(self):
        a = ["A"] * 10 + ["B"] * 12
        b = ["x"] + ["y"] * 9 + ["x"] * 10 + ["y"] * 2
        result = stats.categorical_test(a, b)
        n = result["n_complete"]
        expected_v = math.sqrt(result["pearson_chi2"] / n)
        self.assertAlmostEqual(result["effect_size"]["value"], expected_v, places=4)
        if "fisher_exact" in result:
            self.assertNotEqual(result["effect_size"]["value"], result["fisher_exact"]["odds_ratio"])


class ComparisonTests(unittest.TestCase):
    def test_unavailable_normality_does_not_trigger_nonparametric_test(self):
        unavailable = {"status": "unavailable", "conclusion": "无法检验", "p": None}
        with mock.patch.object(stats, "shapiro_test", return_value=unavailable), \
             mock.patch.object(stats, "levene_test", return_value={"status": "unavailable"}), \
             mock.patch.object(stats.st, "mannwhitneyu", side_effect=AssertionError("must not be called")) if stats._HAVE_SCIPY else mock.patch.object(stats, "_mann_whitney_u", side_effect=AssertionError("must not be called")):
            result = stats.two_group_compare([1.0, 2.0, 4.0], [2.0, 3.0, 8.0])
        self.assertEqual(result["test"], "unavailable")
        self.assertIsNone(result["p"])
        self.assertIn("not interpreted as non-normal", result["reason"])

    def test_heteroscedastic_normal_multi_group_uses_welch_anova(self):
        normal = {"status": "supports", "conclusion": "不拒绝正态", "p": 0.5}
        unequal = {"status": "rejects", "conclusion": "方差不齐", "p": 0.01}
        groups = [[1.0, 2.0, 4.0], [2.0, 4.0, 8.0, 16.0], [10.0, 20.0, 40.0]]
        with mock.patch.object(stats, "shapiro_test", return_value=normal), \
             mock.patch.object(stats, "levene_test", return_value=unequal):
            result = stats.multi_group_compare(groups)
        self.assertEqual(result["test"], "Welch ANOVA")
        self.assertEqual(result["df"][0], 2.0)
        self.assertGreater(result["df"][1], 0)
        self.assertIsNotNone(result["p"])

    def test_hedges_g_ci_is_for_g(self):
        x1, x2 = [1.0, 2.0, 4.0, 8.0], [2.0, 3.0, 5.0, 9.0]
        result = stats.two_group_compare(x1, x2)
        g = stats.hedges_g(x1, x2)
        expected = stats.d_ci(x1, x2, d=g)
        self.assertAlmostEqual(result["effect_size"]["value"], g, places=4)
        for actual, target in zip(result["effect_size"]["ci"], expected):
            self.assertAlmostEqual(actual, target, places=4)
        self.assertIn("Hedges' g", result["effect_size"]["ci_method"])

    def test_pair_id_alignment_and_validation(self):
        data = {"columns": {
            "y": ["1", "2", "10", "20"],
            "condition": ["pre", "pre", "post", "post"],
            "pid": ["p1", "p2", "p2", "p1"]}}
        names, groups, metadata = stats.paired_groups(data, "y", "condition", "pid")
        self.assertEqual(groups, [[1.0, 2.0], [20.0, 10.0]])
        self.assertEqual(metadata["pair_order"], ["p1", "p2"])
        duplicate = {"columns": {"y": [1, 2], "condition": ["pre", "pre"], "pid": ["p1", "p1"]}}
        with self.assertRaises(ValueError):
            stats.paired_groups(duplicate, "y", "condition", "pid")
        unmatched = {"columns": {"y": [1], "condition": ["pre"], "pid": ["p1"]}}
        with self.assertRaises(ValueError):
            stats.paired_groups(unmatched, "y", "condition", "pid")
        with self.assertRaises(ValueError):
            stats.two_group_compare([1.0], [1.0, 2.0], paired=True)

    def test_posthoc_holm_and_optional_tukey(self):
        names = ["A", "B", "C"]
        groups = [[1.0, 2.0, 4.0, 3.0], [3.0, 5.0, 7.0, 6.0], [10.0, 12.0, 14.0, 13.0]]
        holm = stats.posthoc_tests(groups, names, "holm")
        self.assertEqual(holm["status"], "success")
        self.assertEqual(len(holm["results"]), 3)
        adjusted = [r["adjusted_p"] for r in holm["results"]]
        raw = [r["p"] for r in holm["results"]]
        for a, p in zip(adjusted, raw):
            self.assertGreaterEqual(a, p)
            self.assertLessEqual(a, 1.0)
        if stats._HAVE_SCIPY and hasattr(stats.st, "tukey_hsd"):
            tukey = stats.posthoc_tests(groups, names, "tukey")
            self.assertEqual(tukey["status"], "success")
            self.assertEqual(len(tukey["results"]), 3)
            self.assertTrue(all("ci" in r for r in tukey["results"]))


class FinalizeAndCliTests(unittest.TestCase):
    def test_finalize_success_and_partial(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "stats-case", "output_contract": {
                "fields": ["case_id", "inference"], "required_artifacts": ["analysis.json"]}}), encoding="utf-8")
            draft = root / "draft.json"
            draft.write_text(json.dumps({"case_id": "wrong", "inference": {"test": "Welch"},
                                         "status": "success"}), encoding="utf-8")
            (root / "analysis.json").write_text("{}", encoding="utf-8")
            result = stats.finalize_result(str(case), str(draft), str(root / "result.json"))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["case_id"], "stats-case")
            draft.write_text("{}", encoding="utf-8")
            result = stats.finalize_result(str(case), str(draft), str(root / "result.json"))
            self.assertEqual(result["status"], "partial")
            self.assertIn("inference", result["status_reason"])

    def test_finalize_requires_explicit_valid_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "c", "output_contract": {
                "required": ["case_id", "inference"]}}), encoding="utf-8")
            draft = root / "draft.json"
            output = root / "result.json"
            for label, content, expected in [
                ("missing", {"inference": {"test": "Welch"}}, "missing"),
                ("invalid", {"inference": {"test": "Welch"}, "status": "done"}, "invalid"),
            ]:
                with self.subTest(label=label):
                    draft.write_text(json.dumps(content), encoding="utf-8")
                    result = stats.finalize_result(str(case), str(draft), str(output))
                    self.assertEqual(result["status"], "partial")
                    self.assertIn("draft status", result["status_reason"])
                    self.assertIn(expected, result["status_reason"])

    def test_finalize_allows_empty_required_uncertainty(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "c", "output_contract": {
                "required": ["case_id", "inference", "uncertainty"]}}), encoding="utf-8")
            draft = root / "draft.json"
            draft.write_text(json.dumps({"status": "success", "inference": {"test": "Welch"},
                                         "uncertainty": []}), encoding="utf-8")
            result = stats.finalize_result(str(case), str(draft), str(root / "result.json"))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["uncertainty"], [])

    def test_auxiliary_preserves_result_and_paired_requires_pair_id(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "data.json"
            data.write_text(json.dumps({"columns": {"x": [1, 2, 3], "y": [2, 4, 6],
                                                       "outcome": [1, 2], "condition": ["a", "b"]}}), encoding="utf-8")
            result_path = root / "result.json"
            result_path.write_text("sentinel", encoding="utf-8")
            ok = subprocess.run([sys.executable, str(SCRIPT), "correlate", str(data), "--x", "x", "--y", "y"],
                                cwd=root, capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(result_path.read_text(encoding="utf-8"), "sentinel")
            bad = subprocess.run([sys.executable, str(SCRIPT), "compare", str(data), "--outcome", "outcome",
                                  "--group", "condition", "--paired"], cwd=root,
                                 capture_output=True, text=True, encoding="utf-8")
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("pair-id", bad.stderr)
            self.assertEqual(result_path.read_text(encoding="utf-8"), "sentinel")

    def test_posthoc_and_non_square_categorical_cli(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            data = root / "data.json"
            data.write_text(json.dumps({"columns": {
                "y": [1, 2, 4, 3, 5, 7, 10, 12, 14],
                "g": ["A"] * 3 + ["B"] * 3 + ["C"] * 3,
                "a": list("AAABBB") + [None] * 3, "b": ["x", "y", "z", "x", "y", "z"] + [None] * 3
            }}), encoding="utf-8")
            posthoc = subprocess.run([sys.executable, str(SCRIPT), "posthoc", str(data),
                                      "--outcome", "y", "--group", "g", "--method", "holm"],
                                     capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(posthoc.returncode, 0, posthoc.stderr)
            self.assertEqual(len(json.loads(posthoc.stdout)["results"]), 3)
            categorical = subprocess.run([sys.executable, str(SCRIPT), "categorical", str(data),
                                          "--col1", "a", "--col2", "b"],
                                         capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(categorical.returncode, 0, categorical.stderr)
            result = json.loads(categorical.stdout)
            self.assertEqual(len(result["contingency"]), 2)
            self.assertEqual(len(result["contingency"][0]), 3)
            self.assertEqual(result["effect_size"]["magnitude"], "negligible")


if __name__ == "__main__":
    unittest.main()
