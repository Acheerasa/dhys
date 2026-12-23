import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from PIL import Image


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "pipeline.py"
sys.path.insert(0, str(ROOT / "scripts"))
import stats_core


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

    def run_pipeline(self, *extra):
        return self.run_cli("run", "--case", self.case, "--data", self.data,
                            "--work", self.work, "--output", self.output, *extra)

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

    def test_unavailable_inference_null_effect_report_and_finalize(self):
        self.data.write_text("outcome,group\n1,A\n2,A\n3,B\n5,B\n8,C\n13,C\n", encoding="utf-8")
        self.run_pipeline("--outcome", "outcome", "--group", "group")
        stats = json.loads((self.work / "stats.json").read_text(encoding="utf-8"))
        inference = stats["inference"]
        self.assertEqual(inference["status"], "unavailable")
        self.assertIsNone(inference["effect_size"]["type"])
        self.assertIsNone(inference["effect_size"]["value"])
        self.assertEqual(inference["posthoc"]["status"], "unavailable")
        self.assertEqual(inference["posthoc"]["results"], [])
        self.assertNotIn("p", inference["posthoc"])
        report = (self.output / "report.md").read_text(encoding="utf-8")
        self.assertIn("Effect size: n/a=n/a; CI=n/a.", report)
        self.assertIn("posthoc comparisons were not run", report)
        finalized = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                 "--output", self.result)
        self.assertEqual(json.loads(finalized.stdout)["status"], "success")

    def test_finalize_rejects_fake_p_and_arbitrary_report_or_stats_tampering(self):
        self.data.write_text("outcome,group\n1,A\n2,A\n3,B\n5,B\n8,C\n13,C\n", encoding="utf-8")
        self.run_pipeline("--outcome", "outcome", "--group", "group")
        draft = json.loads(self.draft.read_text(encoding="utf-8"))
        self.assertEqual(draft["statistics"]["inference"]["status"], "unavailable")
        draft["statistics"]["inference"]["p"] = 0.5
        self.draft.write_text(json.dumps(draft), encoding="utf-8")
        rejected = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                "--output", self.result, expected=1)
        reason = json.loads(rejected.stdout)["status_reason"]
        self.assertIn("unavailable inference must not contain a p-value", reason)
        self.assertIn("result.statistics differs", reason)

        self.run_pipeline("--outcome", "outcome", "--group", "group")
        report = self.output / "report.md"
        original = report.read_text(encoding="utf-8")
        report.write_text(original.replace("retained and 0 excluded", "retained and 999 excluded"), encoding="utf-8")
        rejected = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                "--output", self.result, expected=1)
        self.assertIn("report outputs sha256 mismatch", json.loads(rejected.stdout)["status_reason"])

        self.run_pipeline("--outcome", "outcome", "--group", "group")
        stats_path = self.work / "stats.json"
        stats = json.loads(stats_path.read_text(encoding="utf-8"))
        stats["inference"]["n_complete"] = 999
        stats_path.write_text(json.dumps(stats), encoding="utf-8")
        rejected = self.run_cli("finalize", "--case", self.case, "--draft", self.draft,
                                "--output", self.result, expected=1)
        self.assertIn("visualize inputs sha256 mismatch", json.loads(rejected.stdout)["status_reason"])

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


