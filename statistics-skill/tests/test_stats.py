# -*- coding: utf-8 -*-
import importlib.util
import json
import math
import sqlite3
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
    def test_descriptive_shape_uses_standard_sample_correction(self):
        values = [1.0, 2.0, 3.0, 4.0]
        self.assertAlmostEqual(stats.skewness(values), 0.0, places=12)
        self.assertAlmostEqual(stats.kurtosis(values), -1.2, places=12)
        described = stats.describe_column(values)
        self.assertAlmostEqual(described["sd"], math.sqrt(5.0 / 3.0), places=6)
        self.assertIn("bias=False", described["skewness_method"])
        self.assertIn("excess", described["kurtosis_method"])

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
        welch_primary = {"test": "Welch ANOVA", "status": "success", "p": 0.01}
        holm = stats.posthoc_tests(groups, names, "holm", primary=welch_primary)
        self.assertEqual(holm["status"], "success")
        self.assertEqual(len(holm["results"]), 3)
        adjusted = [r["adjusted_p"] for r in holm["results"]]
        raw = [r["p"] for r in holm["results"]]
        for a, p in zip(adjusted, raw):
            self.assertGreaterEqual(a, p)
            self.assertLessEqual(a, 1.0)
        if stats._HAVE_SCIPY and hasattr(stats.st, "tukey_hsd"):
            anova_primary = {"test": "one-way ANOVA", "status": "success", "p": 0.01}
            tukey = stats.posthoc_tests(groups, names, "tukey", primary=anova_primary)
            self.assertEqual(tukey["status"], "success")
            self.assertEqual(len(tukey["results"]), 3)
            self.assertTrue(all("ci" in r for r in tukey["results"]))


