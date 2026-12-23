#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Independent-group statistics for the multistep pipeline.

The distribution functions and comparison formulas are adapted from the tested
``statistics-skill/scripts/stats.py`` in this workspace.  SciPy is optional:
Shapiro/Levene and non-parametric tests require it, while t/F calculations and
confidence intervals retain the reference implementation's stdlib fallback.
No paired or repeated-measures estimator is provided.
"""

from __future__ import annotations

import math

try:
    import scipy.stats as st
    HAVE_SCIPY = True
except Exception:
    st = None
    HAVE_SCIPY = False


MISSING = {"", "-", ".", "na", "n/a", "nan", "null", "none", "nil", "missing",
           "未检出", "未检测", "低于检出限", "nd", "nq"}


def is_missing(value):
    return value is None or str(value).strip().lower() in MISSING


def to_float(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        return number if math.isfinite(number) else None
    if is_missing(value):
        return None
    try:
        number = float(str(value).strip().replace(",", ""))
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def mean(values):
    return sum(values) / len(values) if values else None


def variance(values):
    if len(values) < 2:
        return None
    center = mean(values)
    return sum((value - center) ** 2 for value in values) / (len(values) - 1)


def sd(values):
    value = variance(values)
    return math.sqrt(value) if value is not None else None


def shapiro_test(values):
    if HAVE_SCIPY and 3 <= len(values) <= 5000:
        try:
            statistic, p_value = st.shapiro(values)
            statistic, p_value = float(statistic), float(p_value)
            if math.isfinite(statistic) and math.isfinite(p_value):
                status = "supports" if p_value >= 0.05 else "rejects"
                return {"method": "Shapiro-Wilk", "statistic": statistic,
                        "W": statistic, "p": p_value, "status": status,
                        "conclusion": "normality not rejected" if status == "supports" else "normality rejected"}
        except Exception as exc:
            return {"method": "Shapiro-Wilk(unavailable)", "statistic": None, "W": None,
                    "p": None, "status": "unavailable", "conclusion": "cannot assess",
                    "reason": "SciPy Shapiro-Wilk failed: " + str(exc)}
    return {"method": "Shapiro-Wilk(unavailable)", "statistic": None, "W": None,
            "p": None, "status": "unavailable", "conclusion": "cannot assess",
            "reason": "SciPy unavailable or sample size outside 3..5000; unavailable is not evidence of normality or non-normality"}


def levene_test(groups):
    if HAVE_SCIPY and len(groups) >= 2:
        try:
            statistic, p_value = st.levene(*groups, center="median")
            statistic, p_value = float(statistic), float(p_value)
            if math.isfinite(statistic) and math.isfinite(p_value):
                status = "supports" if p_value >= 0.05 else "rejects"
                return {"method": "Levene(median)", "statistic": statistic,
                        "p": p_value, "status": status,
                        "conclusion": "equal variances not rejected" if status == "supports" else "equal variances rejected"}
        except Exception as exc:
            return {"method": "Levene(unavailable)", "statistic": None, "p": None,
                    "status": "unavailable", "conclusion": "cannot assess",
                    "reason": "SciPy Levene failed: " + str(exc)}
    return {"method": "Levene(unavailable)", "statistic": None, "p": None,
            "status": "unavailable", "conclusion": "cannot assess",
            "reason": "SciPy unavailable; equal variances are not assumed"}


# ---- Reference distribution routines (stdlib fallbacks) ----

def _norm_cdf(value):
    # Abramowitz-Stegun approximation, retained from the reference helper.
    t = 1.0 / (1.0 + 0.2316419 * abs(value))
    density = 0.3989422804014327 * math.exp(-value * value / 2.0)
    probability = 1.0 - density * t * (0.319381530 + t * (-0.356563782 + t * (
        1.781477937 + t * (-1.821255978 + t * 1.330274429))))
    return probability if value >= 0 else 1.0 - probability


def _betacf(a, b, x):
    max_iterations, epsilon, fpmin = 10000, 3e-14, 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < fpmin:
        d = fpmin
    d = 1.0 / d
    h = d
    for m in range(1, max_iterations + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < fpmin:
            d = fpmin
        c = 1.0 + aa / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < epsilon:
            break
    return h


def _betai(a, b, x):
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    log_beta = (math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                + a * math.log(x) + b * math.log(1.0 - x))
    beta_term = math.exp(log_beta)
    if x < (a + 1.0) / (a + b + 2.0):
        return beta_term * _betacf(a, b, x) / a
    return 1.0 - beta_term * _betacf(b, a, 1.0 - x) / b


def _t_cdf(value, df):
    if df <= 0:
        return _norm_cdf(value)
    x = df / (df + value * value)
    beta = _betai(df / 2.0, 0.5, x)
    return 0.5 * beta if value <= 0 else 1.0 - 0.5 * beta


def _t_critical(df, level=0.95):
    if df <= 0 or not 0 < level < 1:
        raise ValueError("invalid df or confidence level")
    probability = 1.0 - (1.0 - level) / 2.0
    if HAVE_SCIPY:
        return float(st.t.ppf(probability, df))
    low, high = 0.0, 1.0
    while _t_cdf(high, df) < probability:
        high *= 2.0
        if high > 1e12:
            raise ArithmeticError("t quantile did not converge")
    for _ in range(120):
        middle = (low + high) / 2.0
        if _t_cdf(middle, df) < probability:
            low = middle
        else:
            high = middle
    return (low + high) / 2.0


def _t_pvalue(statistic, df):
    if df is None or df <= 0 or not math.isfinite(statistic):
        return None
    return _betai(df / 2.0, 0.5, df / (df + statistic * statistic))


def _f_pvalue(statistic, df1, df2):
    if df1 <= 0 or df2 <= 0 or statistic < 0:
        return None
    if statistic == 0:
        return 1.0
    return _betai(df2 / 2.0, df1 / 2.0, df2 / (df2 + df1 * statistic))


def mean_ci(values, level=0.95):
    if len(values) < 2 or not 0 < level < 1:
        return None
    standard_deviation = sd(values)
    if standard_deviation is None:
        return None
    critical = _t_critical(len(values) - 1, level)
    half_width = critical * standard_deviation / math.sqrt(len(values))
    return [mean(values) - half_width, mean(values) + half_width]


def cohens_d(first, second):
    n1, n2 = len(first), len(second)
    if n1 < 2 or n2 < 2:
        return None
    pooled_variance = ((n1 - 1) * variance(first) + (n2 - 1) * variance(second)) / (n1 + n2 - 2)
    if pooled_variance <= 0:
        return None
    return (mean(first) - mean(second)) / math.sqrt(pooled_variance)


def hedges_g(first, second):
    effect = cohens_d(first, second)
    if effect is None:
        return None
    return effect * (1.0 - 3.0 / (4.0 * (len(first) + len(second)) - 9.0))


def effect_ci(first, second, effect):
    if effect is None:
        return None
    n1, n2 = len(first), len(second)
    standard_error = math.sqrt((n1 + n2) / (n1 * n2) + effect ** 2 / (2.0 * (n1 + n2)))
    return [effect - 1.96 * standard_error, effect + 1.96 * standard_error]


def welch_df(first, second):
    n1, n2 = len(first), len(second)
    if n1 < 2 or n2 < 2:
        return None
    v1, v2 = variance(first) / n1, variance(second) / n2
    denominator = v1 ** 2 / (n1 - 1) + v2 ** 2 / (n2 - 1)
    return (v1 + v2) ** 2 / denominator if denominator else None


def _two_sample_t(first, second, equal_variance):
    n1, n2 = len(first), len(second)
    if n1 < 2 or n2 < 2:
        return {"test": "unavailable", "status": "unavailable", "statistic": None,
                "df": None, "p": None, "reason": "each group needs at least two observations"}
    if equal_variance:
        pooled = ((n1 - 1) * variance(first) + (n2 - 1) * variance(second)) / (n1 + n2 - 2)
        if pooled <= 0:
            return {"test": "unavailable", "status": "unavailable", "statistic": None,
                    "df": None, "p": None, "reason": "Student t requires positive pooled variance"}
        standard_error = math.sqrt(pooled * (1.0 / n1 + 1.0 / n2))
        df = n1 + n2 - 2
        name = "Student's t"
    else:
        standard_error_squared = variance(first) / n1 + variance(second) / n2
        if standard_error_squared <= 0:
            return {"test": "unavailable", "status": "unavailable", "statistic": None,
                    "df": None, "p": None, "reason": "Welch t requires positive variance"}
        standard_error = math.sqrt(standard_error_squared)
        df = welch_df(first, second)
        name = "Welch's t"
    statistic = (mean(first) - mean(second)) / standard_error
    if HAVE_SCIPY:
        statistic, p_value = st.ttest_ind(first, second, equal_var=equal_variance)
        statistic, p_value = float(statistic), float(p_value)
    else:
        p_value = _t_pvalue(statistic, df)
    if p_value is None or not math.isfinite(statistic) or not math.isfinite(p_value):
        return {"test": "unavailable", "status": "unavailable", "statistic": None,
                "df": df, "p": None, "reason": "non-finite t result"}
    return {"test": name, "status": "success", "statistic": statistic, "df": df,
            "p": p_value, "p_method": "scipy.stats.ttest_ind" if HAVE_SCIPY else "regularized incomplete beta, two-sided"}


def two_group_compare(first, second, level=0.95):
    normality = [shapiro_test(first), shapiro_test(second)]
    variance_check = levene_test([first, second])
    result = {"design": "independent", "assumption_normality": normality,
              "assumption_variance_homogeneity": variance_check}
    statuses = {item["status"] for item in normality}
    if "unavailable" in statuses:
        result.update({"test": "unavailable", "status": "unavailable", "statistic": None,
                       "df": None, "p": None,
                       "reason": "normality unavailable; it is not interpreted as normal or non-normal, so no automatic test was selected"})
    elif statuses == {"supports"}:
        equal_variance = variance_check["status"] == "supports"
        result.update(_two_sample_t(first, second, equal_variance))
        if variance_check["status"] == "unavailable":
            result["method_note"] = "variance homogeneity unavailable; Welch t used without assuming equal variances"
    elif HAVE_SCIPY:
        try:
            statistic, p_value = st.mannwhitneyu(first, second, alternative="two-sided")
            statistic, p_value = float(statistic), float(p_value)
            if not math.isfinite(statistic) or not math.isfinite(p_value):
                raise ValueError("non-finite Mann-Whitney result")
            result.update({"test": "Mann-Whitney U", "status": "success",
                           "statistic": statistic, "df": None, "p": p_value,
                           "p_method": "scipy.stats.mannwhitneyu, two-sided"})
        except Exception as exc:
            result.update({"test": "unavailable", "status": "unavailable", "statistic": None,
                           "df": None, "p": None, "reason": "Mann-Whitney failed: " + str(exc)})
    else:
        result.update({"test": "unavailable", "status": "unavailable", "statistic": None,
                       "df": None, "p": None,
                       "reason": "non-normality rejected, but Mann-Whitney U requires SciPy"})

    if result["status"] == "success" and result["test"] in {"Student's t", "Welch's t"}:
        effect = hedges_g(first, second)
        result["effect_size"] = {"type": "Hedges' g", "value": effect,
                                 "ci": effect_ci(first, second, effect),
                                 "ci_method": f"normal approximation, {level:.0%}" if effect is not None else None}
    elif result["status"] == "success" and result["test"] == "Mann-Whitney U":
        denominator = len(first) * len(second)
        effect = 2.0 * result["statistic"] / denominator - 1.0 if denominator else None
        result["effect_size"] = {"type": "rank-biserial correlation", "value": effect,
                                 "ci": None, "ci_method": None,
                                 "ci_note": "confidence interval not implemented for rank-biserial correlation",
                                 "method": "2 * SciPy U1 / (n1 * n2) - 1; positive means first > second"}
        if effect is None:
            result["effect_size"]["reason"] = "rank-biserial correlation requires non-empty groups"
    else:
        result["effect_size"] = {"type": None, "value": None, "ci": None, "ci_method": None,
                                 "reason": "no effect-size type is assigned because the selected test is unavailable: "
                                           + result.get("reason", "unknown reason")}
    result["mean_difference"] = mean(first) - mean(second)
    if result["effect_size"]["type"] == "rank-biserial correlation" and result["effect_size"]["value"] is not None:
        effect = result["effect_size"]["value"]
        result["direction"] = "first > second" if effect > 0 else ("first < second" if effect < 0 else "first = second")
    else:
        result["direction"] = "first > second" if mean(first) > mean(second) else ("first < second" if mean(first) < mean(second) else "first = second")
    return result


def welch_anova(groups):
    k = len(groups)
    unavailable = {"test": "Welch ANOVA", "status": "unavailable", "statistic": None,
                   "df": None, "p": None}
    if k < 2 or any(len(group) < 2 for group in groups):
        return {**unavailable, "reason": "each group needs at least two observations"}
    variances = [variance(group) for group in groups]
    if any(value is None or value <= 0 for value in variances):
        return {**unavailable, "reason": "Welch ANOVA requires positive within-group variances"}
    weights = [len(group) / value for group, value in zip(groups, variances)]
    weight_sum = sum(weights)
    weighted_mean = sum(weight * mean(group) for weight, group in zip(weights, groups)) / weight_sum
    between = sum(weight * (mean(group) - weighted_mean) ** 2 for weight, group in zip(weights, groups)) / (k - 1)
    correction = sum((1.0 - weight / weight_sum) ** 2 / (len(group) - 1)
                     for weight, group in zip(weights, groups))
    if correction <= 0:
        return {**unavailable, "reason": "zero Welch correction denominator"}
    statistic = between / (1.0 + 2.0 * (k - 2) * correction / (k * k - 1.0))
    df = [k - 1.0, (k * k - 1.0) / (3.0 * correction)]
    p_value = float(st.f.sf(statistic, *df)) if HAVE_SCIPY else _f_pvalue(statistic, *df)
    return {"test": "Welch ANOVA", "status": "success", "statistic": statistic,
            "df": df, "p": p_value,
            "p_method": "scipy.stats.f.sf" if HAVE_SCIPY else "regularized incomplete beta, upper tail"}


def one_way_anova(groups):
    k = len(groups)
    n = sum(len(group) for group in groups)
    if k < 2 or n <= k or any(len(group) < 1 for group in groups):
        return {"test": "one-way ANOVA", "status": "unavailable", "statistic": None,
                "df": None, "p": None, "reason": "ANOVA needs at least two groups and residual df > 0"}
    grand = mean([value for group in groups for value in group])
    ss_between = sum(len(group) * (mean(group) - grand) ** 2 for group in groups)
    ss_within = sum(sum((value - mean(group)) ** 2 for value in group) for group in groups)
    df = [k - 1, n - k]
    if ss_within <= 0:
        return {"test": "one-way ANOVA", "status": "unavailable", "statistic": None,
                "df": df, "p": None, "reason": "ANOVA requires positive within-group sum of squares"}
    statistic = (ss_between / df[0]) / (ss_within / df[1])
    if HAVE_SCIPY:
        statistic, p_value = st.f_oneway(*groups)
        statistic, p_value = float(statistic), float(p_value)
    else:
        p_value = _f_pvalue(statistic, *df)
    if not math.isfinite(statistic) or not math.isfinite(p_value):
        return {"test": "one-way ANOVA", "status": "unavailable", "statistic": None,
                "df": df, "p": None, "reason": "non-finite ANOVA result"}
    return {"test": "one-way ANOVA", "status": "success", "statistic": statistic,
            "df": df, "p": p_value,
            "p_method": "scipy.stats.f_oneway" if HAVE_SCIPY else "regularized incomplete beta, upper tail"}


def multi_group_compare(groups, level=0.95):
    normality = [shapiro_test(group) for group in groups]
    variance_check = levene_test(groups)
    result = {"design": "independent", "assumption_normality": normality,
              "assumption_variance_homogeneity": variance_check}
    statuses = {item["status"] for item in normality}
    if "unavailable" in statuses:
        result.update({"test": "unavailable", "status": "unavailable", "statistic": None,
                       "df": None, "p": None,
                       "reason": "normality unavailable; no automatic omnibus test was selected"})
    elif statuses == {"supports"}:
        if variance_check["status"] == "supports":
            result.update(one_way_anova(groups))
        else:
            result.update(welch_anova(groups))
            if variance_check["status"] == "unavailable":
                result["method_note"] = "variance homogeneity unavailable; Welch ANOVA used without assuming equal variances"
    elif HAVE_SCIPY:
        try:
            statistic, p_value = st.kruskal(*groups)
            statistic, p_value = float(statistic), float(p_value)
            if not math.isfinite(statistic) or not math.isfinite(p_value):
                raise ValueError("non-finite Kruskal-Wallis result")
            result.update({"test": "Kruskal-Wallis", "status": "success",
                           "statistic": statistic, "df": len(groups) - 1,
                           "p": p_value, "p_method": "scipy.stats.kruskal"})
        except Exception as exc:
            result.update({"test": "unavailable", "status": "unavailable", "statistic": None,
                           "df": None, "p": None, "reason": "Kruskal-Wallis failed: " + str(exc)})
    else:
        result.update({"test": "unavailable", "status": "unavailable", "statistic": None,
                       "df": None, "p": None,
                       "reason": "non-normality rejected, but Kruskal-Wallis requires SciPy"})

    if result["status"] == "success" and result["test"] in {"one-way ANOVA", "Welch ANOVA"}:
        all_values = [value for group in groups for value in group]
        grand = mean(all_values)
        ss_between = sum(len(group) * (mean(group) - grand) ** 2 for group in groups)
        ss_total = sum((value - grand) ** 2 for value in all_values)
        eta_squared = ss_between / ss_total if ss_total else None
        result["effect_size"] = {"type": "eta-squared", "value": eta_squared}
        if eta_squared is None:
            result["effect_size"]["reason"] = "eta-squared is undefined when total sum of squares is zero"
    elif result["status"] == "success" and result["test"] == "Kruskal-Wallis":
        k = len(groups)
        denominator = sum(len(group) for group in groups) - k
        epsilon = (result["statistic"] - k + 1.0) / denominator if denominator > 0 else None
        result["effect_size"] = {"type": "epsilon-squared", "value": epsilon,
                                 "method": "(H - k + 1) / (N - k)"}
        if epsilon is None:
            result["effect_size"]["reason"] = "epsilon-squared requires N > k"
    else:
        result["effect_size"] = {"type": None, "value": None,
                                 "reason": "no effect-size type is assigned because the selected test is unavailable: "
                                           + result.get("reason", "unknown reason")}
    return result


def _adjust_pairwise(results, method):
    available = [(index, item["p"]) for index, item in enumerate(results) if item.get("p") is not None]
    count = len(available)
    if method == "bonferroni":
        for index, p_value in available:
            results[index]["adjusted_p"] = min(1.0, p_value * count)
    elif method == "holm":
        running = 0.0
        for rank, (index, p_value) in enumerate(sorted(available, key=lambda item: item[1])):
            adjusted = min(1.0, (count - rank) * p_value)
            running = max(running, adjusted)
            results[index]["adjusted_p"] = running
    for item in results:
        if item.get("p") is None:
            item["adjusted_p"] = None
            item["status"] = "unavailable"
    return results


def posthoc_tests(groups, names, method="holm", level=0.95, main_test="one-way ANOVA"):
    if method == "none" or len(groups) < 3:
        return None
    if method not in {"holm", "bonferroni", "tukey"}:
        raise ValueError("posthoc must be none, holm, bonferroni, or tukey")
    method_label = "Tukey HSD" if method == "tukey" else method
    if isinstance(main_test, dict):
        main_name = main_test.get("test")
        main_status = main_test.get("status", "success")
        main_reason = main_test.get("reason")
    else:
        main_name = main_test
        main_status = "unavailable" if main_test == "unavailable" else "success"
        main_reason = None
    if main_status == "unavailable" or main_name == "unavailable":
        return {"method": method_label, "status": "unavailable", "results": [],
                "reason": "posthoc comparisons were not run because the main test is unavailable"
                          + (": " + str(main_reason) if main_reason else "")}
    if main_name not in {"one-way ANOVA", "Welch ANOVA", "Kruskal-Wallis"}:
        return {"method": method_label, "status": "unavailable", "results": [],
                "reason": "posthoc test family cannot be selected for main test: " + str(main_name)}

    if method == "tukey":
        if main_name == "Kruskal-Wallis":
            return {"method": "Tukey HSD", "status": "unavailable", "results": [],
                    "reason": "Tukey HSD is not applicable after Kruskal-Wallis; use Holm/Bonferroni-adjusted pairwise Mann-Whitney U tests"}
        if main_name == "Welch ANOVA":
            return {"method": "Tukey HSD", "status": "unavailable", "results": [],
                    "reason": "Tukey HSD is not applicable after Welch ANOVA; Games-Howell is not implemented, so this is not a Games-Howell result"}
        if HAVE_SCIPY and hasattr(st, "tukey_hsd"):
            try:
                comparison = st.tukey_hsd(*groups)
                intervals = comparison.confidence_interval(confidence_level=level)
                pairwise = []
                for i in range(len(groups)):
                    for j in range(i + 1, len(groups)):
                        pairwise.append({"group1": names[i], "group2": names[j],
                                         "mean_difference": float(comparison.statistic[i, j]),
                                         "p": float(comparison.pvalue[i, j]),
                                         "adjusted_p": float(comparison.pvalue[i, j]),
                                         "ci": [float(intervals.low[i, j]), float(intervals.high[i, j])]})
                return {"method": "Tukey HSD", "status": "success", "level": level,
                        "implementation": "scipy.stats.tukey_hsd", "results": pairwise}
            except Exception as exc:
                return {"method": "Tukey HSD", "status": "unavailable", "results": [],
                        "reason": "SciPy Tukey HSD failed: " + str(exc)}
        return {"method": "Tukey HSD", "status": "unavailable", "results": [],
                "reason": "Tukey HSD requires a SciPy version providing scipy.stats.tukey_hsd"}

    if main_name == "Kruskal-Wallis" and not HAVE_SCIPY:
        return {"method": method, "status": "unavailable", "results": [],
                "reason": "pairwise Mann-Whitney U posthoc comparisons require SciPy"}
    pairwise = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            first, second = groups[i], groups[j]
            if main_name == "Kruskal-Wallis":
                item = {"group1": names[i], "group2": names[j], "test": "Mann-Whitney U",
                        "n": [len(first), len(second)], "status": "success",
                        "mean_difference": mean(first) - mean(second)}
                try:
                    statistic, p_value = st.mannwhitneyu(first, second, alternative="two-sided")
                    statistic, p_value = float(statistic), float(p_value)
                    if not math.isfinite(statistic) or not math.isfinite(p_value):
                        raise ValueError("non-finite Mann-Whitney result")
                    effect = 2.0 * statistic / (len(first) * len(second)) - 1.0
                    item.update({"statistic": statistic, "df": None, "p": p_value,
                                 "effect_size": {
                                     "type": "rank-biserial correlation", "value": effect,
                                     "ci": None, "ci_method": None,
                                     "ci_note": "confidence interval not implemented for rank-biserial correlation",
                                     "method": "2 * SciPy U1 / (n1 * n2) - 1; positive means first > second"}})
                except Exception as exc:
                    item.update({"status": "unavailable", "statistic": None, "df": None,
                                 "p": None, "reason": "Mann-Whitney failed: " + str(exc),
                                 "effect_size": {"type": None, "value": None, "ci": None,
                                                 "reason": "pairwise Mann-Whitney U is unavailable"}})
            else:
                item = {"group1": names[i], "group2": names[j], "test": "Welch's t",
                        "n": [len(first), len(second)], "status": "success"}
                comparison = _two_sample_t(first, second, equal_variance=False)
                if comparison["status"] != "success":
                    item.update({"status": "unavailable", "statistic": None, "df": None,
                                 "p": None, "reason": comparison.get("reason"),
                                 "effect_size": {"type": None, "value": None, "ci": None,
                                                 "reason": "pairwise Welch t is unavailable"}})
                else:
                    effect = hedges_g(first, second)
                    item.update({"mean_difference": mean(first) - mean(second),
                                 "statistic": comparison["statistic"], "df": comparison["df"],
                                 "p": comparison["p"],
                                 "effect_size": {"type": "Hedges' g", "value": effect,
                                                 "ci": effect_ci(first, second, effect),
                                                 "ci_method": f"normal approximation, {level:.0%}" if effect is not None else None}})
            pairwise.append(item)
    _adjust_pairwise(pairwise, method)
    pairwise_name = "Mann-Whitney U" if main_name == "Kruskal-Wallis" else "Welch t"
    return {"method": method, "status": "success" if any(item.get("p") is not None for item in pairwise) else "unavailable",
            "pairwise_test": f"unadjusted pairwise {pairwise_name}; Holm/Bonferroni adjustment across available p-values",
            "n_adjusted": sum(item.get("p") is not None for item in pairwise), "results": pairwise}


def independent_analysis(data, outcome, group, posthoc="holm", level=0.95):
    """Joint complete-case independent two-/multi-group analysis."""
    columns = data.get("columns", {})
    missing_columns = [name for name in (outcome, group) if name not in columns]
    if missing_columns:
        raise ValueError("outcome/group column not found: " + ", ".join(missing_columns))
    if outcome == group:
        raise ValueError("outcome and group must be different columns")
    outcomes, group_values = columns[outcome], columns[group]
    if len(outcomes) != len(group_values):
        raise ValueError("outcome and group columns must have equal lengths")
    grouped, names, excluded = {}, [], []
    for index, (raw_group, raw_outcome) in enumerate(zip(group_values, outcomes)):
        value = to_float(raw_outcome)
        reasons = []
        if is_missing(raw_group):
            reasons.append("missing group")
        if value is None:
            reasons.append("missing, non-finite, or unparseable outcome")
        if reasons:
            excluded.append({"row_index": index, "group": raw_group, "outcome": raw_outcome,
                             "reason": "; ".join(reasons)})
            continue
        if raw_group not in grouped:
            grouped[raw_group] = []
            names.append(raw_group)
        grouped[raw_group].append(value)
    if len(names) < 2:
        raise ValueError("independent comparison needs at least two observed groups after joint complete-case filtering")
    groups = [grouped[name] for name in names]
    descriptions = []
    for name, values in zip(names, groups):
        descriptions.append({"name": name, "n": len(values), "mean": mean(values),
                             "sd_sample": sd(values), "mean_ci": mean_ci(values, level),
                             "ci_level": level, "ci_method": "two-sided Student t inverse CDF"})
    if len(groups) == 2:
        result = two_group_compare(groups[0], groups[1], level)
    else:
        result = multi_group_compare(groups, level)
    result.update({"outcome": outcome, "group": group, "group_names": names,
                   "group_descriptives": descriptions, "n_input": len(outcomes),
                   "n_complete": sum(len(values) for values in groups),
                   "n_excluded": len(excluded), "excluded_rows": excluded,
                   "missing_policy": "joint complete-case on original outcome/group rows; excluded rows are not shifted or paired",
                   "scipy_available": HAVE_SCIPY})
    result["posthoc"] = posthoc_tests(groups, names, posthoc, level, main_test=result)
    return result