class StatsCoreTests(unittest.TestCase):
    @staticmethod
    def normal(status="supports"):
        return {"method": "mocked Shapiro state", "W": 0.9, "p": 0.2 if status == "supports" else 0.01,
                "status": status, "conclusion": "mocked assumption state"}

    @staticmethod
    def variance_state(status="supports"):
        return {"method": "mocked Levene state", "statistic": 1.0, "p": 0.2 if status == "supports" else 0.01,
                "status": status, "conclusion": "mocked assumption state"}

    def test_student_t_known_reference_values_and_joint_complete_case(self):
        data = {"columns": {"outcome": [1, 2, 3, 4, 5, 7, None, 8],
                            "group": ["A", "A", "A", "B", "B", "B", "A", None]}}
        with mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal()), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state()):
            result = stats_core.independent_analysis(data, "outcome", "group", posthoc="none")
        # Reference: R/Student t for [1,2,3] vs [4,5,7], t=-sqrt(10), df=4.
        self.assertEqual(result["test"], "Student's t")
        self.assertEqual(result["df"], 4)
        self.assertAlmostEqual(result["statistic"], -3.1622776601683795, places=12)
        self.assertAlmostEqual(result["p"], 0.0341094231674096, places=12)
        self.assertAlmostEqual(result["effect_size"]["value"], -2.0655911179772892, places=12)
        self.assertEqual((result["n_input"], result["n_complete"], result["n_excluded"]), (8, 6, 2))
        self.assertEqual([row["row_index"] for row in result["excluded_rows"]], [6, 7])
        # Reference two-sided 95% CI for [1,2,3]: 2 +/- t(.975,3)*1/sqrt(3).
        self.assertAlmostEqual(result["group_descriptives"][0]["mean_ci"][0], -0.48413771175032627, places=12)
        self.assertAlmostEqual(result["group_descriptives"][0]["mean_ci"][1], 4.484137711750327, places=12)

    def test_welch_t_known_reference_values(self):
        with mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal()), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("rejects")):
            result = stats_core.two_group_compare([1, 2, 4, 8], [2, 3, 5, 9])
        self.assertEqual(result["test"], "Welch's t")
        self.assertEqual(result["df"], 6.0)
        self.assertAlmostEqual(result["statistic"], -0.45683219257612856, places=12)
        self.assertAlmostEqual(result["p"], 0.6638637315015704, places=12)

    def test_anova_known_reference_values(self):
        with mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal()), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state()):
            result = stats_core.multi_group_compare([[1, 2, 3], [2, 3, 4], [3, 4, 5]])
        # For these equally spaced groups SSB=6, SSW=6, hence F=3 and F(2,6) upper tail=0.125.
        self.assertEqual(result["test"], "one-way ANOVA")
        self.assertEqual(result["df"], [2, 6])
        self.assertAlmostEqual(result["statistic"], 3.0, places=12)
        self.assertAlmostEqual(result["p"], 0.125, places=12)
        self.assertAlmostEqual(result["effect_size"]["value"], 0.5, places=12)

    def test_welch_anova_known_reference_values(self):
        groups = [[1, 2, 4, 8], [2, 3, 5, 9], [3, 6, 8, 12]]
        with mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal()), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("rejects")):
            result = stats_core.multi_group_compare(groups)
        self.assertEqual(result["test"], "Welch ANOVA")
        self.assertAlmostEqual(result["statistic"], 0.9439701922979711, places=12)
        self.assertAlmostEqual(result["df"][1], 5.955288783700936, places=12)
        self.assertAlmostEqual(result["p"], 0.44045071363764665, places=12)

    def test_scipy_nonparametric_branches(self):
        fake_scipy = mock.Mock()
        fake_scipy.mannwhitneyu.return_value = (3.0, 0.25)
        fake_scipy.kruskal.return_value = (4.2, 0.1224564282529819)
        with mock.patch.object(stats_core, "HAVE_SCIPY", True), \
             mock.patch.object(stats_core, "st", fake_scipy), \
             mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal("rejects")), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("rejects")):
            two = stats_core.two_group_compare([1, 2, 3], [4, 5, 7])
            fake_scipy.mannwhitneyu.return_value = (9.0, 0.1)
            higher = stats_core.two_group_compare([4, 5, 6], [1, 2, 3])
            multi = stats_core.multi_group_compare([[1, 2, 3], [2, 3, 4], [8, 9, 10]])
        self.assertEqual((two["test"], two["df"], two["p"]), ("Mann-Whitney U", None, 0.25))
        self.assertEqual(two["effect_size"]["type"], "rank-biserial correlation")
        self.assertAlmostEqual(two["effect_size"]["value"], -1.0 / 3.0, places=12)
        self.assertIsNone(two["effect_size"]["ci"])
        self.assertIn("not implemented", two["effect_size"]["ci_note"])
        self.assertEqual(two["direction"], "first < second")
        self.assertEqual(higher["effect_size"]["value"], 1.0)
        self.assertEqual(higher["direction"], "first > second")
        self.assertEqual((multi["test"], multi["df"], multi["p"]),
                         ("Kruskal-Wallis", 2, 0.1224564282529819))
        self.assertEqual(multi["effect_size"]["type"], "epsilon-squared")
        self.assertAlmostEqual(multi["effect_size"]["value"], 2.2 / 6.0, places=12)

    @unittest.skipUnless(stats_core.HAVE_SCIPY, "real SciPy nonparametric branch")
    def test_real_rank_biserial_direction_and_kruskal_epsilon(self):
        with mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal("rejects")), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("rejects")):
            higher = stats_core.two_group_compare([4, 5, 6], [1, 2, 3])
            lower = stats_core.two_group_compare([1, 2, 3], [4, 5, 6])
            multi = stats_core.multi_group_compare([[1, 2, 3], [4, 5, 6], [7, 8, 9]])
        # SciPy returns U1: complete separation gives U1=9 or 0, hence r=+1 or -1.
        self.assertEqual((higher["statistic"], higher["effect_size"]["value"]), (9.0, 1.0))
        self.assertEqual((lower["statistic"], lower["effect_size"]["value"]), (0.0, -1.0))
        self.assertEqual(higher["direction"], "first > second")
        self.assertEqual(lower["direction"], "first < second")
        # H=7.2, N=9, k=3: epsilon-squared=(7.2-3+1)/(9-3).
        self.assertAlmostEqual(multi["statistic"], 7.2, places=12)
        self.assertAlmostEqual(multi["effect_size"]["value"], 5.2 / 6.0, places=12)

    def test_unavailable_and_nonparametric_dependency_are_honest(self):
        with mock.patch.object(stats_core, "HAVE_SCIPY", False), \
             mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal("unavailable")), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("unavailable")):
            result = stats_core.two_group_compare([1, 2, 3], [4, 5, 7])
        self.assertEqual(result["status"], "unavailable")
        self.assertIsNone(result["p"])
        self.assertIn("not interpreted", result["reason"])
        self.assertIsNone(result["effect_size"]["type"])
        self.assertIsNone(result["effect_size"]["value"])
        self.assertIn("unavailable", result["effect_size"]["reason"])
        self.assertIsNotNone(result["mean_difference"])

        with mock.patch.object(stats_core, "HAVE_SCIPY", False), \
             mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal("rejects")), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("rejects")):
            two = stats_core.two_group_compare([1, 2, 3], [4, 5, 7])
            multi = stats_core.multi_group_compare([[1, 2, 3], [2, 3, 4], [8, 9, 10]])
            tukey = stats_core.posthoc_tests([[1, 2], [2, 3], [8, 9]], ["A", "B", "C"], "tukey")
        self.assertIn("Mann-Whitney U requires SciPy", two["reason"])
        self.assertIn("Kruskal-Wallis requires SciPy", multi["reason"])
        self.assertIsNone(two["effect_size"]["type"])
        self.assertIsNone(multi["effect_size"]["type"])
        self.assertIsNone(multi["effect_size"]["value"])
        self.assertEqual(tukey["status"], "unavailable")

    def test_unavailable_main_test_blocks_all_posthoc_p_values(self):
        data = {"columns": {"outcome": [1, 2, 3, 4, 5, 6, 7, 8, 9],
                            "group": ["A", "A", "A", "B", "B", "B", "C", "C", "C"]}}
        with mock.patch.object(stats_core, "HAVE_SCIPY", False), \
             mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal("unavailable")), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("unavailable")), \
             mock.patch.object(stats_core, "_two_sample_t", side_effect=AssertionError("posthoc must not run")) as pairwise:
            result = stats_core.independent_analysis(data, "outcome", "group", posthoc="holm")
        pairwise.assert_not_called()
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["posthoc"]["status"], "unavailable")
        self.assertEqual(result["posthoc"]["results"], [])
        self.assertIn("main test is unavailable", result["posthoc"]["reason"])
        self.assertNotIn("p", result["posthoc"])
        self.assertIsNone(result["effect_size"]["value"])

    def test_kruskal_posthoc_uses_adjusted_pairwise_mann_whitney(self):
        groups = [[1, 2, 3], [4, 5, 6], [7, 8, 9]]
        names = ["A", "B", "C"]
        fake_scipy = mock.Mock()
        with mock.patch.object(stats_core, "HAVE_SCIPY", True), \
             mock.patch.object(stats_core, "st", fake_scipy):
            fake_scipy.mannwhitneyu.side_effect = [(3.0, 0.01), (4.0, 0.02), (5.0, 0.03)]
            holm = stats_core.posthoc_tests(groups, names, "holm", main_test="Kruskal-Wallis")
            fake_scipy.mannwhitneyu.side_effect = [(3.0, 0.01), (4.0, 0.02), (5.0, 0.03)]
            bonferroni = stats_core.posthoc_tests(groups, names, "bonferroni", main_test="Kruskal-Wallis")
            tukey = stats_core.posthoc_tests(groups, names, "tukey", main_test="Kruskal-Wallis")
        self.assertEqual([item["test"] for item in holm["results"]], ["Mann-Whitney U"] * 3)
        self.assertEqual([item["adjusted_p"] for item in holm["results"]], [0.03, 0.04, 0.04])
        self.assertEqual([item["adjusted_p"] for item in bonferroni["results"]], [0.03, 0.06, 0.09])
        self.assertEqual([item["effect_size"]["type"] for item in holm["results"]],
                         ["rank-biserial correlation"] * 3)
        for item, expected in zip(holm["results"], [-1.0 / 3.0, -1.0 / 9.0, 1.0 / 9.0]):
            self.assertAlmostEqual(item["effect_size"]["value"], expected, places=12)
        self.assertTrue(all(item["effect_size"]["ci"] is None for item in holm["results"]))
        self.assertTrue(all("U1" in item["effect_size"]["method"] for item in holm["results"]))
        self.assertEqual(tukey["status"], "unavailable")
        self.assertIn("not applicable after Kruskal-Wallis", tukey["reason"])
        fake_scipy.tukey_hsd.assert_not_called()

    def test_welch_anova_tukey_is_not_applicable(self):
        data = {"columns": {"outcome": [1, 2, 4, 2, 3, 5, 8, 9, 12],
                            "group": ["A", "A", "A", "B", "B", "B", "C", "C", "C"]}}
        fake_scipy = mock.Mock()
        fake_scipy.f.sf.return_value = 0.5
        with mock.patch.object(stats_core, "HAVE_SCIPY", True), \
             mock.patch.object(stats_core, "st", fake_scipy), \
             mock.patch.object(stats_core, "shapiro_test", side_effect=lambda values: self.normal()), \
             mock.patch.object(stats_core, "levene_test", return_value=self.variance_state("rejects")):
            result = stats_core.multi_group_compare([data["columns"]["outcome"][i:i + 3] for i in range(0, 9, 3)])
            result["posthoc"] = stats_core.posthoc_tests(
                [data["columns"]["outcome"][i:i + 3] for i in range(0, 9, 3)],
                ["A", "B", "C"], "tukey", main_test=result)
        self.assertEqual(result["test"], "Welch ANOVA")
        self.assertEqual(result["posthoc"]["status"], "unavailable")
        self.assertEqual(result["posthoc"]["results"], [])
        self.assertIn("not applicable after Welch ANOVA", result["posthoc"]["reason"])
        self.assertIn("Games-Howell is not implemented", result["posthoc"]["reason"])
        fake_scipy.tukey_hsd.assert_not_called()

    def test_holm_and_bonferroni_known_adjustments(self):
        groups = [[1, 2], [2, 4], [10, 12]]
        holm = stats_core.posthoc_tests(groups, ["A", "B", "C"], "holm")
        bonferroni = stats_core.posthoc_tests(groups, ["A", "B", "C"], "bonferroni")
        self.assertAlmostEqual(holm["results"][0]["adjusted_p"], 0.34988559277094, places=12)
        self.assertAlmostEqual(holm["results"][1]["adjusted_p"], 0.08957249956400433, places=12)
        self.assertAlmostEqual(bonferroni["results"][1]["adjusted_p"], 0.09496668993283989, places=12)


class SqliteRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.output = self.root / "output"; self.work = self.root / "work"
        self.data = self.root / "small.db"
        connection = sqlite3.connect(self.data)
        connection.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY AUTOINCREMENT, outcome REAL, \"group\" TEXT)")
        connection.executemany("INSERT INTO measurements(outcome, \"group\") VALUES (?, ?)", [
            (1, "control"), (2, "control"), (3, "control"),
            (4, "treatment"), (5, "treatment"), (7, "treatment"),
            (None, "control"), (9, None)])
        connection.commit(); connection.close()
        self.case = self.root / "case.json"
        self.case.write_text(json.dumps({"case_id": "sqlite-e2e", "output_contract": {
            "required": ["case_id", "status", "pipeline", "statistics", "figures", "report"]}}), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args, expected=0):
        completed = subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                                   text=True, encoding="utf-8", capture_output=True)
        self.assertEqual(completed.returncode, expected, completed.stdout + completed.stderr)
        return completed

    def run_db(self, work=None, output=None, command="run", *extra, expected=0):
        return self.run_cli(command, "--case", self.case, "--data", self.data,
                            "--work", work or self.work, "--output", output or self.output,
                            *extra, expected=expected)

    def test_sqlite_five_stage_snapshot_resume_query_and_finalize(self):
        self.run_db(None, None, "run", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        snapshot = self.work / "raw_snapshot" / "small.db"
        self.assertEqual(hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                         hashlib.sha256(self.data.read_bytes()).hexdigest())
        aligned = json.loads((self.work / "aligned.json").read_text(encoding="utf-8"))
        self.assertEqual(aligned["meta"]["table"], "measurements")
        self.assertEqual(aligned["meta"]["snapshot"], str(snapshot.resolve()))
        stats = json.loads((self.work / "stats.json").read_text(encoding="utf-8"))
        inference = stats["inference"]
        self.assertEqual((inference["n_input"], inference["n_complete"], inference["n_excluded"]), (8, 6, 2))
        self.assertEqual([item["n"] for item in inference["group_descriptives"]], [3, 3])
        self.assertIsNone(inference["posthoc"])
        self.assertEqual(len(stats["inferential_tests"]), 1)
        report = (self.output / "report.md").read_text(encoding="utf-8")
        self.assertIn("Independent-group inference", report)
        self.assertIn("Excluded rows", report)
        with Image.open(self.output / "analysis_figure.png") as image:
            image.verify()
        self.assertTrue((self.output / "analysis_figure.pdf").read_bytes().startswith(b"%PDF-"))
        for name in ("import", "clean", "stats", "visualize", "report"):
            checkpoint = json.loads((self.work / "checkpoints" / f"{name}.json").read_text(encoding="utf-8"))
            self.assertEqual(checkpoint["status"], "complete")
        resumed = self.run_db(None, None, "resume", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        self.assertEqual(resumed.stdout.count("resume: skip"), 5, resumed.stdout)

        # Same DB bytes but a different extraction must never be mistaken for identical input.
        query = 'SELECT outcome, "group" FROM measurements'
        changed = self.run_db(None, None, "resume", "--query", query,
                              "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        self.assertIn("resume: rerun stats", changed.stdout)
        import_checkpoint = json.loads((self.work / "checkpoints" / "import.json").read_text(encoding="utf-8"))
        data_input = next(item for item in import_checkpoint["inputs"] if item["path"] == str(self.data.resolve()))
        self.assertEqual(data_input["options"]["query"], query)
        self.assertIsNone(data_input["options"]["table"])

        result_path = self.output / "result.json"
        finalized = self.run_cli("finalize", "--case", self.case, "--draft", self.work / "result_draft.json",
                                 "--output", result_path)
        result = json.loads(finalized.stdout)
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["analysis_request"]["outcome"], "outcome")
        self.assertTrue(result["finalization"]["reread_verified"])

    def test_execute_sqlite_finalizes_with_aligned_report_figure_and_stats(self):
        self.run_db(None, None, "execute", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        result_path = self.output / "result.json"
        self.assertTrue(result_path.is_file(), "execute must run and finalize in one invocation")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "success")
        stats = json.loads((self.work / "stats.json").read_text(encoding="utf-8"))
        spec = json.loads((self.work / "figure_spec.json").read_text(encoding="utf-8"))
        inference = stats["inference"]
        self.assertEqual(result["statistics"], stats)
        self.assertEqual(spec["n_plotted"], inference["n_complete"])
        self.assertEqual(spec["complete_case_n"], inference["n_complete"])
        self.assertEqual(spec["groups"], [{"name": item["name"], "n": item["n"]}
                                          for item in inference["group_descriptives"]])
        report = (self.output / "report.md").read_text(encoding="utf-8")
        self.assertIn(f"Joint complete-case policy: {inference['n_complete']} retained and {inference['n_excluded']} excluded", report)
        self.assertIn(spec["caption"], report)

    def test_execute_failure_overwrites_stale_success_with_partial(self):
        self.run_db(None, None, "execute", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        result_path = self.output / "result.json"
        self.assertEqual(json.loads(result_path.read_text(encoding="utf-8"))["status"], "success")
        connection = sqlite3.connect(self.data)
        connection.execute("DROP TABLE measurements")
        connection.execute("CREATE TABLE measurements (id INTEGER PRIMARY KEY, \"group\" TEXT)")
        connection.executemany("INSERT INTO measurements(id, \"group\") VALUES (?, ?)", [(1, "A"), (2, "B")])
        connection.commit(); connection.close()
        failed = self.run_db(None, None, "execute", "--outcome", "outcome", "--group", "group",
                             "--posthoc", "none", expected=1)
        self.assertIn("outcome/group column not found", failed.stdout)
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(result["status"], "partial")
        self.assertIn("pipeline execute failed", result["status_reason"])

    def test_resume_rebinds_changed_outcome_to_stats_figure_and_report(self):
        self.run_db(None, None, "run", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        changed = self.run_db(None, None, "resume", "--outcome", "id", "--group", "group", "--posthoc", "none")
        self.assertEqual(changed.stdout.count("resume: skip"), 2, changed.stdout)
        self.assertIn("resume: skip import", changed.stdout)
        self.assertIn("resume: skip clean", changed.stdout)
        for stage in ("stats", "visualize", "report"):
            self.assertIn(f"resume: rerun {stage}", changed.stdout)
            checkpoint = json.loads((self.work / "checkpoints" / f"{stage}.json").read_text(encoding="utf-8"))
            options = next(item["options"] for item in checkpoint["inputs"] if "options" in item and "outcome" in item["options"])
            self.assertEqual(options["outcome"], "id")
        self.run_cli("finalize", "--case", self.case, "--draft", self.work / "result_draft.json",
                     "--output", self.output / "result.json")

    def test_resume_output_directory_change_does_not_reuse_old_artifacts(self):
        self.run_db(None, None, "run", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        alternate = self.root / "alternate_output"
        resumed = self.run_db(None, alternate, "resume", "--outcome", "outcome", "--group", "group", "--posthoc", "none")
        self.assertEqual(resumed.stdout.count("resume: skip"), 3, resumed.stdout)
        self.assertIn("resume: rerun visualize", resumed.stdout)
        self.assertIn("resume: rerun report", resumed.stdout)
        self.assertTrue((alternate / "analysis_figure.png").is_file())
        self.assertTrue((alternate / "report.md").is_file())
        result_path = alternate / "result.json"
        self.run_cli("finalize", "--case", self.case, "--draft", self.work / "result_draft.json", "--output", result_path)
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(Path(result["report"]["path"]), (alternate / "report.md").resolve())
        self.assertEqual({Path(item["path"]) for item in result["figures"]},
                         {(alternate / "analysis_figure.png").resolve(), (alternate / "analysis_figure.pdf").resolve()})

    def test_missing_column_and_unpaired_arguments_fail(self):
        missing = self.run_db(self.root / "missing_work", self.root / "missing_output", "run",
                              "--outcome", "absent", "--group", "group", expected=1)
        self.assertIn("outcome/group column not found", missing.stdout)
        checkpoint = json.loads((self.root / "missing_work" / "checkpoints" / "stats.json").read_text(encoding="utf-8"))
        self.assertEqual(checkpoint["status"], "failed")
        unpaired = self.run_db(self.root / "unpaired_work", self.root / "unpaired_output", "run",
                               "--outcome", "outcome", expected=1)
        self.assertIn("must be supplied together", unpaired.stdout)

    def test_non_readonly_query_and_paired_design_fail(self):
        rejected = self.run_db(self.root / "query_work", self.root / "query_output", "run",
                               "--query", "DELETE FROM measurements", expected=1)
        self.assertIn("read-only SELECT/WITH", rejected.stdout)
        cte_write = self.run_db(self.root / "cte_work", self.root / "cte_output", "run",
                                "--query", "WITH doomed AS (SELECT 1) DELETE FROM measurements", expected=1)
        self.assertIn("read-only SQLite query failed", cte_write.stdout)
        paired = self.run_db(self.root / "paired_work", self.root / "paired_output", "run",
                             "--outcome", "outcome", "--group", "group", "--paired", expected=1)
        self.assertIn("paired/repeated-measures", paired.stdout)

    def test_finalize_requires_complete_explicit_inference(self):
        self.run_db(None, None, "run", "--outcome", "outcome", "--group", "group")
        draft_path = self.work / "result_draft.json"
        draft = json.loads(draft_path.read_text(encoding="utf-8"))
        draft["statistics"]["inference"] = None
        draft_path.write_text(json.dumps(draft), encoding="utf-8")
        completed = self.run_cli("finalize", "--case", self.case, "--draft", draft_path,
                                 "--output", self.output / "result.json", expected=1)
        self.assertIn("requires statistics.inference", json.loads(completed.stdout)["status_reason"])


if __name__ == "__main__":
    unittest.main()