class DesignAndEffectTests(unittest.TestCase):
    def setUp(self):
        self.normal = {"status": "supports", "conclusion": "不拒绝正态", "p": 0.5}
        self.nonnormal = {"status": "rejects", "conclusion": "拒绝正态", "p": 0.01}
        self.fake_st = mock.Mock()
        self.fake_st.t.ppf.return_value = 1.96

    def test_mann_whitney_uses_directional_rank_biserial_known_value(self):
        self.fake_st.mannwhitneyu.return_value = (0.0, 0.1)
        with mock.patch.object(stats, "_HAVE_SCIPY", True), \
             mock.patch.object(stats, "st", self.fake_st), \
             mock.patch.object(stats, "shapiro_test", return_value=self.nonnormal), \
             mock.patch.object(stats, "levene_test", return_value={"status": "supports"}):
            result = stats.two_group_compare([1.0, 2.0, 3.0], [4.0, 5.0, 6.0])
        self.assertEqual(result["test"], "Mann-Whitney U")
        self.assertEqual(result["effect_size"]["type"], "rank-biserial correlation")
        self.assertEqual(result["effect_size"]["value"], -1.0)
        self.assertNotIn("Hedges", result["effect_size"]["type"])
        self.assertEqual(len(result["effect_size"]["ci"]), 2)
        self.assertEqual(result["direction"], "A < B")
        self.assertAlmostEqual(stats.rank_biserial([4.0, 5.0, 6.0], [1.0, 2.0, 3.0]), 1.0)

    def test_kruskal_uses_epsilon_squared_known_value(self):
        # For three completely separated groups of three, H=7.2 and epsilon²=(7.2-3+1)/(9-3).
        self.fake_st.kruskal.return_value = (7.2, 0.0273)
        groups = [[1.0, 2.0, 3.0], [4.0, 5.0, 6.0], [7.0, 8.0, 9.0]]
        with mock.patch.object(stats, "_HAVE_SCIPY", True), \
             mock.patch.object(stats, "st", self.fake_st), \
             mock.patch.object(stats, "shapiro_test", return_value=self.nonnormal), \
             mock.patch.object(stats, "levene_test", return_value={"status": "supports"}):
            result = stats.multi_group_compare(groups)
        self.assertEqual(result["test"], "Kruskal-Wallis")
        self.assertEqual(result["effect_size"]["type"], "epsilon-squared")
        self.assertAlmostEqual(result["effect_size"]["value"], 5.2 / 6.0, places=4)
        self.assertNotEqual(result["effect_size"]["type"], "eta-squared")
        self.assertEqual(len(result["effect_size"]["ci"]), 2)

    def test_unavailable_primary_and_welch_tukey_never_generate_posthoc_p(self):
        groups = [[1.0, 2.0, 3.0], [3.0, 4.0, 5.0], [8.0, 9.0, 10.0]]
        unavailable = stats.posthoc_tests(
            groups, ["A", "B", "C"], "holm",
            primary={"test": "unavailable", "status": "unavailable", "p": None})
        self.assertEqual(unavailable["status"], "unavailable")
        self.assertEqual(unavailable["results"], [])
        self.assertNotIn("adjusted_p", unavailable)
        with mock.patch.object(stats, "_HAVE_SCIPY", True), mock.patch.object(stats, "st", self.fake_st):
            welch_tukey = stats.posthoc_tests(
                groups, ["A", "B", "C"], "tukey",
                primary={"test": "Welch ANOVA", "status": "success", "p": 0.01})
        self.assertEqual(welch_tukey["status"], "unavailable")
        self.assertEqual(welch_tukey["results"], [])
        self.fake_st.tukey_hsd.assert_not_called()
        with self.assertRaises(ValueError):
            stats.posthoc_tests(groups, ["A", "B", "C"], "holm")

    def test_kruskal_posthoc_uses_adjusted_mann_whitney_not_welch(self):
        self.fake_st.mannwhitneyu.side_effect = [(0.0, 0.04), (0.0, 0.03), (0.0, 0.02)]
        groups = [[1.0, 2.0], [4.0, 5.0], [7.0, 8.0]]
        with mock.patch.object(stats, "_HAVE_SCIPY", True), mock.patch.object(stats, "st", self.fake_st):
            result = stats.posthoc_tests(
                groups, ["A", "B", "C"], "holm",
                primary={"test": "Kruskal-Wallis", "status": "success", "p": 0.02})
        self.assertEqual(result["pairwise_test"], "Mann-Whitney U")
        self.assertTrue(all(r["test"] == "Mann-Whitney U" for r in result["results"]))
        self.assertTrue(all(r["effect_size"]["type"] == "rank-biserial correlation" for r in result["results"]))
        self.assertTrue(all(r["adjusted_p"] is not None for r in result["results"]))
        self.assertEqual(self.fake_st.mannwhitneyu.call_count, 3)

    def test_paired_branch_tests_differences_and_welch_avoids_equal_variance(self):
        self.fake_st.ttest_rel.return_value = (2.0, 0.1)
        with mock.patch.object(stats, "_HAVE_SCIPY", True), \
             mock.patch.object(stats, "st", self.fake_st), \
             mock.patch.object(stats, "shapiro_test", return_value=self.normal) as shapiro:
            paired = stats.two_group_compare([2.0, 4.0, 8.0], [1.0, 2.0, 5.0], paired=True)
        self.assertEqual(paired["test"], "paired t")
        self.assertEqual(shapiro.call_args.args[0], [1.0, 2.0, 3.0])
        self.fake_st.ttest_ind.return_value = (1.0, 0.3)
        with mock.patch.object(stats, "_HAVE_SCIPY", True), \
             mock.patch.object(stats, "st", self.fake_st), \
             mock.patch.object(stats, "shapiro_test", return_value=self.normal), \
             mock.patch.object(stats, "levene_test", return_value={"status": "unavailable"}):
            independent = stats.two_group_compare([1.0, 2.0, 4.0], [2.0, 4.0, 9.0])
        self.assertEqual(independent["test"], "Welch's t")
        self.assertFalse(self.fake_st.ttest_ind.call_args.kwargs["equal_var"])
        self.assertIsNotNone(independent["mean_difference_ci"])

    def test_auto_correlation_uses_assumption_branch(self):
        self.fake_st.pearsonr.return_value = (0.5, 0.2)
        self.fake_st.spearmanr.return_value = (0.4, 0.3)
        with mock.patch.object(stats, "_HAVE_SCIPY", True), \
             mock.patch.object(stats, "st", self.fake_st), \
             mock.patch.object(stats, "shapiro_test", return_value=self.normal):
            pearson = stats.correlate([1, 2, 3, 4], [2, 4, 5, 8], "auto")
        self.assertEqual(pearson["method"], "pearson")
        with mock.patch.object(stats, "_HAVE_SCIPY", True), \
             mock.patch.object(stats, "st", self.fake_st), \
             mock.patch.object(stats, "shapiro_test", side_effect=[self.normal, self.nonnormal]):
            spearman = stats.correlate([1, 2, 3, 4], [2, 4, 5, 8], "auto")
        self.assertEqual(spearman["method"], "spearman")
        self.assertIn("joint complete-case", spearman["missing_policy"])

    def test_matched_rank_biserial_known_value(self):
        self.assertAlmostEqual(stats.matched_rank_biserial([1.0, -2.0, 3.0]), 1.0 / 3.0)

    def test_posthoc_rejects_primary_from_different_groups_or_sizes(self):
        groups = [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0]]
        with self.assertRaises(ValueError):
            stats.posthoc_tests(groups, ["A", "B", "C"], "holm", primary={
                "test": "Welch ANOVA", "status": "success", "p": 0.01, "n": [2, 2, 99]})
        with self.assertRaises(ValueError):
            stats.posthoc_tests(groups, ["A", "B", "C"], "holm", primary={
                "test": "Welch ANOVA", "status": "success", "p": 0.01,
                "group_names": ["A", "B", "other"]})


