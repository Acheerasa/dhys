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
  finalize     --case case.json --draft result_draft.json --output result.json

诊断命令不会自动写 /app/output/result.json；只有 finalize 写最终结果。

data.json 结构：{"columns": {col: [..]}, "meta": {source, n_rows}}
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import math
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
    """Return float or None (missing/unparseable)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().replace(",", "")
    if s.lower() in MISSING:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def numeric_series(values):
    return [to_float(v) for v in values if to_float(v) is not None]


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
    n = len(xs)
    if n < 3:
        return None
    m = mean(xs)
    s = sd(xs)
    if not s:
        return None
    return (sum((x - m) ** 3 for x in xs) / n) / (s ** 3)


def kurtosis(xs):
    n = len(xs)
    if n < 4:
        return None
    m = mean(xs)
    s = sd(xs)
    if not s:
        return None
    return (sum((x - m) ** 4 for x in xs) / n) / (s ** 4) - 3


def describe_column(values):
    nums = numeric_series(values)
    n = len(values)
    missing = sum(1 for v in values if is_missing(v))
    res = {
        "n": n,
        "n_numeric": len(nums),
        "missing": missing,
        "missing_rate": round(missing / n, 4) if n else 0,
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


def magnitude_d(d):
    a = abs(d)
    return "small" if a < 0.5 else ("medium" if a < 0.8 else "large")


def two_group_compare(x1, x2, paired=False):
    """Compare groups without treating unavailable assumptions as rejections."""
    out = {"n": [len(x1), len(x2)]}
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
            out.update({"test": "paired t", "statistic": float(t), "df": n1 - 1, "p": float(p)})
        elif sh["status"] == "rejects" and _HAVE_SCIPY:
            try:
                w, p = st.wilcoxon(x1, x2)
                out.update({"test": "Wilcoxon signed-rank", "statistic": float(w), "p": float(p)})
            except Exception as exc:
                out.update({"test": "unavailable", "p": None, "status": "unavailable", "reason": str(exc)})
        d = mean(diffs) / sd(diffs) if sd(diffs) not in (None, 0) else None
        out["effect_size"] = {"type": "Cohen's dz", "value": round(d, 4) if d is not None else None,
                              "magnitude": magnitude_d(d) if d is not None else None}
        out["mean_difference"] = mean(diffs)
        out["mean_difference_ci"] = mean_ci(diffs)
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
                    "statistic": float(t), "df": df, "p": float(p)})
        if lev["status"] == "unavailable":
            out["method_note"] = "variance homogeneity unavailable; Welch test used without assuming equal variances"
    elif statuses == {"rejects"} or "rejects" in statuses:
        if _HAVE_SCIPY:
            try:
                u, p = st.mannwhitneyu(x1, x2, alternative="two-sided")
                out.update({"test": "Mann-Whitney U", "statistic": float(u), "p": float(p)})
            except Exception as exc:
                out.update({"test": "unavailable", "p": None, "status": "unavailable", "reason": str(exc)})
    if out.get("p") is not None and not math.isfinite(out["p"]):
        out.update({"test": "unavailable", "statistic": None, "p": None,
                    "status": "unavailable", "reason": "non-finite test result"})

    d = cohens_d(x1, x2)
    g = hedges_g(x1, x2)
    estimate = g if g is not None else d
    ci = d_ci(x1, x2, d=estimate) if estimate is not None else None
    out["effect_size"] = {
        "type": "Hedges' g" if g is not None else "Cohen's d",
        "value": round(g, 4) if g is not None else (round(d, 4) if d is not None else None),
        "cohens_d": round(d, 4) if d is not None else None,
        "ci": [round(v, 4) for v in ci] if ci is not None else None,
        "ci_method": "normal approximation for the reported Hedges' g" if g is not None else "normal approximation for Cohen's d",
        "magnitude": magnitude_d(estimate) if estimate is not None else None,
    }
    cis = [mean_ci(x1), mean_ci(x2)]
    out["mean_ci"] = [{"mean": round(mean(group), 4),
                       "ci": [round(v, 4) for v in ci] if ci else None,
                       "level": 0.95, "method": "Student t inverse CDF"}
                      for group, ci in zip((x1, x2), cis)]
    out["direction"] = "A > B" if mean(x1) > mean(x2) else ("A < B" if mean(x1) < mean(x2) else "A = B")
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
    out = {}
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
                    "df": [k - 1, sum(len(g) for g in groups) - k], "p": float(p)})
    elif statuses == {"supports"}:
        out.update(welch_anova(groups))
        if lev["status"] == "unavailable":
            out["method_note"] = "variance homogeneity unavailable; Welch ANOVA used without assuming equal variances"
    elif _HAVE_SCIPY:
        try:
            H, p = st.kruskal(*groups)
            out.update({"test": "Kruskal-Wallis", "statistic": float(H), "df": k - 1, "p": float(p)})
        except Exception as exc:
            out.update({"test": "unavailable", "p": None, "status": "unavailable", "reason": str(exc)})
    if out.get("p") is not None and not math.isfinite(out["p"]):
        out.update({"test": "unavailable", "statistic": None, "p": None,
                    "status": "unavailable", "reason": "non-finite test result"})

    allv = [v for g in groups for v in g]
    grand = mean(allv)
    ss_between = sum(len(g) * (mean(g) - grand) ** 2 for g in groups)
    ss_total = sum((v - grand) ** 2 for v in allv)
    eta2 = ss_between / ss_total if ss_total else None
    magnitude = None if eta2 is None else ("negligible" if eta2 == 0 else
                "small" if eta2 < 0.06 else "medium" if eta2 < 0.14 else "large")
    out["effect_size"] = {"type": "eta-squared", "value": round(eta2, 4) if eta2 is not None else None,
                          "magnitude": magnitude}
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
    if _HAVE_SCIPY:
        if method == "spearman":
            rho, p = st.spearmanr(x, y)
        else:
            rho, p = st.pearsonr(x, y)
        return {**base, "r": float(rho), "p": float(p)}
    if method == "spearman":
        rx, ry = _rank_avg(x), _rank_avg(y)
        r = _pearson_r(rx, ry)
        note = "stdlib average ranks; t-approximation p-value"
    else:
        r = _pearson_r(x, y)
        note = "stdlib Pearson coefficient; exact beta/t p-value"
    p = _corr_pvalue(r, n)
    return {**base, "r": r, "p": p, "method_note": note}


def independent_groups(data, outcome, group):
    cols = data["columns"]
    if outcome not in cols or group not in cols:
        raise ValueError("outcome or group column not found")
    outcomes, group_values = cols[outcome], cols[group]
    if len(outcomes) != len(group_values):
        raise ValueError("outcome and group columns must have equal lengths")
    groups_map, excluded = {}, []
    for i, (g, raw) in enumerate(zip(group_values, outcomes)):
        value = to_float(raw)
        if is_missing(g) or value is None or not math.isfinite(value):
            excluded.append({"row_index": i, "source_row": i + 2, "group": g, "outcome": raw})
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
    for i, (pid, g, raw) in enumerate(zip(pair_values, group_values, outcomes)):
        if is_missing(pid):
            raise ValueError("missing pair_id at source row " + str(i + 2))
        if is_missing(g):
            raise ValueError("missing group at source row " + str(i + 2))
        pid = str(pid).strip()
        if g not in names:
            names.append(g)
        pairs.setdefault(pid, {})
        if g in pairs[pid]:
            raise ValueError("duplicate pair_id/group at source row " + str(i + 2))
        pairs[pid][g] = {"value": to_float(raw), "source_row": i + 2, "raw": raw}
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


def posthoc_tests(groups, names, method="holm", level=0.95):
    if len(groups) < 2:
        raise ValueError("posthoc requires at least two groups")
    if not 0 < level < 1:
        raise ValueError("level must be between 0 and 1")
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
                return {"method": "Tukey HSD", "status": "success", "level": level,
                        "results": pairwise, "implementation": "scipy.stats.tukey_hsd"}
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
                         "adjusted_p": float(result.pvalues[k]), "ci": [float(result.confint[k][0]), float(result.confint[k][1])]}
                        for k in range(len(result.pvalues))]
            return {"method": "Tukey HSD", "status": "success", "level": level,
                    "results": pairwise, "implementation": "statsmodels pairwise_tukeyhsd"}
        except Exception as exc:
            reason = "Tukey unavailable in SciPy/statsmodels: " + str(exc)
            if scipy_error:
                reason = "SciPy Tukey failed: " + scipy_error + "; statsmodels failed: " + str(exc)
            return {"method": "Tukey HSD", "status": "unavailable", "results": [], "reason": reason}
    if method not in {"holm", "bonferroni"}:
        raise ValueError("method must be holm, bonferroni, or tukey")
    pairwise = []
    for i in range(len(groups)):
        for j in range(i + 1, len(groups)):
            a, b = groups[i], groups[j]
            item = {"group1": names[i], "group2": names[j], "test": "Welch t",
                    "n": [len(a), len(b)]}
            if len(a) < 2 or len(b) < 2 or variance(a) in (None, 0) or variance(b) in (None, 0):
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
            "pairwise_test": "Welch t (unadjusted); p-values adjusted across available pairwise tests",
            "n_adjusted": sum(r.get("p") is not None for r in pairwise), "results": pairwise}


# ---------------- data loading ----------------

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
    rows = [r for r in reader if any(c.strip() for c in r)]
    if not rows:
        return {"columns": {}, "meta": {"source": path, "n_rows": 0}}
    headers = [h.strip() for h in rows[0]]
    cols = {h: [] for h in headers}
    for r in rows[1:]:
        for i, h in enumerate(headers):
            cols[h].append(r[i].strip() if i < len(r) else "")
    return {"columns": cols, "meta": {"source": path, "n_rows": len(rows) - 1}}


def read_db(path, table=None, query=None):
    con = sqlite3.connect(path)
    cur = con.cursor()
    if query:
        cur.execute(query)
    else:
        if not table:
            t = cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            table = t[0][0] if t else None
        cur.execute(f"SELECT * FROM {table}")
    headers = [d[0] for d in cur.description]
    rows = cur.fetchall()
    con.close()
    cols = {h: [r[i] for r in rows] for i, h in enumerate(headers)}
    return {"columns": cols, "meta": {"source": path, "table": table, "n_rows": len(rows)}}


def load_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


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

    p = sub.add_parser("posthoc", help="Tukey HSD or Holm/Bonferroni-adjusted pairwise Welch tests")
    p.add_argument("json"); p.add_argument("--outcome", required=True); p.add_argument("--group", required=True)
    p.add_argument("--method", choices=["tukey", "holm", "bonferroni"], default="holm")
    p.add_argument("--level", type=float, default=0.95); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("correlate")
    p.add_argument("json"); p.add_argument("--x", required=True); p.add_argument("--y", required=True)
    p.add_argument("--method", choices=["pearson", "spearman"], default="pearson"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("categorical")
    p.add_argument("json"); p.add_argument("--col1", required=True); p.add_argument("--col2", required=True)
    p.add_argument("-o", "--out", default="-")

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
            result = load_json(args.file) if args.file.endswith(".json") else read_csv(args.file)
        elif args.cmd == "describe":
            d = load_json(args.json)
            res = {col: describe_column(vals) for col, vals in d["columns"].items()}
            result = {"descriptive_stats": res, "meta": d.get("meta", {}), "scipy_available": _HAVE_SCIPY}
        elif args.cmd == "compare":
            d = load_json(args.json)
            if args.paired:
                names, groups, pairing = paired_groups(d, args.outcome, args.group, args.pair_id)
                result = two_group_compare(groups[0], groups[1], paired=True)
                result["groups"] = {names[0]: "A", names[1]: "B"}
                result["pairing"] = pairing
            else:
                if args.pair_id:
                    raise ValueError("--pair-id is only valid with --paired")
                names, groups, excluded = independent_groups(d, args.outcome, args.group)
                if len(groups) == 2:
                    result = two_group_compare(groups[0], groups[1])
                    result["groups"] = {names[0]: "A", names[1]: "B"}
                else:
                    result = multi_group_compare(groups)
                    result["groups"] = {names[i]: "group" + str(i) for i in range(len(groups))}
                result["excluded_rows"] = excluded
            result["scipy_available"] = _HAVE_SCIPY
        elif args.cmd == "posthoc":
            d = load_json(args.json)
            names, groups, excluded = independent_groups(d, args.outcome, args.group)
            result = posthoc_tests(groups, names, args.method, args.level)
            result["excluded_rows"] = excluded
        elif args.cmd == "correlate":
            d = load_json(args.json)
            result = correlate(d["columns"][args.x], d["columns"][args.y], args.method)
        elif args.cmd == "categorical":
            d = load_json(args.json)
            result = categorical_test(d["columns"][args.col1], d["columns"][args.col2])
        emit(result)
        if isinstance(result, dict) and (result.get("status") == "unavailable" or result.get("test") == "unavailable"):
            return 2
        return 0
    except Exception as exc:
        print(args.cmd + " failed: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
