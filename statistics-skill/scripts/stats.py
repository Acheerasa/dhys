#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""statistical-analysis 的确定性统计助手。

用 SciPy（scipy.stats）做正态性/方差齐性检验；SciPy 不可用时明确标
unavailable。t/F/卡方尾概率由不完全 beta 与 regularized gamma Q 计算。
相关按原始行联合 complete-case，配对必须校验 pair_id；不静默错位或删行。

子命令：
  read-db      <db> --table T | --query SQL   -> 读 SQLite 为 data.json
  read-table   <csv|json>                     -> 读表为 data.json
  describe     data.json                       -> 逐列描述统计
  compare      data.json --outcome C --group G [--paired --pair-id ID]
  posthoc      data.json --outcome C --group G [--method holm|bonferroni|tukey]
  correlate    data.json --x C1 --y C2 [--method pearson|spearman]
  categorical  data.json --col1 A --col2 B    -> 卡方/Fisher + Cramér's V
  chart        data.json (--outcome C --group G | --x C1 --y C2) --output chart.png
  run          SOURCE [--outcome C --group G] --draft result_draft.json
  execute      SOURCE [--outcome C --group G] --draft result_draft.json --case case.json --output result.json
  finalize     --case case.json --draft result_draft.json --output result.json

诊断命令不会自动写 /app/output/result.json；run 只写草稿，execute = run + finalize。

data.json 结构：{"columns": {col: [..]}, "meta": {source, n_rows}}
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import platform
import random
import sqlite3
import sys
from pathlib import Path

try:
    import scipy.stats as st
    import numpy as np
    _HAVE_SCIPY = True
except Exception:
    st = None
    np = None
    _HAVE_SCIPY = False


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


# Numeric sentinels require a data dictionary; do not globally discard 9999/-999.
MISSING = {"", "-", ".", "na", "n/a", "nan", "null", "none", "nil", "missing",
           "未检出", "未检测", "低于检出限", "nd", "nq"}


def is_missing(v):
    if v is None:
        return True
    return str(v).strip().lower() in MISSING