class FinalizeAndCliTests(unittest.TestCase):
    def test_finalize_success_and_partial(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "stats-case", "output_contract": {
                "fields": ["case_id", "inference"], "required_artifacts": ["analysis.json"]}}), encoding="utf-8")
            draft = root / "draft.json"
            draft.write_text(json.dumps({"case_id": "wrong", "inference": {"test": "Welch's t", "p": 0.1},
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
                ("missing", {"inference": {"test": "Welch's t", "p": 0.1}}, "missing"),
                ("invalid", {"inference": {"test": "Welch's t", "p": 0.1}, "status": "done"}, "invalid"),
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
            draft.write_text(json.dumps({"status": "success", "inference": {"test": "Welch's t", "p": 0.1},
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
            primary = root / "primary.json"
            primary.write_text(json.dumps({"test": "Welch ANOVA", "status": "success", "p": 0.01}), encoding="utf-8")
            posthoc = subprocess.run([sys.executable, str(SCRIPT), "posthoc", str(data),
                                      "--outcome", "y", "--group", "g", "--method", "holm",
                                      "--main-result", str(primary)],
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


class RealSourceAndExecuteTests(unittest.TestCase):
    def test_real_csv_sqlite_chart_and_execute_cli(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            work = root / "work"; output = root / "output"
            work.mkdir()
            csv_path = root / "small.csv"
            csv_path.write_text("x,y,group\n1,2,A\n2,4,A\n3,6,B\n4,8,B\n5,10,B\n", encoding="utf-8")
            data_path = work / "data.json"
            loaded = subprocess.run([sys.executable, str(SCRIPT), "read-table", str(csv_path),
                                     "-o", str(data_path)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(loaded.returncode, 0, loaded.stderr)
            data = json.loads(data_path.read_text(encoding="utf-8"))
            self.assertEqual(data["meta"]["source_type"], "csv")
            self.assertEqual(data["meta"]["fields"]["x"]["inferred_type"], "numeric")
            self.assertEqual(len(data["meta"]["sha256"]), 64)
            data["meta"]["fields"]["x"]["unit"] = "cm"
            data["meta"]["fields"]["x"]["dictionary_source"] = "test dictionary"
            data_path.write_text(json.dumps(data), encoding="utf-8")
            described = subprocess.run([sys.executable, str(SCRIPT), "describe", str(data_path)],
                                       capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(described.returncode, 0, described.stderr)
            described_json = json.loads(described.stdout)
            self.assertEqual(described_json["descriptive_stats"]["x"]["unit"], "cm")
            self.assertEqual(described_json["descriptive_stats"]["x"]["unit_status"], "reported")

            db_path = root / "small.sqlite"
            con = sqlite3.connect(db_path)
            con.execute('CREATE TABLE "measurement table" (id INTEGER, outcome REAL, species TEXT)')
            con.executemany('INSERT INTO "measurement table" VALUES (?, ?, ?)',
                            [(1, 1.5, "A"), (2, 2.5, "B"), (3, None, "B")])
            con.commit(); con.close()
            db_json = work / "db.json"
            db_read = subprocess.run([sys.executable, str(SCRIPT), "read-db", str(db_path),
                                      "--table", "measurement table", "-o", str(db_json)],
                                     capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(db_read.returncode, 0, db_read.stderr)
            db_data = json.loads(db_json.read_text(encoding="utf-8"))
            self.assertEqual(db_data["meta"]["source_type"], "sqlite")
            self.assertEqual(db_data["meta"]["fields"]["outcome"]["declared_type"], "REAL")
            self.assertIn('SELECT * FROM "measurement table"', db_data["meta"]["executed_sql"])
            self.assertEqual(db_data["columns"]["outcome"], [1.5, 2.5, None])
            query = 'SELECT id AS sample_id, outcome FROM "measurement table" WHERE outcome > 1 ORDER BY id'
            queried = subprocess.run([sys.executable, str(SCRIPT), "read-db", str(db_path),
                                      "--query", query], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(queried.returncode, 0, queried.stderr)
            query_data = json.loads(queried.stdout)
            self.assertEqual(query_data["meta"]["n_rows"], 2)
            self.assertEqual(query_data["meta"]["query"], query)
            self.assertEqual(query_data["columns"]["sample_id"], [1, 2])

            chart_path = output / "standalone.png"
            chart = subprocess.run([sys.executable, str(SCRIPT), "chart", str(data_path),
                                    "--x", "x", "--y", "y", "--output", str(chart_path)],
                                   capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(chart.returncode, 0, chart.stderr)
            chart_record = json.loads(chart.stdout)
            self.assertEqual(chart_record["status"], "success")
            self.assertTrue(chart_path.read_bytes().startswith(b"\x89PNG"))

            case_path = root / "case.json"
            case_path.write_text(json.dumps({"case_id": "real-cli", "output_contract": {
                "required": ["case_id", "status", "data_summary", "data_preparation", "descriptive_stats",
                             "inference", "effect_size", "confidence_intervals", "charts", "evidence", "runtime"],
                "required_artifacts": ["chart.png"]}}), encoding="utf-8")
            draft_path = work / "result_draft.json"
            result_path = output / "result.json"
            executed = subprocess.run([sys.executable, str(SCRIPT), "execute", str(csv_path),
                                       "--x", "x", "--y", "y", "--correlation-method", "pearson",
                                       "--draft", str(draft_path), "--case", str(case_path),
                                       "--output", str(result_path)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(executed.returncode, 0, executed.stderr + "\n" + executed.stdout)
            result = json.loads(result_path.read_text(encoding="utf-8"))
            self.assertEqual(result["case_id"], "real-cli")
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["inference"]["n"], 5)
            self.assertAlmostEqual(result["inference"]["r"], 1.0)
            self.assertTrue((output / "chart.png").is_file())
            self.assertEqual(result["charts"][0]["type"], "scatterplot")
            self.assertTrue((work / "run_input_snapshot.json").is_file())
            self.assertTrue(draft_path.is_file())

    def test_execute_still_finalizes_partial_when_primary_unavailable(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source = root / "groups.csv"
            source.write_text("y,g\n1,A\n2,A\n3,B\n4,B\n5,C\n6,C\n", encoding="utf-8")
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "partial-cli", "output_contract": {
                "required": ["case_id", "status", "inference", "multiple_comparison"]}}), encoding="utf-8")
            output = root / "result.json"
            executed = subprocess.run([sys.executable, str(SCRIPT), "execute", str(source),
                                       "--outcome", "y", "--group", "g", "--no-chart",
                                       "--draft", str(root / "draft.json"), "--case", str(case),
                                       "--output", str(output)], capture_output=True, text=True, encoding="utf-8")
            if not stats._HAVE_SCIPY:
                self.assertEqual(executed.returncode, 2, executed.stderr)
                result = json.loads(output.read_text(encoding="utf-8"))
                self.assertEqual(result["status"], "partial")
                self.assertEqual(result["inference"]["test"], "unavailable")
                self.assertEqual(result["multiple_comparison"]["results"], [])

    def test_missing_database_still_creates_partial_final_without_creating_db(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            missing = root / "missing.sqlite"
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "missing-db", "output_contract": {
                "required": ["case_id", "status"]}}), encoding="utf-8")
            output = root / "result.json"
            executed = subprocess.run([sys.executable, str(SCRIPT), "execute", str(missing),
                                       "--draft", str(root / "draft.json"), "--case", str(case),
                                       "--output", str(output)], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(executed.returncode, 2, executed.stderr)
            self.assertFalse(missing.exists())
            result = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(result["status"], "partial")
            self.assertIn("does not exist", result["status_reason"])

    def test_finalize_rejects_false_chart_and_statistical_mismatches(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            case = root / "case.json"
            case.write_text(json.dumps({"case_id": "c", "output_contract": {
                "required": ["case_id", "status", "inference", "effect_size", "charts"]}}), encoding="utf-8")
            draft = root / "draft.json"
            draft.write_text(json.dumps({"status": "success",
                "inference": {"test": "Mann-Whitney U", "status": "success", "p": 0.04},
                "effect_size": {"type": "Hedges' g", "value": 0.5},
                "charts": [{"type": "boxplot", "path": "missing.png"}]}), encoding="utf-8")
            result = stats.finalize_result(str(case), str(draft), str(root / "result.json"))
            self.assertEqual(result["status"], "partial")
            self.assertIn("rank-biserial", result["status_reason"])
            self.assertIn("chart artifact", result["status_reason"])
            draft.write_text(json.dumps({"status": "success",
                "inference": {"test": "unavailable", "status": "unavailable", "p": None},
                "effect_size": {"type": "epsilon-squared", "value": None},
                "multiple_comparison": {"method": "holm", "results": [{"p": 0.01, "adjusted_p": 0.03}]},
                "charts": []}), encoding="utf-8")
            result = stats.finalize_result(str(case), str(draft), str(root / "result.json"))
            self.assertEqual(result["status"], "partial")
            self.assertIn("posthoc p-values are forbidden", result["status_reason"])


if __name__ == "__main__":
    unittest.main()