def to_float(v):
    """Return a finite float or None (missing, non-finite, or unparseable)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        value = float(v)
        return value if math.isfinite(value) else None
    s = str(v).strip().replace(",", "")
    if s.lower() in MISSING:
        return None
    try:
        value = float(s)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def numeric_series(values):
    return [value for v in values for value in [to_float(v)] if value is not None]


def mean(xs):
    return sum(xs) / len(xs) if xs else None


def variance(xs):
    if len(xs) < 2:
        return None
    m = mean(xs)
    return sum((x - m) ** 2 for x in xs) / (len(xs) - 1)


def sd(xs):
    v = variance(xs)
    return math.sqrt(v) if v is not None else None


def quantile(xs, q):
    s = sorted(xs)
    if not s:
        return None
    idx = q * (len(s) - 1)
    lo, hi = int(math.floor(idx)), int(math.ceil(idx))
    if lo == hi:
        return s[lo]
    return s[lo] + (s[hi] - s[lo]) * (idx - lo)


def skewness(xs):
    """Adjusted Fisher-Pearson sample skewness, equivalent to SciPy bias=False."""
    n = len(xs)
    if n < 3:
        return None
    m = mean(xs)
    m2 = sum((x - m) ** 2 for x in xs) / n
    m3 = sum((x - m) ** 3 for x in xs) / n
    if m2 <= 0:
        return None
    g1 = m3 / (m2 ** 1.5)
    return math.sqrt(n * (n - 1)) / (n - 2) * g1


def kurtosis(xs):
    """Bias-corrected excess kurtosis, equivalent to SciPy fisher=True,bias=False."""
    n = len(xs)
    if n < 4:
        return None
    m = mean(xs)
    m2 = sum((x - m) ** 2 for x in xs) / n
    m4 = sum((x - m) ** 4 for x in xs) / n
    if m2 <= 0:
        return None
    g2 = m4 / (m2 ** 2) - 3.0
    return (n - 1.0) / ((n - 2.0) * (n - 3.0)) * ((n + 1.0) * g2 + 6.0)


def describe_column(values):
    nums = numeric_series(values)
    n = len(values)
    missing = sum(1 for v in values if is_missing(v))
    nonmissing = n - missing
    res = {
        "n": n,
        "n_numeric": len(nums),
        "n_valid": len(nums) if nums else nonmissing,
        "missing": missing,
        "missing_rate": round(missing / n, 4) if n else 0,
        "unparseable_or_nonfinite": nonmissing - len(nums) if nums else 0,
        "inferred_type": "numeric" if nums and len(nums) == nonmissing else ("mixed" if nums else "categorical"),
        "statistic_basis": "n is input rows; numeric summaries use finite numeric values only",
    }
    if nums:
        res.update({
            "mean": round(mean(nums), 6),
            "sd": round(sd(nums), 6) if sd(nums) is not None else None,
            "median": round(quantile(nums, 0.5), 6),
            "q1": round(quantile(nums, 0.25), 6),
            "q3": round(quantile(nums, 0.75), 6),
            "iqr": round(quantile(nums, 0.75) - quantile(nums, 0.25), 6),
            "min": round(min(nums), 6),
            "max": round(max(nums), 6),
            "skewness": round(skewness(nums), 6) if skewness(nums) is not None else None,
            "kurtosis": round(kurtosis(nums), 6) if kurtosis(nums) is not None else None,
            "sd_method": "sample SD, denominator n-1",
            "quantile_method": "linear interpolation, NumPy/SciPy type-7 convention",
            "skewness_method": "adjusted Fisher-Pearson, SciPy bias=False equivalent",
            "kurtosis_method": "bias-corrected excess kurtosis, SciPy fisher=True,bias=False equivalent",
        })
    return res


# ---------------- hypothesis tests (scipy, with stdlib fallback) ----------------

def shapiro_test(xs):
    if _HAVE_SCIPY and 3 <= len(xs) <= 5000:
        try:
            W, p = st.shapiro(xs)
            W, p = float(W), float(p)
            if math.isfinite(W) and math.isfinite(p):
                status = "supports" if p >= 0.05 else "rejects"
                return {"method": "Shapiro-Wilk", "W": W, "p": p, "status": status,
                        "conclusion": "不拒绝正态" if status == "supports" else "拒绝正态(非正态)"}
        except Exception:
            pass
    reason = "scipy unavailable or sample size outside 3..5000 or degenerate data"
    return {"method": "Shapiro-Wilk(unavailable)", "W": None, "p": None,
            "status": "unavailable", "conclusion": "无法检验", "method_note": reason}


def levene_test(groups):
    if _HAVE_SCIPY and len(groups) >= 2:
        try:
            stat, p = st.levene(*groups, center="median")
            stat, p = float(stat), float(p)
            if math.isfinite(stat) and math.isfinite(p):
                status = "supports" if p >= 0.05 else "rejects"
                return {"method": "Levene(median)", "stat": stat, "p": p, "status": status,
                        "conclusion": "方差齐" if status == "supports" else "方差不齐"}
        except Exception:
            pass
    return {"method": "Levene(unavailable)", "stat": None, "p": None,
            "status": "unavailable", "conclusion": "无法检验"}


def cohens_d(x1, x2):
    n1, n2 = len(x1), len(x2)
    if n1 < 2 or n2 < 2:
        return None
    s1, s2 = variance(x1), variance(x2)
    sp = math.sqrt(((n1 - 1) * s1 + (n2 - 1) * s2) / (n1 + n2 - 2))
    if sp == 0:
        return None
    return (mean(x1) - mean(x2)) / sp


def hedges_g(x1, x2):
    d = cohens_d(x1, x2)
    if d is None:
        return None
    n1, n2 = len(x1), len(x2)
    return d * (1 - 3 / (4 * (n1 + n2) - 9))


def d_ci(x1, x2, d=None, level=0.95):
    if d is None:
        d = cohens_d(x1, x2)
    if d is None:
        return None
    n1, n2 = len(x1), len(x2)
    se = math.sqrt((n1 + n2) / (n1 * n2) + d ** 2 / (2 * (n1 + n2)))
    z = 1.96 if level == 0.95 else 1.645
    return [d - z * se, d + z * se]


def mean_ci(xs, level=0.95):
    n = len(xs)
    if n < 2 or not 0 < level < 1:
        return None
    m, s = mean(xs), sd(xs)
    if s is None:
        return None
    t = _t_critical(n - 1, level)
    se = s / math.sqrt(n)
    return [m - t * se, m + t * se]


def _t_critical(df, level=0.95):
    """Two-sided t critical value by inverse CDF, never nearest-df lookup."""
    if df <= 0 or not 0 < level < 1:
        raise ValueError("invalid df or confidence level")
    probability = 1.0 - (1.0 - level) / 2.0
    if _HAVE_SCIPY:
        return float(st.t.ppf(probability, df))
    lo, hi = 0.0, 1.0
    while _t_cdf(hi, df) < probability:
        hi *= 2.0
        if hi > 1e12:
            raise ArithmeticError("t quantile did not converge")
    for _ in range(120):
        mid = (lo + hi) / 2.0
        if _t_cdf(mid, df) < probability:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _norm_cdf(z):
    """标准正态 CDF（Abramowitz-Stegun erf 近似）。"""
    t = 1.0 / (1.0 + 0.2316419 * abs(z))
    d = 0.3989422804014327 * math.exp(-z * z / 2.0)
    p = 1.0 - d * t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
    return p if z >= 0 else 1.0 - p


def _betacf(a, b, x):
    MAXIT, EPS, FPMIN = 10000, 3e-14, 1e-300
    qab = a + b; qap = a + 1.0; qam = a - 1.0
    c = 1.0; d = 1.0 - qab * x / qap
    if abs(d) < FPMIN: d = FPMIN
    d = 1.0 / d; h = d
    for m in range(1, MAXIT + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN: d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN: c = FPMIN
        d = 1.0 / d; h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < FPMIN: d = FPMIN
        c = 1.0 + aa / c
        if abs(c) < FPMIN: c = FPMIN
        d = 1.0 / d; dele = d * c; h *= dele
        if abs(dele - 1.0) < EPS: break
    return h


def _betai(a, b, x):
    """正则化不完全 beta 函数 I_x(a,b)。"""
    if x <= 0.0: return 0.0
    if x >= 1.0: return 1.0
    lnb = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    bt = math.exp(lnb)
    if x < (a + 1.0) / (a + b + 2.0):
        return bt * _betacf(a, b, x) / a
    return 1.0 - bt * _betacf(b, a, 1.0 - x) / b


def _t_cdf(t, df):
    if df <= 0:
        return _norm_cdf(t)
    x = df / (df + t * t)
    ib = _betai(df / 2.0, 0.5, x)
    return 0.5 * ib if t <= 0 else 1.0 - 0.5 * ib


def _t_pvalue(t, df):
    if df <= 0 or not math.isfinite(t):
        return None
    # Two-sided t tail directly from beta avoids 1-CDF cancellation.
    return _betai(df / 2.0, 0.5, df / (df + t * t))


def _regularized_gamma_q(a, x):
    """Regularized upper incomplete gamma Q(a,x), standard-library only."""
    if a <= 0 or x < 0:
        return None
    if x == 0:
        return 1.0
    eps, fpmin, maxit = 3e-14, 1e-300, 10000
    gln = math.lgamma(a)
    if x < a + 1.0:
        # Series for P(a,x); subtract from one in its accurate lower-tail region.
        ap, total, delta = a, 1.0 / a, 1.0 / a
        for _ in range(maxit):
            ap += 1.0
            delta *= x / ap
            total += delta
            if abs(delta) <= abs(total) * eps:
                p = total * math.exp(-x + a * math.log(x) - gln)
                return min(1.0, max(0.0, 1.0 - p))
        raise ArithmeticError("regularized gamma series did not converge")
    # Continued fraction for Q(a,x), accurate in the upper tail.
    b, c = x + 1.0 - a, 1.0 / fpmin
    d = 1.0 / b
    h = d
    for i in range(1, maxit + 1):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < fpmin:
            d = fpmin
        c = b + an / c
        if abs(c) < fpmin:
            c = fpmin
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) <= eps:
            q = math.exp(-x + a * math.log(x) - gln) * h
            return min(1.0, max(0.0, q))
    raise ArithmeticError("regularized gamma continued fraction did not converge")


def _chisq_pvalue(chi2, df):
    """Chi-square upper-tail p = Q(df/2, chi2/2), not a normal approximation."""
    if df <= 0:
        return None
    if chi2 < 0:
        return None
    return _regularized_gamma_q(df / 2.0, chi2 / 2.0)


def _f_pvalue(F, df1, df2):
    """F upper-tail p = I_{df2/(df2+df1*F)}(df2/2, df1/2)."""
    if df1 <= 0 or df2 <= 0 or F < 0:
        return None
    if F == 0:
        return 1.0
    x = df2 / (df2 + df1 * F)
    return _betai(df2 / 2.0, df1 / 2.0, x)


def _mannwhitney_pvalue(U, n1, n2):
    """Mann-Whitney U 双侧 p 值（正态近似，含连续性校正）。"""
    mu = n1 * n2 / 2.0
    sd = math.sqrt(n1 * n2 * (n1 + n2 + 1) / 12.0)
    if sd == 0:
        return 1.0
    z = (U - mu) / sd
    return 2.0 * (1.0 - _norm_cdf(abs(z)))


def _mann_whitney_u(x1, x2):
    """纯标准库 Mann-Whitney U（并列取平均秩），返回 (U, n1, n2)。"""
    combined = [(float(v), 0) for v in x1] + [(float(v), 1) for v in x2]
    combined.sort(key=lambda p: p[0])
    n = len(combined)
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and combined[j + 1][0] == combined[i][0]:
            j += 1
        avg = (i + j) / 2.0 + 1.0  # 1-based 平均秩
        for k in range(i, j + 1):
            ranks[k] = avg
        i = j + 1
    n1 = len(x1)
    r1 = sum(ranks[k] for k in range(n) if combined[k][1] == 0)
    U1 = r1 - n1 * (n1 + 1) / 2.0
    U2 = n1 * (n - n1) - U1
    return min(U1, U2), n1, n - n1


def _mann_whitney_u1(x1, x2):
    """U for the first sample, preserving direction (average ranks for ties)."""
    combined = [(float(v), 0) for v in x1] + [(float(v), 1) for v in x2]
    combined.sort(key=lambda p: p[0])
    ranks = _rank_avg([p[0] for p in combined])
    n1 = len(x1)
    r1 = sum(rank for rank, pair in zip(ranks, combined) if pair[1] == 0)
    return r1 - n1 * (n1 + 1) / 2.0


def rank_biserial(x1, x2, u1=None):
    """Directional rank-biserial correlation: 2*U1/(n1*n2)-1."""
    if not x1 or not x2:
        return None
    if u1 is None:
        u1 = _mann_whitney_u1(x1, x2)
    return 2.0 * float(u1) / (len(x1) * len(x2)) - 1.0


def matched_rank_biserial(differences):
    """Matched-pairs rank-biserial correlation from signed ranks of nonzero differences."""
    nonzero = [d for d in differences if d != 0]
    if not nonzero:
        return None
    ranks = _rank_avg([abs(d) for d in nonzero])
    w_plus = sum(r for r, d in zip(ranks, nonzero) if d > 0)
    w_minus = sum(r for r, d in zip(ranks, nonzero) if d < 0)
    total = w_plus + w_minus
    return (w_plus - w_minus) / total if total else None


BOOTSTRAP_SEED = 20250308
BOOTSTRAP_REPLICATES = 1000


def _bootstrap_ci(statistic, groups, level=0.95, paired=False):
    """Reproducible percentile bootstrap; resamples groups, or indices for pairs."""
    if not 0 < level < 1 or not groups or any(len(g) == 0 for g in groups):
        return None, 0
    rng = random.Random(BOOTSTRAP_SEED)
    estimates = []
    for _ in range(BOOTSTRAP_REPLICATES):
        if paired:
            indices = [rng.randrange(len(groups[0])) for _ in groups[0]]
            sampled = [[g[i] for i in indices] for g in groups]
        else:
            sampled = [[g[rng.randrange(len(g))] for _ in g] for g in groups]
        try:
            value = statistic(*sampled)
            if value is not None and math.isfinite(value):
                estimates.append(float(value))
        except (ArithmeticError, ValueError, ZeroDivisionError):
            continue
    if not estimates:
        return None, 0
    alpha = (1.0 - level) / 2.0
    return [quantile(estimates, alpha), quantile(estimates, 1.0 - alpha)], len(estimates)


def _rounded_ci(ci):
    return [round(v, 4) for v in ci] if ci is not None else None


def _effect_magnitude(value):
    if value is None:
        return None
    a = max(0.0, value)
    return "negligible" if a < 0.01 else ("small" if a < 0.06 else ("medium" if a < 0.14 else "large"))


def magnitude_d(d):
    a = abs(d)
    return "negligible" if a < 0.2 else ("small" if a < 0.5 else ("medium" if a < 0.8 else "large"))


def magnitude_rank_biserial(value):
    a = abs(value)
    return "negligible" if a < 0.1 else ("small" if a < 0.3 else ("medium" if a < 0.5 else "large"))


def _group_summary(group):
    return {"n": len(group), "mean": mean(group), "sd": sd(group),
            "median": quantile(group, 0.5), "q1": quantile(group, 0.25),
            "q3": quantile(group, 0.75), "mean_ci": mean_ci(group)}


def two_group_compare(x1, x2, paired=False):
    """Compare two groups; effect size and CI always match the selected design/test."""
    out = {"n": [len(x1), len(x2)], "design": "paired" if paired else "independent",
           "group_descriptives": [_group_summary(x1), _group_summary(x2)]}
    n1, n2 = len(x1), len(x2)
    if paired:
        if n1 != n2:
            raise ValueError("paired comparison requires equal, pair_id-validated lengths")
        if n1 < 2:
            out.update({"test": "unavailable", "p": None, "status": "unavailable",
                        "reason": "at least two complete pairs required"})
            return out
        diffs = [a - b for a, b in zip(x1, x2)]
        sh = shapiro_test(diffs)
        out["assumption_normality"] = sh
        if sh["status"] == "unavailable":
            out.update({"test": "unavailable", "p": None, "status": "unavailable",
                        "reason": "normality of paired differences unavailable; no non-normal conclusion inferred"})
        elif sd(diffs) == 0:
            out.update({"test": "unavailable", "p": None, "status": "unavailable",
                        "reason": "zero variance of paired differences"})
        elif sh["status"] == "supports" and _HAVE_SCIPY:
            t, p = st.ttest_rel(x1, x2)
            out.update({"test": "paired t", "statistic": float(t), "df": n1 - 1,
                        "p": float(p), "status": "success",
                        "method_explanation": "paired observations; Shapiro-Wilk was applied to within-pair differences"})
        elif sh["status"] == "rejects" and _HAVE_SCIPY:
            try:
                w, p = st.wilcoxon(x1, x2)
                out.update({"test": "Wilcoxon signed-rank", "statistic": float(w), "p": float(p),
                            "status": "success",
                            "method_explanation": "paired observations; within-pair differences rejected normality"})
            except Exception as exc:
                out.update({"test": "unavailable", "p": None, "status": "unavailable", "reason": str(exc)})
        if out.get("p") is not None and not math.isfinite(out["p"]):
            out.update({"test": "unavailable", "statistic": None, "p": None,
                        "status": "unavailable", "reason": "non-finite test result"})
        d = mean(diffs) / sd(diffs) if sd(diffs) not in (None, 0) else None
        if out.get("test") == "Wilcoxon signed-rank":
            effect = matched_rank_biserial(diffs)
            ci, used = _bootstrap_ci(
                lambda a, b: matched_rank_biserial([u - v for u, v in zip(a, b)]),
                [x1, x2], paired=True)
            out["effect_size"] = {
                "type": "matched-pairs rank-biserial correlation", "value": round(effect, 4) if effect is not None else None,
                "cohens_dz": round(d, 4) if d is not None else None,
                "ci": _rounded_ci(ci), "ci_method": "percentile bootstrap over pairs; seed=20250308",
                "ci_replicates": used, "magnitude": magnitude_rank_biserial(effect) if effect is not None else None,
                "direction": "positive means A-B differences tend to be positive"}
        else:
            se = math.sqrt(1.0 / n1 + d * d / (2.0 * (n1 - 1))) if d is not None and n1 > 1 else None
            ci = [d - 1.96 * se, d + 1.96 * se] if se is not None else None
            out["effect_size"] = {"type": "Cohen's dz", "value": round(d, 4) if d is not None else None,
                                  "ci": _rounded_ci(ci), "ci_method": "normal approximation for Cohen's dz",
                                  "magnitude": magnitude_d(d) if d is not None else None}
        out["mean_difference"] = mean(diffs)
        out["mean_difference_ci"] = mean_ci(diffs)
        out["confidence_intervals"] = [
            {"estimate": "mean paired difference A-B", "value": mean(diffs),
             "ci": mean_ci(diffs), "level": 0.95, "method": "Student t inverse CDF"},
            {"estimate": out["effect_size"]["type"], "value": out["effect_size"]["value"],
             "ci": out["effect_size"]["ci"], "level": 0.95, "method": out["effect_size"]["ci_method"]}]
        out["direction"] = "A > B" if mean(diffs) > 0 else ("A < B" if mean(diffs) < 0 else "A = B")
        return out

    sh1, sh2 = shapiro_test(x1), shapiro_test(x2)
    lev = levene_test([x1, x2])
    out["assumption_normality"] = [sh1, sh2]
    out["assumption_variance_homogeneity"] = lev
    statuses = {sh1["status"], sh2["status"]}
    if "unavailable" in statuses:
        out.update({"test": "unavailable", "p": None, "status": "unavailable",
                    "reason": "normality unavailable; not interpreted as non-normal"})
    elif statuses == {"supports"} and _HAVE_SCIPY:
        equal_var = lev["status"] == "supports"
        t, p = st.ttest_ind(x1, x2, equal_var=equal_var)
        df = n1 + n2 - 2 if equal_var else _welch_df(x1, x2)
        out.update({"test": "Student's t" if equal_var else "Welch's t",
                    "statistic": float(t), "df": df, "p": float(p), "status": "success",
                    "method_explanation": "independent groups; both normality checks passed; " +
                                          ("equal variances supported" if equal_var else "equal variances not assumed")})
        if lev["status"] == "unavailable":
            out["method_note"] = "variance homogeneity unavailable; Welch test used without assuming equal variances"
    elif "rejects" in statuses and _HAVE_SCIPY:
        try:
            u, p = st.mannwhitneyu(x1, x2, alternative="two-sided")
            out.update({"test": "Mann-Whitney U", "statistic": float(u), "p": float(p), "status": "success",
                        "method_explanation": "independent groups; at least one normality check rejected; rank-based comparison"})
        except Exception as exc:
            out.update({"test": "unavailable", "p": None, "status": "unavailable", "reason": str(exc)})
    if out.get("test") is None:
        out.update({"test": "unavailable", "p": None, "status": "unavailable",
                    "reason": "no valid test branch; SciPy and assumption results are required"})
    if out.get("p") is not None and not math.isfinite(out["p"]):
        out.update({"test": "unavailable", "statistic": None, "p": None,
                    "status": "unavailable", "reason": "non-finite test result"})

    if out.get("test") == "Mann-Whitney U":
        effect = rank_biserial(x1, x2, out["statistic"])
        ci, used = _bootstrap_ci(rank_biserial, [x1, x2])
        out["effect_size"] = {
            "type": "rank-biserial correlation", "value": round(effect, 4),
            "ci": _rounded_ci(ci), "ci_method": "percentile bootstrap within groups; seed=20250308",
            "ci_replicates": used, "magnitude": magnitude_rank_biserial(effect),
            "definition": "2*U1/(n1*n2)-1; positive means values in A tend to exceed B"}
    else:
        d = cohens_d(x1, x2)
        g = hedges_g(x1, x2)
        estimate = g if g is not None else d
        ci = d_ci(x1, x2, d=estimate) if estimate is not None else None
        out["effect_size"] = {
            "type": "Hedges' g" if g is not None else "Cohen's d",
            "value": round(g, 4) if g is not None else (round(d, 4) if d is not None else None),
            "cohens_d": round(d, 4) if d is not None else None,
            "ci": _rounded_ci(ci),
            "ci_method": "normal approximation for the reported Hedges' g" if g is not None else "normal approximation for Cohen's d",
            "magnitude": magnitude_d(estimate) if estimate is not None else None}
        if out.get("test") == "unavailable":
            out["effect_size"]["note"] = "descriptive standardized mean difference only; no inferential test was available"
    cis = [mean_ci(x1), mean_ci(x2)]
    out["mean_ci"] = [{"mean": round(mean(group), 4), "ci": _rounded_ci(ci),
                       "level": 0.95, "method": "Student t inverse CDF"}
                      for group, ci in zip((x1, x2), cis)]
    mean_difference = mean(x1) - mean(x2)
    difference_ci = None
    if out.get("test") == "Student's t":
        sp = math.sqrt(((n1 - 1) * variance(x1) + (n2 - 1) * variance(x2)) / (n1 + n2 - 2))
        se = sp * math.sqrt(1.0 / n1 + 1.0 / n2)
        critical = _t_critical(n1 + n2 - 2)
        difference_ci = [mean_difference - critical * se, mean_difference + critical * se]
    elif out.get("test") == "Welch's t":
        se = math.sqrt(variance(x1) / n1 + variance(x2) / n2)
        critical = _t_critical(out["df"])
        difference_ci = [mean_difference - critical * se, mean_difference + critical * se]
    out["mean_difference"] = mean_difference
    out["mean_difference_ci"] = difference_ci
    out["confidence_intervals"] = [
        {"estimate": "mean difference A-B", "value": mean_difference, "ci": difference_ci,
         "level": 0.95, "method": "Student/Welch t interval when applicable; otherwise not a rank-test interval"},
        {"estimate": out["effect_size"]["type"], "value": out["effect_size"]["value"],
         "ci": out["effect_size"]["ci"], "level": 0.95, "method": out["effect_size"]["ci_method"]}]
    effect_value = out["effect_size"]["value"]
    if out.get("test") == "Mann-Whitney U" and effect_value is not None:
        out["direction"] = "A > B" if effect_value > 0 else ("A < B" if effect_value < 0 else "A = B")
    else:
        out["direction"] = "A > B" if mean_difference > 0 else ("A < B" if mean_difference < 0 else "A = B")
    return out


def _welch_df(x1, x2):
    n1, n2 = len(x1), len(x2)
    s1, s2 = variance(x1), variance(x2)
    num = (s1 / n1 + s2 / n2) ** 2
    den = (s1 / n1) ** 2 / (n1 - 1) + (s2 / n2) ** 2 / (n2 - 1)
    return num / den if den else None


def _kruskal_h(groups):
    """纯标准库 Kruskal-Wallis H（并列取平均秩，含 tie 校正）。"""
    allv = [(float(v), gi) for gi, g in enumerate(groups) for v in g]
    allv.sort(key=lambda p: p[0])
    n = len(allv)
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and allv[j + 1][0] == allv[i][0]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[k] = avg
        i = j + 1
    R = [0.0] * len(groups)
    ni = [0] * len(groups)
    for k in range(n):
        gi = allv[k][1]
        R[gi] += ranks[k]
        ni[gi] += 1
    H_uncorr = 12.0 / (n * (n + 1)) * sum(R[g] ** 2 / ni[g] for g in range(len(groups))) - 3.0 * (n + 1)
    tie_corr = 1.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and allv[j + 1][0] == allv[i][0]:
            j += 1
        t = j - i + 1
        if t > 1:
            tie_corr -= (t ** 3 - t) / (n ** 3 - n)
        i = j + 1
    return H_uncorr / tie_corr if tie_corr > 0 else H_uncorr


def kruskal_epsilon_squared(*groups):
    """Kruskal-Wallis epsilon-squared: (H-k+1)/(N-k), not ANOVA eta-squared."""
    groups = list(groups)
    k, n = len(groups), sum(len(g) for g in groups)
    if k < 2 or n <= k or any(not g for g in groups):
        return None
    return (_kruskal_h(groups) - k + 1.0) / (n - k)


def anova_eta_squared(*groups):
    allv = [v for g in groups for v in g]
    if not allv:
        return None
    grand = mean(allv)
    ss_between = sum(len(g) * (mean(g) - grand) ** 2 for g in groups)
    ss_total = sum((v - grand) ** 2 for v in allv)
    return ss_between / ss_total if ss_total else None


def welch_anova(groups):
    """Welch heteroscedastic one-way ANOVA with df1 and df2."""
    k = len(groups)
    if k < 2 or any(len(g) < 2 for g in groups):
        return {"test": "Welch ANOVA", "status": "unavailable", "p": None,
                "reason": "each group needs at least two observations"}
    variances = [variance(g) for g in groups]
    if any(v is None or v <= 0 for v in variances):
        return {"test": "Welch ANOVA", "status": "unavailable", "p": None,
                "reason": "Welch ANOVA requires positive within-group variances"}
    weights = [len(g) / v for g, v in zip(groups, variances)]
    sw = sum(weights)
    weighted_mean = sum(w * mean(g) for w, g in zip(weights, groups)) / sw
    between = sum(w * (mean(g) - weighted_mean) ** 2 for w, g in zip(weights, groups)) / (k - 1)
    correction = sum((1.0 - w / sw) ** 2 / (len(g) - 1) for w, g in zip(weights, groups))
    if correction <= 0:
        return {"test": "Welch ANOVA", "status": "unavailable", "p": None,
                "reason": "zero Welch correction denominator"}
    F = between / (1.0 + 2.0 * (k - 2) * correction / (k * k - 1.0))
    df1 = k - 1.0
    df2 = (k * k - 1.0) / (3.0 * correction)
    p = float(st.f.sf(F, df1, df2)) if _HAVE_SCIPY else _f_pvalue(F, df1, df2)
    return {"test": "Welch ANOVA", "statistic": F, "df": [df1, df2], "p": p,
            "method": "Welch heteroscedastic ANOVA"}


def multi_group_compare(groups):
    if len(groups) < 3:
        raise ValueError("multi_group_compare requires at least three groups")
    out = {"design": "independent", "n": [len(g) for g in groups],
           "group_descriptives": [_group_summary(g) for g in groups]}
    sh = [shapiro_test(g) for g in groups]
    lev = levene_test(groups)
    out["assumption_normality"] = sh
    out["assumption_variance_homogeneity"] = lev
    statuses = {s["status"] for s in sh}
    k = len(groups)
    if "unavailable" in statuses:
        out.update({"test": "unavailable", "p": None, "status": "unavailable",
                    "reason": "normality unavailable; not interpreted as non-normal"})
    elif statuses == {"supports"} and lev["status"] == "supports" and _HAVE_SCIPY:
        F, p = st.f_oneway(*groups)
        out.update({"test": "one-way ANOVA", "statistic": float(F),
                    "df": [k - 1, sum(len(g) for g in groups) - k], "p": float(p), "status": "success",
                    "method_explanation": "independent groups; normality and variance homogeneity supported"})
    elif statuses == {"supports"}:
        out.update(welch_anova(groups))
        if out.get("p") is not None:
            out["status"] = "success"
            out["method_explanation"] = "independent groups; normality supported; equal variances not assumed"
        if lev["status"] == "unavailable":
            out["method_note"] = "variance homogeneity unavailable; Welch ANOVA used without assuming equal variances"
    elif _HAVE_SCIPY:
        try:
            H, p = st.kruskal(*groups)
            out.update({"test": "Kruskal-Wallis", "statistic": float(H), "df": k - 1, "p": float(p),
                        "status": "success", "method_explanation": "independent groups; at least one normality check rejected; rank-based omnibus comparison"})
        except Exception as exc:
            out.update({"test": "unavailable", "p": None, "status": "unavailable", "reason": str(exc)})
    if out.get("test") is None:
        out.update({"test": "unavailable", "p": None, "status": "unavailable",
                    "reason": "no valid test branch; SciPy and assumption results are required"})
    if out.get("p") is not None and not math.isfinite(out["p"]):
        out.update({"test": "unavailable", "statistic": None, "p": None,
                    "status": "unavailable", "reason": "non-finite test result"})

    if out.get("test") == "Kruskal-Wallis":
        effect = kruskal_epsilon_squared(*groups)
        ci, used = _bootstrap_ci(kruskal_epsilon_squared, groups)
        out["effect_size"] = {
            "type": "epsilon-squared", "value": round(effect, 4) if effect is not None else None,
            "ci": _rounded_ci(ci), "ci_method": "percentile bootstrap within groups; seed=20250308",
            "ci_replicates": used, "magnitude": _effect_magnitude(effect),
            "definition": "(H-k+1)/(N-k); not ANOVA eta-squared"}
    else:
        effect = anova_eta_squared(*groups)
        ci, used = _bootstrap_ci(anova_eta_squared, groups)
        out["effect_size"] = {
            "type": "eta-squared", "value": round(effect, 4) if effect is not None else None,
            "ci": _rounded_ci(ci), "ci_method": "percentile bootstrap within groups; seed=20250308",
            "ci_replicates": used, "magnitude": _effect_magnitude(effect)}
        if out.get("test") == "unavailable":
            out["effect_size"]["note"] = "descriptive variance decomposition only; no inferential test was available"
    out["confidence_intervals"] = [{"estimate": out["effect_size"]["type"],
                                    "value": out["effect_size"]["value"], "ci": out["effect_size"]["ci"],
                                    "level": 0.95, "method": out["effect_size"]["ci_method"]}]
    return out


def _category_key(value):
    return (type(value).__name__, str(value))


def categorical_test(a, b):
    if len(a) != len(b):
        raise ValueError("categorical columns must have the same number of rows")
    pairs = [(x, y) for x, y in zip(a, b) if not is_missing(x) and not is_missing(y)]
    row_categories = sorted({x for x, _ in pairs}, key=_category_key)
    col_categories = sorted({y for _, y in pairs}, key=_category_key)
    ridx = {c: i for i, c in enumerate(row_categories)}
    cidx = {c: i for i, c in enumerate(col_categories)}
    table = [[0] * len(col_categories) for _ in range(len(row_categories))]
    for x, y in pairs:
        table[ridx[x]][cidx[y]] += 1
    n = sum(sum(row) for row in table)
    r, c = len(row_categories), len(col_categories)
    out = {"row_categories": row_categories, "col_categories": col_categories,
           "contingency": table, "n_input": len(a), "n_complete": n,
           "n_excluded": len(a) - n}
    if n == 0 or r < 2 or c < 2:
        out.update({"test": "unavailable", "status": "unavailable", "p": None,
                    "reason": "need at least a 2x2 observed table",
                    "effect_size": {"type": "Cramér's V", "value": None, "magnitude": None}})
        return out
    row_sums = [sum(row) for row in table]
    col_sums = [sum(table[i][j] for i in range(r)) for j in range(c)]
    chi2 = 0.0
    expected = [[row_sums[i] * col_sums[j] / n for j in range(c)] for i in range(r)]
    for i in range(r):
        for j in range(c):
            e = expected[i][j]
            if e > 0:
                chi2 += (table[i][j] - e) ** 2 / e
    df = (r - 1) * (c - 1)
    if _HAVE_SCIPY:
        chi2_scipy, p, dof, expected_scipy = st.chi2_contingency(table, correction=False)
        chi2, df = float(chi2_scipy), int(dof)
        expected = expected_scipy
    else:
        p = _chisq_pvalue(chi2, df)
    out.update({"test": "Pearson chi-square", "statistic": chi2, "df": df, "p": float(p),
                "pearson_chi2": chi2, "pearson_p": float(p),
                "min_expected": min(min(row) for row in expected),
                "p_method": "scipy chi2_contingency" if _HAVE_SCIPY else "regularized gamma Q upper tail"})
    if out["min_expected"] < 5 and r == 2 and c == 2 and _HAVE_SCIPY:
        try:
            odds_ratio, p_fisher = st.fisher_exact(table)
            out["fisher_exact"] = {"odds_ratio": float(odds_ratio), "p": float(p_fisher)}
            out["test"] = "Fisher exact"
            out["p"] = float(p_fisher)
            out["p_method"] = "scipy fisher_exact"
            out["statistic"] = None
            out["statistic_note"] = "Fisher odds ratio is reported separately; Cramér's V uses Pearson chi-square"
        except Exception:
            pass
    denominator = n * min(r - 1, c - 1)
    v = math.sqrt(chi2 / denominator) if denominator > 0 else None
    magnitude = None if v is None else ("negligible" if v == 0 else
                "small" if v < 0.3 else "medium" if v < 0.5 else "large")
    out["effect_size"] = {"type": "Cramér's V", "value": round(v, 4) if v is not None else None,
                          "magnitude": magnitude, "source": "Pearson chi-square without Yates correction"}
    return out


def _rank_avg(vals):
    """返回平均秩列表（并列取平均秩）。"""
    order = sorted(range(len(vals)), key=lambda i: vals[i])
    ranks = [0.0] * len(vals)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        avg = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg
        i = j + 1
    return ranks


def _pearson_r(x, y):
    mx, my = mean(x), mean(y)
    num = sum((a - mx) * (b - my) for a, b in zip(x, y))
    den = math.sqrt(sum((a - mx) ** 2 for a in x) * sum((b - my) ** 2 for b in y))
    return num / den if den else None


def _corr_pvalue(r, n):
    if r is None or n <= 2:
        return None
    if abs(r) >= 1.0:
        return 0.0  # 完全相关，p≈0
    t = r * math.sqrt((n - 2) / (1 - r * r))
    return _t_pvalue(t, n - 2)


def _correlation_ci(r, n):
    if r is None or n <= 3 or not math.isfinite(r) or abs(r) >= 1:
        return None
    z = math.atanh(r)
    se = 1.0 / math.sqrt(n - 3)
    return [math.tanh(z - 1.96 * se), math.tanh(z + 1.96 * se)]


def correlate(xs, ys, method="pearson"):
    """Correlation on original-row joint complete cases; never shift or truncate."""
    if len(xs) != len(ys):
        raise ValueError("correlation columns must have the same number of original rows")
    pairs, excluded, retained = [], [], []
    for i, (raw_x, raw_y) in enumerate(zip(xs, ys)):
        x, y = to_float(raw_x), to_float(raw_y)
        if x is None or y is None or not math.isfinite(x) or not math.isfinite(y):
            excluded.append({"row_index": i, "source_row": i + 2,
                             "x": raw_x, "y": raw_y})
        else:
            pairs.append((x, y))
            retained.append(i)
    x = [p[0] for p in pairs]
    y = [p[1] for p in pairs]
    n = len(pairs)
    base = {"method": method, "n": n, "n_input": len(xs), "n_excluded": len(excluded),
            "complete_case_indices": retained, "excluded_rows": excluded,
            "missing_policy": "joint complete-case by original row"}
    if n < 3 or variance(x) in (None, 0) or variance(y) in (None, 0):
        return {**base, "r": None, "p": None, "status": "unavailable",
                "reason": "need at least three joint complete pairs and nonconstant x and y"}
    if method == "auto":
        checks = [shapiro_test(x), shapiro_test(y)]
        base["assumption_normality"] = checks
        if any(check["status"] == "unavailable" for check in checks):
            return {**base, "r": None, "p": None, "status": "unavailable",
                    "reason": "automatic correlation selection unavailable; marginal normality is unknown"}
        method = "pearson" if all(check["status"] == "supports" for check in checks) else "spearman"
        base["method"] = method
        base["method_explanation"] = "auto screening of each marginal distribution; inspect scatterplot because marginal checks do not prove bivariate normality"
    if method not in {"pearson", "spearman"}:
        raise ValueError("method must be auto, pearson, or spearman")
    if _HAVE_SCIPY:
        if method == "spearman":
            rho, p = st.spearmanr(x, y)
        else:
            rho, p = st.pearsonr(x, y)
        r = float(rho)
        return {**base, "r": r, "p": float(p), "status": "success",
                "effect_size": {"type": "Spearman rho" if method == "spearman" else "Pearson r",
                                "value": r, "ci": _correlation_ci(r, n),
                                "ci_method": "Fisher z normal approximation"}}
    if method == "spearman":
        rx, ry = _rank_avg(x), _rank_avg(y)
        r = _pearson_r(rx, ry)
        note = "stdlib average ranks; t-approximation p-value"
    else:
        r = _pearson_r(x, y)
        note = "stdlib Pearson coefficient; exact beta/t p-value"
    p = _corr_pvalue(r, n)
    return {**base, "r": r, "p": p, "status": "success", "method_note": note,
            "effect_size": {"type": "Spearman rho" if method == "spearman" else "Pearson r",
                            "value": r, "ci": _correlation_ci(r, n),
                            "ci_method": "Fisher z normal approximation"}}


def independent_groups(data, outcome, group):
    cols = data["columns"]
    if outcome not in cols or group not in cols:
        raise ValueError("outcome or group column not found")
    outcomes, group_values = cols[outcome], cols[group]
    if len(outcomes) != len(group_values):
        raise ValueError("outcome and group columns must have equal lengths")
    groups_map, excluded = {}, []
    row_offset = data.get("meta", {}).get("source_row_offset", 2)
    for i, (g, raw) in enumerate(zip(group_values, outcomes)):
        value = to_float(raw)
        if is_missing(g) or value is None or not math.isfinite(value):
            excluded.append({"row_index": i, "source_row": i + row_offset, "group": g, "outcome": raw})
            continue
        groups_map.setdefault(g, []).append(value)
    if len(groups_map) < 2:
        raise ValueError("need at least two observed groups")
    return list(groups_map.keys()), list(groups_map.values()), excluded


def paired_groups(data, outcome, group, pair_id):
    """Validate one observation per pair_id/group before constructing pairs."""
    cols = data["columns"]
    if pair_id is None:
        raise ValueError("--paired requires --pair-id; row order is not a pairing identity")
    if any(c not in cols for c in (outcome, group, pair_id)):
        raise ValueError("outcome, group, or pair_id column not found")
    outcomes, group_values, pair_values = cols[outcome], cols[group], cols[pair_id]
    if not len(outcomes) == len(group_values) == len(pair_values):
        raise ValueError("paired columns must have equal original lengths")
    pairs, names = {}, []
    row_offset = data.get("meta", {}).get("source_row_offset", 2)
    for i, (pid, g, raw) in enumerate(zip(pair_values, group_values, outcomes)):
        if is_missing(pid):
            raise ValueError("missing pair_id at source row " + str(i + row_offset))
        if is_missing(g):
            raise ValueError("missing group at source row " + str(i + row_offset))
        pid = str(pid).strip()
        if g not in names:
            names.append(g)
        pairs.setdefault(pid, {})
        if g in pairs[pid]:
            raise ValueError("duplicate pair_id/group at source row " + str(i + row_offset))
        pairs[pid][g] = {"value": to_float(raw), "source_row": i + row_offset, "raw": raw}
    if len(names) != 2:
        raise ValueError("paired comparison requires exactly two groups")
    x1, x2, pair_order, excluded = [], [], [], []
    for pid in sorted(pairs):
        entry = pairs[pid]
        if set(entry) != set(names):
            raise ValueError("unmatched pair_id " + pid + "; each pair must occur once in both groups")
        values = [entry[g]["value"] for g in names]
        if any(v is None or not math.isfinite(v) for v in values):
            excluded.append({"pair_id": pid, "reason": "missing or unparseable outcome",
                             "source_rows": [entry[g]["source_row"] for g in names]})
            continue
        x1.append(values[0]); x2.append(values[1]); pair_order.append(pid)
    metadata = {"pair_id_column": pair_id, "pair_order": pair_order,
                "n_complete_pairs": len(pair_order), "excluded_pairs": excluded,
                "validation": "unique pair_id/group and complete two-group membership"}
    return names, [x1, x2], metadata


def _adjust_pairwise_pvalues(results, method):
    for result in results:
        p = result.get("p")
        if p is not None and (not isinstance(p, (int, float)) or not math.isfinite(p)):
            result["p"] = None
            result["reason"] = "non-finite pairwise p-value; excluded from adjustment"
    available = [(i, r["p"]) for i, r in enumerate(results) if r.get("p") is not None]
    m = len(available)
    if method == "bonferroni":
        for i, p in available:
            results[i]["adjusted_p"] = min(1.0, p * m)
    elif method == "holm":
        running = 0.0
        for rank, (i, p) in enumerate(sorted(available, key=lambda item: item[1])):
            adjusted = min(1.0, (m - rank) * p)
            running = max(running, adjusted)
            results[i]["adjusted_p"] = running
    for result in results:
        if result.get("p") is None:
            result["adjusted_p"] = None
            result["status"] = "unavailable"
    return results


def posthoc_tests(groups, names, method="holm", level=0.95, primary=None):
    """Run only post-hoc procedures licensed by a finite, available omnibus result."""
    if len(groups) < 2:
        raise ValueError("posthoc requires at least two groups")
    if not 0 < level < 1:
        raise ValueError("level must be between 0 and 1")
    if method not in {"tukey", "holm", "bonferroni"}:
        raise ValueError("method must be holm, bonferroni, or tukey")
    if primary is None:
        raise ValueError("primary omnibus result is required; standalone posthoc p-values are forbidden")
    if "group_names" in primary and list(primary["group_names"]) != list(names):
        raise ValueError("primary result group_names do not match current data")
    if "n" in primary and list(primary["n"]) != [len(g) for g in groups]:
        raise ValueError("primary result group sizes do not match current data")
    primary_test = primary.get("test", "unavailable")
    primary_p = primary.get("p")
    if (primary.get("status") == "unavailable" or primary_test == "unavailable" or
            primary_p is None or not isinstance(primary_p, (int, float)) or not math.isfinite(primary_p)):
        return {"method": method, "status": "unavailable", "primary_test": primary_test,
                "results": [], "reason": "primary test unavailable or non-finite; no posthoc test or p-value was attempted"}
    if len(groups) < 3:
        return {"method": method, "status": "not_applicable", "primary_test": primary_test,
                "results": [], "reason": "posthoc is not needed for a two-group primary comparison"}
    if primary_test not in {"one-way ANOVA", "Welch ANOVA", "Kruskal-Wallis"}:
        return {"method": method, "status": "unavailable", "primary_test": primary_test,
                "results": [], "reason": "posthoc requires a supported multi-group omnibus result"}
    if method == "tukey" and primary_test != "one-way ANOVA":
        return {"method": "Tukey HSD", "status": "unavailable", "primary_test": primary_test,
                "results": [], "reason": "Tukey HSD assumes standard equal-variance ANOVA; not applicable after Welch ANOVA or Kruskal-Wallis; no posthoc p-values generated"}
    if method == "tukey":
        scipy_error = None
        if _HAVE_SCIPY and hasattr(st, "tukey_hsd"):
            try:
                result = st.tukey_hsd(*groups)
                ci = result.confidence_interval(confidence_level=level)
                pairwise = []
                for i in range(len(groups)):
                    for j in range(i + 1, len(groups)):
                        pairwise.append({"group1": names[i], "group2": names[j],
                                         "mean_difference": float(result.statistic[i, j]),
                                         "p": float(result.pvalue[i, j]),
                                         "adjusted_p": float(result.pvalue[i, j]),
                                         "ci": [float(ci.low[i, j]), float(ci.high[i, j])]})
                if any(not math.isfinite(r["p"]) or not all(math.isfinite(v) for v in r["ci"]) for r in pairwise):
                    return {"method": "Tukey HSD", "status": "unavailable", "primary_test": primary_test,
                            "results": [], "reason": "non-finite Tukey result; no posthoc p-values returned"}
                return {"method": "Tukey HSD", "status": "success", "level": level,
                        "primary_test": primary_test, "results": pairwise,
                        "implementation": "scipy.stats.tukey_hsd"}
            except Exception as exc:
                scipy_error = str(exc)
        try:
            from statsmodels.stats.multicomp import pairwise_tukeyhsd
            endog = [v for g in groups for v in g]
            labels = [i for i, g in enumerate(groups) for _ in g]
            result = pairwise_tukeyhsd(endog, labels, alpha=1.0 - level)
            pair1, pair2 = result._multicomp.pairindices
            pairwise = [{"group1": names[pair1[k]], "group2": names[pair2[k]],
                         "mean_difference": float(result.meandiffs[k]), "p": float(result.pvalues[k]),
                         "adjusted_p": float(result.pvalues[k]),
                         "ci": [float(result.confint[k][0]), float(result.confint[k][1])]}
                        for k in range(len(result.pvalues))]
            if any(not math.isfinite(r["p"]) or not all(math.isfinite(v) for v in r["ci"]) for r in pairwise):
                return {"method": "Tukey HSD", "status": "unavailable", "primary_test": primary_test,
                        "results": [], "reason": "non-finite Tukey result; no posthoc p-values returned"}
            return {"method": "Tukey HSD", "status": "success", "level": level,
                    "primary_test": primary_test, "results": pairwise,
                    "implementation": "statsmodels pairwise_tukeyhsd"}
        except Exception as exc:
            reason = "Tukey unavailable in SciPy/statsmodels: " + str(exc)
            if scipy_error:
                reason = "SciPy Tukey failed: " + scipy_error + "; statsmodels failed: " + str(exc)
            return {"method": "Tukey HSD", "status": "unavailable", "primary_test": primary_test,
                    "results": [], "reason": reason}
    pairwise = []
    rank_based = primary_test == "Kruskal-Wallis"
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            a, b = groups[i], groups[j]
            item = {"group1": names[i], "group2": names[j],
                    "test": "Mann-Whitney U" if rank_based else "Welch t", "n": [len(a), len(b)]}
            if rank_based:
                if not a or not b or not _HAVE_SCIPY:
                    item.update({"statistic": None, "p": None,
                                 "reason": "pairwise Mann-Whitney requires nonempty groups and SciPy"})
                else:
                    try:
                        u, p = st.mannwhitneyu(a, b, alternative="two-sided")
                        effect = rank_biserial(a, b, u)
                        item.update({"statistic": float(u), "p": float(p),
                                     "effect_size": {"type": "rank-biserial correlation", "value": round(effect, 4)}})
                    except Exception as exc:
                        item.update({"statistic": None, "p": None, "reason": str(exc)})
            elif len(a) < 2 or len(b) < 2 or variance(a) in (None, 0) or variance(b) in (None, 0):
                item.update({"statistic": None, "df": None, "p": None,
                             "reason": "Welch pairwise test needs n>=2 and positive variances"})
            else:
                se2 = variance(a) / len(a) + variance(b) / len(b)
                t = (mean(a) - mean(b)) / math.sqrt(se2)
                df = _welch_df(a, b)
                item.update({"mean_difference": mean(a) - mean(b), "statistic": t,
                             "df": df, "p": _t_pvalue(t, df)})
            pairwise.append(item)
    pairwise = _adjust_pairwise_pvalues(pairwise, method)
    return {"method": method, "status": "success" if any(r.get("p") is not None for r in pairwise) else "unavailable",
            "primary_test": primary_test,
            "pairwise_test": "Mann-Whitney U" if rank_based else "Welch t",
            "adjustment": "Holm" if method == "holm" else "Bonferroni",
            "n_adjusted": sum(r.get("p") is not None for r in pairwise), "results": pairwise}


# ---------------- data loading ----------------

def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _field_metadata(columns, declared_types=None):
    declared_types = declared_types or {}
    fields = {}
    for name, values in columns.items():
        nonmissing = [v for v in values if not is_missing(v)]
        numeric = sum(to_float(v) is not None for v in nonmissing)
        inferred = "numeric" if nonmissing and numeric == len(nonmissing) else ("mixed" if numeric else "categorical")
        fields[name] = {
            "declared_type": declared_types.get(name),
            "inferred_type": inferred,
            "storage_classes": sorted({type(v).__name__ for v in values}),
            "n": len(values), "n_nonmissing": len(nonmissing), "n_numeric": numeric,
            "unit": None, "unit_status": "not supplied by source; consult data dictionary"}
    return fields


def _quote_identifier(identifier):
    if not identifier or "\x00" in identifier:
        raise ValueError("invalid SQLite table identifier")
    return '"' + identifier.replace('"', '""') + '"'


def read_csv(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = raw.decode("latin-1", errors="replace")
    sn = csv.Sniffer()
    try:
        delim = sn.sniff(text[:4096]).delimiter
    except Exception:
        delim = "," if text.count(",") >= text.count("\t") else "\t"
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    physical_rows = list(reader)
    rows = [r for r in physical_rows if any(c.strip() for c in r)]
    blank_rows_skipped = len(physical_rows) - len(rows)
    if not rows:
        return {"columns": {}, "meta": {"source": path, "source_type": "csv", "n_rows": 0,
                                        "sha256": _sha256(path), "blank_rows_skipped": blank_rows_skipped}}
    headers = [h.strip() for h in rows[0]]
    if any(not h for h in headers) or len(set(headers)) != len(headers):
        raise ValueError("CSV headers must be nonempty and unique")
    cols = {h: [] for h in headers}
    malformed = []
    for i, r in enumerate(rows[1:]):
        if len(r) != len(headers):
            malformed.append({"source_row": i + 2, "observed_fields": len(r), "expected_fields": len(headers)})
        for j, h in enumerate(headers):
            cols[h].append(r[j].strip() if j < len(r) else "")
    return {"columns": cols, "meta": {
        "source": path, "resolved_path": str(Path(path).resolve()), "source_type": "csv",
        "n_rows": len(rows) - 1, "n_cols": len(headers), "source_row_offset": 2,
        "encoding": enc, "delimiter": delim, "sha256": _sha256(path),
        "blank_rows_skipped": blank_rows_skipped, "malformed_rows": malformed,
        "fields": _field_metadata(cols)}}


def read_db(path, table=None, query=None):
    if not Path(path).is_file():
        raise FileNotFoundError("SQLite database does not exist: " + str(path))
    con = sqlite3.connect(path)
    try:
        con.execute("PRAGMA query_only = ON")
        cur = con.cursor()
        tables = [r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        if query and table:
            raise ValueError("use either --table or --query, not both")
        if query:
            cur.execute(query)
            executed_sql = query
        else:
            if not table:
                if len(tables) != 1:
                    raise ValueError("--table is required unless the database has exactly one user table; found: " + repr(tables))
                table = tables[0]
            if table not in tables:
                raise ValueError("SQLite table not found: " + table + "; available: " + repr(tables))
            executed_sql = "SELECT * FROM " + _quote_identifier(table)
            cur.execute(executed_sql)
        if cur.description is None:
            raise ValueError("SQLite query did not return a tabular result")
        headers = [d[0] for d in cur.description]
        if len(set(headers)) != len(headers):
            raise ValueError("query returned duplicate column names; use explicit SQL aliases")
        rows = cur.fetchall()
        declared = {}
        if table:
            declared = {r[1]: r[2] for r in cur.execute(
                "PRAGMA table_info(" + _quote_identifier(table) + ")")}
        cols = {h: [r[i] for r in rows] for i, h in enumerate(headers)}
        return {"columns": cols, "meta": {
            "source": path, "resolved_path": str(Path(path).resolve()), "source_type": "sqlite",
            "table": table, "query": query, "executed_sql": executed_sql, "available_tables": tables,
            "n_rows": len(rows), "n_cols": len(headers), "source_row_offset": 1,
            "sqlite_version": sqlite3.sqlite_version, "sha256": _sha256(path),
            "fields": _field_metadata(cols, declared),
            "field_note": "declared_type comes from PRAGMA table_info for table reads; units require the data dictionary"}}
    finally:
        con.close()


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _validate_data(data):
    if not isinstance(data, dict) or not isinstance(data.get("columns"), dict):
        raise ValueError("data must be an object with a columns object")
    lengths = {name: len(values) for name, values in data["columns"].items()}
    if len(set(lengths.values())) > 1:
        raise ValueError("all columns must have equal original lengths: " + repr(lengths))
    return lengths


def quality_audit(data):
    """Identify quality issues without silently deleting or imputing observations."""
    lengths = _validate_data(data)
    columns = data["columns"]
    n = next(iter(lengths.values()), 0)
    offset = data.get("meta", {}).get("source_row_offset", 2)
    missing = {}
    parse_issues = {}
    outliers = {}
    for name, values in columns.items():
        missing_rows = [i + offset for i, v in enumerate(values) if is_missing(v)]
        missing[name] = {"count": len(missing_rows), "source_rows": missing_rows}
        desc = describe_column(values)
        if desc["unparseable_or_nonfinite"]:
            parse_issues[name] = {"count": desc["unparseable_or_nonfinite"],
                                  "source_rows": [i + offset for i, v in enumerate(values)
                                                  if not is_missing(v) and to_float(v) is None]}
        nums = numeric_series(values)
        if len(nums) >= 4 and len(nums) == len(values) - len(missing_rows):
            q1, q3 = quantile(nums, 0.25), quantile(nums, 0.75)
            iqr = q3 - q1
            low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
            rows = [{"source_row": i + offset, "value": to_float(v)} for i, v in enumerate(values)
                    if to_float(v) is not None and (to_float(v) < low or to_float(v) > high)]
            outliers[name] = {"rule": "Tukey 1.5*IQR candidate only; not automatically removed",
                              "lower_fence": low, "upper_fence": high, "count": len(rows), "rows": rows}
    seen = {}
    for i in range(n):
        key = json.dumps([columns[name][i] for name in columns], ensure_ascii=False, default=str)
        seen.setdefault(key, []).append(i + offset)
    duplicate_groups = [{"source_rows": rows, "duplicate_excess": len(rows) - 1}
                        for rows in seen.values() if len(rows) > 1]
    return {"n_input_rows": n, "missing": missing, "parse_issues": parse_issues,
            "outlier_candidates": outliers, "exact_duplicate_candidate_groups": duplicate_groups,
            "exact_duplicate_excess": sum(g["duplicate_excess"] for g in duplicate_groups),
            "duplicates_removed": 0, "rows_removed": 0,
            "policy": "audit only; duplicates/outliers require dictionary/key/domain justification before removal"}


def describe_dataset(data):
    _validate_data(data)
    meta = data.get("meta", {})
    fields = meta.get("fields", {})
    descriptions = {}
    for name, values in data["columns"].items():
        item = describe_column(values)
        unit = fields.get(name, {}).get("unit") if isinstance(fields.get(name, {}), dict) else None
        item["unit"] = unit
        item["unit_status"] = "reported" if unit else "unknown; consult data dictionary"
        descriptions[name] = item
    return descriptions


def _runtime_metadata():
    try:
        import scipy
        scipy_version = scipy.__version__
    except Exception:
        scipy_version = None
    return {"python": platform.python_version(), "platform": platform.platform(),
            "scipy_available": _HAVE_SCIPY, "scipy_version": scipy_version,
            "sqlite": sqlite3.sqlite_version, "bootstrap_seed": BOOTSTRAP_SEED,
            "bootstrap_replicates": BOOTSTRAP_REPLICATES}


def create_chart(data, output_path, outcome=None, group=None, x=None, y=None):
    """Create a real PNG and return an inspectable chart-selection/provenance record."""
    output = Path(output_path)
    if output.suffix.lower() != ".png":
        raise ValueError("chart output must be a .png file")
    try:
        import matplotlib
        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt
    except Exception as exc:
        return {"status": "unavailable", "requested_path": str(output),
                "reason": "matplotlib unavailable: " + str(exc)}
    fig = None
    try:
        if outcome and group:
            names, groups, excluded = independent_groups(data, outcome, group)
            fig, ax = plt.subplots(figsize=(7, 4.5))
            ax.boxplot(groups, labels=[str(name) for name in names])
            ax.set_xlabel(group); ax.set_ylabel(outcome)
            ax.set_title(outcome + " by " + group)
            chart_type, variables = "boxplot", [group, outcome]
            reason = "categorical group and continuous outcome; shows median, quartiles and candidates"
        elif x and y:
            _validate_data(data)
            xs, ys = data["columns"][x], data["columns"][y]
            pairs = [(to_float(a), to_float(b)) for a, b in zip(xs, ys)]
            pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
            if not pairs:
                raise ValueError("no joint complete numeric pairs to plot")
            fig, ax = plt.subplots(figsize=(6, 4.5))
            ax.scatter([p[0] for p in pairs], [p[1] for p in pairs], s=24, alpha=0.75)
            ax.set_xlabel(x); ax.set_ylabel(y); ax.set_title(y + " versus " + x)
            chart_type, variables = "scatterplot", [x, y]
            reason = "two continuous variables; displays joint-row relationship and outliers"
        else:
            raise ValueError("chart requires --outcome with --group, or --x with --y")
        fig.tight_layout()
        output.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(output, dpi=150)
        plt.close(fig); fig = None
        payload = output.read_bytes()
        if not payload:
            raise IOError("chart file is empty")
        return {"status": "success", "type": chart_type, "variables": variables,
                "reason": reason, "path": str(output.resolve()), "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(), "format": "png",
                "matplotlib_version": matplotlib.__version__,
                "source": data.get("meta", {}).get("source")}
    except Exception as exc:
        if fig is not None:
            plt.close(fig)
        return {"status": "unavailable", "requested_path": str(output), "reason": str(exc)}


def _comparison_interpretation(result):
    if result.get("status") == "unavailable" or result.get("p") is None:
        return {"conclusion": "primary inference unavailable; no difference claim or posthoc claim is made",
                "significance": "unavailable", "practical_importance": "not established",
                "caveats": [result.get("reason", "primary test unavailable")]}
    p = result["p"]
    significant = p < 0.05
    effect = result.get("effect_size", {})
    return {"conclusion": ("At alpha=0.05, reject the null hypothesis; the data provide evidence of a difference."
                           if significant else "At alpha=0.05, do not reject the null hypothesis; this is not proof of equality."),
            "significance": "statistically significant" if significant else "not statistically significant",
            "practical_importance": effect.get("magnitude", "not established"),
            "method_explanation": result.get("method_explanation", result.get("method_note")),
            "caveats": ["Statistical significance is not proof of practical importance; inspect effect size and CI.",
                        "CIs quantify estimate uncertainty, not the range of individual observations."]}


def build_analysis_draft(data, existing=None, outcome=None, group=None, paired=False, pair_id=None,
                         x=None, y=None, correlation_method="pearson", posthoc_method="auto",
                         chart_path=None):
    """Build a structured draft from actual data; run/execute share this exact path."""
    _validate_data(data)
    draft = dict(existing or {})
    meta = data.get("meta", {})
    descriptions = describe_dataset(data)
    quality = quality_audit(data)
    draft.update({
        "status": "success",
        "data_summary": {"source": meta.get("source"), "resolved_path": meta.get("resolved_path"),
                         "source_type": meta.get("source_type"), "sha256": meta.get("sha256"),
                         "n_rows": next(iter(_validate_data(data).values()), 0),
                         "n_cols": len(data["columns"]), "table": meta.get("table"),
                         "query": meta.get("query"), "executed_sql": meta.get("executed_sql"),
                         "fields": meta.get("fields", {})},
        "data_preparation": quality, "descriptive_stats": descriptions,
        "runtime": _runtime_metadata(), "charts": list(draft.get("charts", [])),
        "uncertainty": list(draft.get("uncertainty", [])),
        "change_log": list(draft.get("change_log", []))})
    draft["change_log"].append({"action": "stats.py run", "source_sha256": meta.get("sha256"),
                                "rows_removed": 0, "duplicates_removed": 0,
                                "note": "quality findings are candidates, not silent exclusions"})
    evidence = list(draft.get("evidence", []))
    evidence.extend([{"item": "source", "source": meta.get("source"), "sha256": meta.get("sha256"),
                      "table": meta.get("table"), "query": meta.get("executed_sql")},
                     {"item": "descriptive_stats", "source": "scripts/stats.py describe",
                      "basis": "finite numeric values; original n and exclusions retained"}])
    failures = []
    primary = None
    if outcome or group:
        if not outcome or not group:
            raise ValueError("--outcome and --group must be supplied together")
        if x or y:
            raise ValueError("choose group comparison or x/y correlation, not both")
        if paired:
            names, groups, pairing = paired_groups(data, outcome, group, pair_id)
            primary = two_group_compare(groups[0], groups[1], paired=True)
            primary["pairing"] = pairing
            excluded = pairing["excluded_pairs"]
        else:
            if pair_id:
                raise ValueError("--pair-id is only valid with --paired")
            names, groups, excluded = independent_groups(data, outcome, group)
            primary = two_group_compare(groups[0], groups[1]) if len(groups) == 2 else multi_group_compare(groups)
        primary["group_names"] = names
        primary["groups_compared"] = names
        primary["groups"] = {str(name): ("A" if i == 0 else "B" if i == 1 else "group" + str(i))
                             for i, name in enumerate(names)}
        primary["excluded_rows" if not paired else "excluded_pairs"] = excluded
        draft["assumption_checks"] = {"normality": primary.get("assumption_normality"),
                                      "variance_homogeneity": primary.get("assumption_variance_homogeneity")}
        draft["inference"] = primary
        draft["effect_size"] = primary.get("effect_size")
        draft["confidence_intervals"] = primary.get("confidence_intervals")
        draft["interpretation"] = _comparison_interpretation(primary)
        evidence.append({"item": "inference", "source": "scripts/stats.py compare",
                         "test": primary.get("test"), "n": primary.get("n")})
        if primary.get("status") == "unavailable":
            failures.append("primary inference unavailable: " + primary.get("reason", "unknown"))
        if len(groups) >= 3 and posthoc_method != "none":
            selected = ("tukey" if primary.get("test") == "one-way ANOVA" else "holm") if posthoc_method == "auto" else posthoc_method
            posthoc = posthoc_tests(groups, names, selected, primary=primary)
            if posthoc_method == "auto" and selected == "tukey" and posthoc.get("status") == "unavailable":
                tukey_failure = posthoc.get("reason")
                posthoc = posthoc_tests(groups, names, "holm", primary=primary)
                posthoc["selection_note"] = "Tukey was attempted only because standard ANOVA was selected; unavailable dependency, not p-value, triggered Holm fallback"
                posthoc["tukey_unavailable_reason"] = tukey_failure
            draft["multiple_comparison"] = posthoc
            evidence.append({"item": "multiple_comparison", "source": "scripts/stats.py posthoc",
                             "primary_test": primary.get("test"), "status": posthoc.get("status")})
            if posthoc.get("status") == "unavailable":
                failures.append("posthoc unavailable: " + posthoc.get("reason", "unknown"))
        else:
            draft["multiple_comparison"] = {"status": "not_applicable", "results": [],
                                            "reason": "two groups or posthoc disabled"}
    elif x or y:
        if not x or not y:
            raise ValueError("--x and --y must be supplied together")
        if paired or pair_id:
            raise ValueError("paired options are not valid for correlation")
        if x not in data["columns"] or y not in data["columns"]:
            raise ValueError("correlation column not found")
        primary = correlate(data["columns"][x], data["columns"][y], correlation_method)
        if "assumption_normality" in primary:
            draft["assumption_checks"] = {"normality": primary["assumption_normality"]}
        draft["inference"] = primary
        draft["effect_size"] = primary.get("effect_size")
        draft["confidence_intervals"] = [{"estimate": primary["effect_size"]["type"],
                                           "value": primary.get("r"), "ci": primary.get("effect_size", {}).get("ci"),
                                           "level": 0.95, "method": primary.get("effect_size", {}).get("ci_method")}] if primary.get("effect_size") else []
        draft["interpretation"] = {"conclusion": "correlation is not causation; inspect the joint-row scatterplot",
                                   "significance": "see p value", "practical_importance": "see correlation magnitude and CI",
                                   "caveats": ["joint complete-case exclusions are reported", "CI is estimate uncertainty, not individual range"]}
        evidence.append({"item": "correlation", "source": "scripts/stats.py correlate",
                         "n_complete": primary.get("n"), "n_excluded": primary.get("n_excluded")})
        if primary.get("status") == "unavailable":
            failures.append("correlation unavailable: " + primary.get("reason", "unknown"))
    if chart_path:
        chart = create_chart(data, chart_path, outcome, group, x, y)
        requested = str(Path(chart_path).resolve())
        draft["charts"] = [old for old in draft["charts"] if not isinstance(old, dict) or
                           (old.get("path") != requested and old.get("requested_path") != str(chart_path))]
        draft["charts"].append(chart)
        evidence.append({"item": "chart", "source": chart.get("path", chart.get("requested_path")),
                         "status": chart.get("status"), "sha256": chart.get("sha256")})
        if chart.get("status") != "success":
            failures.append("chart unavailable: " + chart.get("reason", "unknown"))
    draft["evidence"] = evidence
    if failures:
        draft["status"] = "partial"
        draft["status_reason"] = "; ".join(failures)
    elif draft.get("status") == "success":
        draft.pop("status_reason", None)
    return draft


def _load_source(path, table=None, query=None):
    suffix = Path(path).suffix.lower()
    if suffix in {".db", ".sqlite", ".sqlite3"}:
        return read_db(path, table, query)
    if table or query:
        raise ValueError("--table/--query are only valid for SQLite sources")
    if suffix == ".json":
        data = load_json(path)
        data.setdefault("meta", {}).setdefault("source", path)
        data["meta"].setdefault("resolved_path", str(Path(path).resolve()))
        data["meta"].setdefault("source_type", "json")
        data["meta"].setdefault("sha256", _sha256(path))
        data["meta"].setdefault("source_row_offset", 2)
        data["meta"].setdefault("fields", _field_metadata(data.get("columns", {})))
        return data
    return read_csv(path)


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")


# Required diagnostic fields may be present with no findings. All other required
# fields retain the stricter non-empty check. Match the leaf name for nested paths.
_EMPTY_COLLECTION_DIAGNOSTIC_FIELDS = {
    "uncertainty", "unreported", "conflicts", "change_log", "warnings", "limitations",
}


def _contract_mapping(contract):
    """Extract explicitly declared required fields; never infer arbitrary keys."""
    notes = []
    if isinstance(contract, list) and all(isinstance(x, str) for x in contract):
        return list(contract), True, notes
    if not isinstance(contract, dict):
        return [], False, ["output_contract shape unmapped; expected a field list or an object with required/required_fields/fields"]
    for wrapper in ("result.json", "result"):
        if wrapper in contract and isinstance(contract[wrapper], (dict, list)) and not any(
                k in contract for k in ("required", "required_fields", "fields", "properties")):
            fields, mapped, nested = _contract_mapping(contract[wrapper])
            return fields, mapped, ["contract wrapper: " + wrapper] + nested
    for key in ("required", "required_fields"):
        if key in contract:
            value = contract[key]
            if isinstance(value, list) and all(isinstance(x, str) for x in value):
                return list(value), True, notes
            return [], False, [key + " is not a list of field names; shape unmapped"]
    if "fields" in contract:
        fields = contract["fields"]
        if isinstance(fields, list) and all(isinstance(x, str) for x in fields):
            return list(fields), True, notes
        if isinstance(fields, dict) and all(isinstance(k, str) for k in fields):
            return list(fields), True, notes
        if isinstance(fields, list) and all(isinstance(x, dict) for x in fields):
            names = []
            for spec in fields:
                name = spec.get("name", spec.get("field", spec.get("key")))
                if not isinstance(name, str):
                    return [], False, ["fields descriptor lacks name/field/key; shape unmapped"]
                if spec.get("required", True):
                    names.append(name)
            return names, True, notes
        return [], False, ["fields shape unmapped"]
    if isinstance(contract.get("properties"), dict):
        return [], True, ["JSON Schema has no required list; no additional top-level fields inferred"]
    return [], False, ["output_contract shape unmapped; no explicit required field declaration"]


def _required_artifacts(contract):
    if not isinstance(contract, dict):
        return [], False
    for wrapper in ("result.json", "result"):
        if isinstance(contract.get(wrapper), dict):
            nested, mapped = _required_artifacts(contract[wrapper])
            if mapped:
                return nested, True
    artifacts = []
    found = False
    for key in ("required_artifacts", "artifacts"):
        if key not in contract:
            continue
        value = contract[key]
        if not isinstance(value, list):
            return [], False
        found = True
        for item in value:
            if isinstance(item, str):
                artifacts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("path"), str):
                if key == "required_artifacts" or item.get("required", True):
                    artifacts.append(item["path"])
            else:
                return [], False
    return artifacts, found


def _delivery_and_statistics_issues(result, output_parent):
    """Hard checks for frequent silent contract/statistics mismatches."""
    issues = []
    inference = result.get("inference")
    primary_test = inference.get("test") if isinstance(inference, dict) else None
    primary_p = inference.get("p") if isinstance(inference, dict) else None
    primary_unavailable = isinstance(inference, dict) and (
        primary_test == "unavailable" or inference.get("status") == "unavailable" or primary_p is None)
    if isinstance(inference, dict) and (primary_test == "unavailable" or inference.get("status") == "unavailable"):
        issues.append("unavailable primary inference cannot be delivered as a successful analysis")
    elif primary_test and (not isinstance(primary_p, (int, float)) or not math.isfinite(primary_p)):
        issues.append("named primary inference lacks a finite p-value")
    effect = result.get("effect_size")
    if not isinstance(effect, dict) and isinstance(inference, dict):
        effect = inference.get("effect_size")
    effect_type = effect.get("type", "") if isinstance(effect, dict) else ""
    if primary_test == "Mann-Whitney U" and effect_type != "rank-biserial correlation":
        issues.append("Mann-Whitney requires rank-biserial correlation as its primary effect size")
    if primary_test == "Kruskal-Wallis" and effect_type != "epsilon-squared":
        issues.append("Kruskal-Wallis requires epsilon-squared as its primary effect size")
    posthoc = result.get("multiple_comparison")
    if isinstance(posthoc, dict):
        pairwise = posthoc.get("results", [])
        has_p = isinstance(pairwise, list) and any(isinstance(r, dict) and r.get("p") is not None for r in pairwise)
        if primary_unavailable and has_p:
            issues.append("posthoc p-values are forbidden when the primary test is unavailable")
        if (primary_test in {"Welch ANOVA", "Kruskal-Wallis"} and
                str(posthoc.get("method", "")).lower() in {"tukey", "tukey hsd"} and has_p):
            issues.append("Tukey HSD is not applicable after Welch ANOVA or Kruskal-Wallis")
    charts = result.get("charts")
    if charts is not None:
        if not isinstance(charts, list):
            issues.append("charts must be a list of delivered chart records")
        else:
            for i, chart in enumerate(charts):
                if not isinstance(chart, dict):
                    issues.append("chart record " + str(i) + " is not an object")
                    continue
                if chart.get("status") != "success":
                    issues.append("chart record " + str(i) + " is not a successful current delivery")
                path_value = chart.get("path")
                if not path_value:
                    issues.append("chart record " + str(i) + " lacks an actual delivered path")
                    continue
                path = Path(path_value)
                if not path.is_absolute():
                    path = output_parent / path
                if not path.is_file() or path.stat().st_size == 0:
                    issues.append("chart artifact missing or empty: " + str(path))
                    continue
                payload = path.read_bytes()
                if chart.get("bytes") is not None and chart["bytes"] != len(payload):
                    issues.append("chart byte count mismatch: " + str(path))
                if chart.get("sha256") and chart["sha256"] != hashlib.sha256(payload).hexdigest():
                    issues.append("chart sha256 mismatch: " + str(path))
    return issues


def finalize_result(case_path, draft_path, output_path):
    with open(case_path, encoding="utf-8") as fh:
        case = json.load(fh)
    with open(draft_path, encoding="utf-8") as fh:
        draft = json.load(fh)
    if not isinstance(case, dict) or not isinstance(draft, dict):
        raise ValueError("case and draft must be JSON objects")
    result = dict(draft)
    result["case_id"] = case.get("case_id")
    issues = []
    if "case_id" not in case:
        issues.append("case_id is absent from case.json")
    contract = case.get("output_contract")
    required, mapped, notes = _contract_mapping(contract)
    unmapped = list(notes) if not mapped else []
    uncertainty = [n for n in notes if mapped]
    if not mapped:
        issues.append("output_contract could not be mapped; required-field validation incomplete")
    for field in required:
        if field not in result:
            issues.append("required top-level field missing: " + field)
            continue
        value = result[field]
        empty_collection = value == [] or value == {}
        diagnostic_empty_allowed = (
            field.rsplit(".", 1)[-1] in _EMPTY_COLLECTION_DIAGNOSTIC_FIELDS
        )
        if value is None or value == "" or (empty_collection and not diagnostic_empty_allowed):
            issues.append("required top-level field is empty: " + field)
    artifacts, artifacts_mapped = _required_artifacts(contract)
    if isinstance(contract, dict) and any(k in contract for k in ("required_artifacts", "artifacts")) and not artifacts_mapped:
        issues.append("artifact declaration shape unmapped")
        unmapped.append("required_artifacts/artifacts shape unmapped")
    output_parent = Path(output_path).resolve().parent
    for artifact in artifacts:
        p = Path(artifact)
        if not p.is_absolute():
            p = output_parent / p
        if not p.is_file():
            issues.append("required artifact does not exist: " + str(p))
    issues.extend(_delivery_and_statistics_issues(result, output_parent))
    valid_statuses = ("success", "partial", "unable_to_judge", "refused")
    draft_status = result.get("status")
    if "status" not in result:
        issues.append("draft status is missing; expected one of: " + ", ".join(valid_statuses))
    elif draft_status not in valid_statuses:
        issues.append("draft status is invalid: " + repr(draft_status) +
                      "; expected one of: " + ", ".join(valid_statuses))
    if issues:
        result["status"] = "partial"
        prior = result.get("status_reason")
        result["status_reason"] = "; ".join(([str(prior)] if prior else []) + issues)
    elif draft_status != "success":
        if not result.get("status_reason"):
            result["status_reason"] = "draft status retained by finalize"
    else:
        result["status"] = "success"
        result.pop("status_reason", None)
    if unmapped:
        result["unmapped"] = unmapped
    if uncertainty:
        existing = result.get("uncertainty", [])
        if not isinstance(existing, list):
            existing = [existing]
        result["uncertainty"] = existing + uncertainty
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")
    with output.open(encoding="utf-8") as fh:
        verified = json.load(fh)
    if verified != result:
        raise IOError("result.json read-back verification failed")
    return verified


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="Deterministic statistical-analysis helper.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("read-db")
    p.add_argument("db"); p.add_argument("--table"); p.add_argument("--query"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("read-table")
    p.add_argument("file"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("describe")
    p.add_argument("json"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("compare")
    p.add_argument("json"); p.add_argument("--outcome", required=True); p.add_argument("--group", required=True)
    p.add_argument("--paired", action="store_true"); p.add_argument("--pair-id", help="required with --paired")
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("posthoc", help="Primary-gated Tukey HSD or Holm/Bonferroni pairwise tests")
    p.add_argument("json"); p.add_argument("--outcome", required=True); p.add_argument("--group", required=True)
    p.add_argument("--main-result", help="compare JSON; if omitted, the primary comparison is run first")
    p.add_argument("--method", choices=["tukey", "holm", "bonferroni"], default="holm")
    p.add_argument("--level", type=float, default=0.95); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("correlate")
    p.add_argument("json"); p.add_argument("--x", required=True); p.add_argument("--y", required=True)
    p.add_argument("--method", choices=["auto", "pearson", "spearman"], default="pearson"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("categorical")
    p.add_argument("json"); p.add_argument("--col1", required=True); p.add_argument("--col2", required=True)
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("chart", help="deliver a real PNG plus selection and provenance metadata")
    p.add_argument("json"); p.add_argument("--outcome"); p.add_argument("--group")
    p.add_argument("--x"); p.add_argument("--y"); p.add_argument("--output", required=True)
    p.add_argument("-o", "--out", default="-", help="chart metadata JSON; default stdout")

    for command in ("run", "execute"):
        p = sub.add_parser(command, help="build a structured draft" + (" and finalize it" if command == "execute" else ""))
        p.add_argument("source", help="CSV, JSON, or SQLite .db/.sqlite/.sqlite3")
        p.add_argument("--table"); p.add_argument("--query")
        p.add_argument("--outcome"); p.add_argument("--group")
        p.add_argument("--paired", action="store_true"); p.add_argument("--pair-id")
        p.add_argument("--x"); p.add_argument("--y")
        p.add_argument("--correlation-method", choices=["auto", "pearson", "spearman"], default="auto")
        p.add_argument("--posthoc", choices=["auto", "none", "tukey", "holm", "bonferroni"], default="auto")
        p.add_argument("--chart", help="PNG path; default chart.png beside draft (run) or result (execute)")
        p.add_argument("--no-chart", action="store_true")
        p.add_argument("--draft", required=True)
        if command == "execute":
            p.add_argument("--case", required=True); p.add_argument("--output", required=True)

    p = sub.add_parser("finalize", help="validate a draft and write the final result.json")
    p.add_argument("--case", required=True); p.add_argument("--draft", required=True); p.add_argument("--output", required=True)

    args = ap.parse_args(argv)
    if args.cmd == "finalize":
        try:
            result = finalize_result(args.case, args.draft, args.output)
        except Exception as exc:
            print("finalize failed: " + str(exc), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result.get("status") == "success" else 2

    if args.cmd in {"run", "execute"}:
        draft_path = Path(args.draft)
        existing = {}
        if draft_path.is_file():
            try:
                loaded = load_json(draft_path)
                existing = loaded if isinstance(loaded, dict) else {}
            except Exception as exc:
                existing = {"status": "partial", "status_reason": "existing draft unreadable: " + str(exc)}
        try:
            data = _load_source(args.source, args.table, args.query)
            has_mode = bool((args.outcome and args.group) or (args.x and args.y))
            chart_path = None
            if has_mode and not args.no_chart:
                chart_path = args.chart or str((Path(args.output).resolve().parent if args.cmd == "execute"
                                                else draft_path.resolve().parent) / "chart.png")
            draft = build_analysis_draft(
                data, existing, args.outcome, args.group, args.paired, args.pair_id,
                args.x, args.y, args.correlation_method, args.posthoc, chart_path)
            snapshot = draft_path.resolve().parent / "run_input_snapshot.json"
            if snapshot != Path(args.source).resolve():
                _write_json(snapshot, data)
            _write_json(draft_path, draft)
        except Exception as exc:
            draft = dict(existing)
            for stale_key in ("data_summary", "data_preparation", "descriptive_stats", "assumption_checks",
                              "inference", "effect_size", "confidence_intervals", "multiple_comparison",
                              "interpretation", "charts", "evidence"):
                draft.pop(stale_key, None)
            draft["status"] = "partial"
            prior = draft.get("status_reason")
            draft["status_reason"] = "; ".join(([str(prior)] if prior else []) + [args.cmd + " failed: " + str(exc)])
            try:
                _write_json(draft_path, draft)
            except Exception as write_exc:
                print(args.cmd + " failed: " + str(exc) + "; draft write failed: " + str(write_exc), file=sys.stderr)
                return 1
        if args.cmd == "run":
            print(json.dumps(draft, ensure_ascii=False, indent=2, allow_nan=False))
            return 0 if draft.get("status") == "success" else 2
        try:
            result = finalize_result(args.case, str(draft_path), args.output)
        except Exception as exc:
            print("execute finalize failed: " + str(exc), file=sys.stderr)
            return 1
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result.get("status") == "success" else 2

    def emit(obj):
        s = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
        if args.out == "-":
            print(s)
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(s + "\n")

    try:
        result = None
        if args.cmd == "read-db":
            result = read_db(args.db, args.table, args.query)
        elif args.cmd == "read-table":
            result = _load_source(args.file)
        elif args.cmd == "describe":
            d = load_json(args.json)
            result = {"descriptive_stats": describe_dataset(d), "data_preparation": quality_audit(d),
                      "meta": d.get("meta", {}), "scipy_available": _HAVE_SCIPY}
        elif args.cmd == "compare":
            d = load_json(args.json)
            if args.paired:
                names, groups, pairing = paired_groups(d, args.outcome, args.group, args.pair_id)
                result = two_group_compare(groups[0], groups[1], paired=True)
                result["groups"] = {str(names[0]): "A", str(names[1]): "B"}
                result["group_names"] = names
                result["groups_compared"] = names
                result["pairing"] = pairing
            else:
                if args.pair_id:
                    raise ValueError("--pair-id is only valid with --paired")
                names, groups, excluded = independent_groups(d, args.outcome, args.group)
                if len(groups) == 2:
                    result = two_group_compare(groups[0], groups[1])
                    result["groups"] = {str(names[0]): "A", str(names[1]): "B"}
                else:
                    result = multi_group_compare(groups)
                    result["groups"] = {str(names[i]): "group" + str(i) for i in range(len(groups))}
                result["group_names"] = names
                result["groups_compared"] = names
                result["excluded_rows"] = excluded
            result["scipy_available"] = _HAVE_SCIPY
        elif args.cmd == "posthoc":
            d = load_json(args.json)
            names, groups, excluded = independent_groups(d, args.outcome, args.group)
            if args.main_result:
                primary = load_json(args.main_result)
            else:
                primary = two_group_compare(groups[0], groups[1]) if len(groups) == 2 else multi_group_compare(groups)
            result = posthoc_tests(groups, names, args.method, args.level, primary=primary)
            result["primary_result"] = primary
            result["excluded_rows"] = excluded
        elif args.cmd == "correlate":
            d = load_json(args.json)
            result = correlate(d["columns"][args.x], d["columns"][args.y], args.method)
        elif args.cmd == "categorical":
            d = load_json(args.json)
            result = categorical_test(d["columns"][args.col1], d["columns"][args.col2])
        elif args.cmd == "chart":
            d = load_json(args.json)
            result = create_chart(d, args.output, args.outcome, args.group, args.x, args.y)
        emit(result)
        if isinstance(result, dict) and (result.get("status") == "unavailable" or result.get("test") == "unavailable"):
            return 2
        return 0
    except Exception as exc:
        print(args.cmd + " failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
