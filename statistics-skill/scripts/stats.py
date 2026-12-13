#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""statistical-analysis 的确定性统计助手。

用 SciPy（scipy.stats）做准确的正态性/方差齐性检验与 p 值；SciPy 不可用时
降级为纯标准库近似并在输出中声明 method_note。绝不静默处理缺失/异常/重复：
本脚本只做计算与标注，缺失值默认跳过并在口径里说明。

子命令：
  read-db      <db> --table T | --query SQL   -> 读 SQLite 为 data.json
  read-table   <csv|json>                     -> 读表为 data.json
  describe     data.json                       -> 逐列描述统计
  compare      data.json --outcome C --group G [--paired]  -> 两组/多组比较(含假设检验、效应量、CI)
  correlate    data.json --x C1 --y C2 [--method pearson|spearman]
  categorical  data.json --col1 A --col2 B    -> 卡方/Fisher + Cramér's V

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


MISSING = {"", "-", ".", "na", "n/a", "nan", "null", "none", "nil", "missing",
           "-999", "-9999", "9999", "未检出", "未检测", "低于检出限", "nd", "nq"}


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
            "sd": round(sd(nums), 6),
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
    if _HAVE_SCIPY and len(xs) >= 3 and len(xs) <= 5000:
        W, p = st.shapiro(xs)
        return {"method": "Shapiro-Wilk", "W": float(W), "p": float(p),
                "conclusion": "不拒绝正态" if p >= 0.05 else "拒绝正态(非正态)"}
    # stdlib fallback: report skewness-based rough note, no p-value
    return {"method": "Shapiro-Wilk(不可用,SciPy缺失)", "W": None, "p": None,
            "conclusion": "无法检验", "method_note": "scipy unavailable; normality not formally tested"}


def levene_test(groups):
    if _HAVE_SCIPY and len(groups) >= 2:
        try:
            stat, p = st.levene(*groups, center="median")
            return {"method": "Levene(median)", "stat": float(stat), "p": float(p),
                    "conclusion": "方差齐" if p >= 0.05 else "方差不齐"}
        except Exception:
            pass
    return {"method": "Levene(不可用)", "stat": None, "p": None, "conclusion": "无法检验"}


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
    if n < 2:
        return None
    m, s = mean(xs), sd(xs)
    if s is None:
        return None
    t = 1.96 if n >= 30 else _t_critical(n - 1, level)
    se = s / math.sqrt(n)
    return [m - t * se, m + t * se]


def _t_critical(df, level=0.95):
    # small lookup for common df (two-sided)
    alpha = 1 - level
    table = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447,
             7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228, 15: 2.131, 20: 2.086,
             30: 2.042, 40: 2.021, 60: 2.000, 120: 1.980}
    if df in table:
        return table[df]
    return table[min(table, key=lambda k: abs(k - df))]


def _norm_cdf(z):
    """标准正态 CDF（Abramowitz-Stegun erf 近似）。"""
    t = 1.0 / (1.0 + 0.2316419 * abs(z))
    d = 0.3989422804014327 * math.exp(-z * z / 2.0)
    p = 1.0 - d * t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))))
    return p if z >= 0 else 1.0 - p


def _betacf(a, b, x):
    MAXIT, EPS, FPMIN = 200, 3e-7, 1e-300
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
    return 2.0 * (1.0 - _t_cdf(abs(t), df))


def _chisq_pvalue(chi2, df):
    """Wilson-Hilferty 近似（df>=1）。"""
    if df <= 0 or chi2 <= 0:
        return 1.0
    z = ((chi2 / df) ** (1.0 / 3.0) - (1.0 - 2.0 / (9.0 * df))) / math.sqrt(2.0 / (9.0 * df))
    return 2.0 * (1.0 - _norm_cdf(abs(z))) if z >= 0 else 1.0


def _f_pvalue(F, df1, df2):
    """F 分布 p 值（经不完全 beta）。"""
    if F <= 0 or df1 <= 0 or df2 <= 0:
        return 1.0
    x = df1 * F / (df1 * F + df2)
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
    """Full two-group comparison: assumptions -> test -> effect size -> CI."""
    out = {}
    n1, n2 = len(x1), len(x2)
    out["n"] = [n1, n2]
    if paired:
        diffs = [a - b for a, b in zip(x1, x2)]
        sh = shapiro_test(diffs)
        out["assumption_normality"] = sh
        if _HAVE_SCIPY:
            if sh["conclusion"].startswith("不拒绝"):
                t, p = st.ttest_rel(x1, x2)
                out["test"] = "paired t"; out["statistic"] = float(t); out["df"] = n1 - 1; out["p"] = float(p)
            else:
                try:
                    w, p = st.wilcoxon(x1, x2)
                    out["test"] = "Wilcoxon signed-rank"; out["statistic"] = float(w); out["p"] = float(p)
                except Exception:
                    out["test"] = "Wilcoxon(不可用)"; out["p"] = None
        else:
            out["test"] = "paired t(近似,scipy缺失)"
            dmean = mean(diffs); s = sd(diffs) or 1.0
            t = dmean / (s / math.sqrt(n1))
            out["statistic"] = round(t, 4); out["df"] = n1 - 1
            out["p"] = round(_t_pvalue(t, n1 - 1), 6)
            out["method_note"] = "scipy unavailable; stdlib t approx"
        d = mean(diffs) / (sd(diffs) or 1.0)
        out["effect_size"] = {"type": "Cohen's dz", "value": round(d, 4), "magnitude": magnitude_d(d)}
        return out

    sh1, sh2 = shapiro_test(x1), shapiro_test(x2)
    lev = levene_test([x1, x2])
    out["assumption_normality"] = [sh1, sh2]
    out["assumption_variance_homogeneity"] = lev
    normal = sh1["conclusion"].startswith("不拒绝") and sh2["conclusion"].startswith("不拒绝")
    equal_var = lev["conclusion"] == "方差齐"
    if _HAVE_SCIPY:
        if normal and equal_var:
            t, p = st.ttest_ind(x1, x2, equal_var=True)
            out["test"] = "Student's t"; out["statistic"] = float(t); out["df"] = n1 + n2 - 2; out["p"] = float(p)
        elif normal and not equal_var:
            t, p = st.ttest_ind(x1, x2, equal_var=False)
            out["test"] = "Welch's t"; out["statistic"] = float(t); out["df"] = round(float(t) if False else _welch_df(x1, x2), 2); out["p"] = float(p)
        else:
            try:
                u, p = st.mannwhitneyu(x1, x2, alternative="two-sided")
                out["test"] = "Mann-Whitney U"; out["statistic"] = float(u); out["p"] = float(p)
            except Exception:
                out["test"] = "Mann-Whitney U(不可用)"; out["p"] = None
    else:
        if normal:
            if equal_var:
                sp = math.sqrt(((n1 - 1) * variance(x1) + (n2 - 1) * variance(x2)) / (n1 + n2 - 2))
                t = (mean(x1) - mean(x2)) / (sp * math.sqrt(1 / n1 + 1 / n2))
                out["test"] = "Student's t(近似)"; out["statistic"] = round(t, 4); out["df"] = n1 + n2 - 2
                out["p"] = round(_t_pvalue(t, n1 + n2 - 2), 6)
            else:
                s1, s2 = variance(x1), variance(x2)
                t = (mean(x1) - mean(x2)) / math.sqrt(s1 / n1 + s2 / n2)
                dfw = _welch_df(x1, x2) or (n1 + n2 - 2)
                out["test"] = "Welch's t(近似)"; out["statistic"] = round(t, 4); out["df"] = round(dfw, 2)
                out["p"] = round(_t_pvalue(t, dfw), 6)
        else:
            U, nn1, nn2 = _mann_whitney_u(x1, x2)
            out["test"] = "Mann-Whitney U(近似)"; out["statistic"] = round(U, 4)
            out["p"] = round(_mannwhitney_pvalue(U, nn1, nn2), 6)
        out["method_note"] = "scipy unavailable; stdlib approx"

    d = cohens_d(x1, x2)
    g = hedges_g(x1, x2)
    out["effect_size"] = {
        "type": "Hedges' g" if g is not None else "Cohen's d",
        "value": round(g, 4) if g is not None else (round(d, 4) if d is not None else None),
        "cohens_d": round(d, 4) if d is not None else None,
        "ci": [round(v, 4) for v in d_ci(x1, x2)] if d is not None else None,
        "magnitude": magnitude_d(d) if d is not None else None,
    }
    out["mean_ci"] = [{"mean": round(mean(x1), 4), "ci": [round(v, 4) for v in mean_ci(x1)] if mean_ci(x1) else None},
                      {"mean": round(mean(x2), 4), "ci": [round(v, 4) for v in mean_ci(x2)] if mean_ci(x2) else None}]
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


def multi_group_compare(groups):
    out = {}
    sh = [shapiro_test(g) for g in groups]
    lev = levene_test(groups)
    out["assumption_normality"] = sh
    out["assumption_variance_homogeneity"] = lev
    normal = all(s["conclusion"].startswith("不拒绝") for s in sh)
    equal_var = lev["conclusion"] == "方差齐"
    if _HAVE_SCIPY:
        if normal and equal_var:
            F, p = st.f_oneway(*groups)
            out["test"] = "one-way ANOVA"; out["statistic"] = float(F); out["p"] = float(p)
        else:
            try:
                H, p = st.kruskal(*groups)
                out["test"] = "Kruskal-Wallis"; out["statistic"] = float(H); out["p"] = float(p)
            except Exception:
                out["test"] = "Kruskal-Wallis(不可用)"; out["p"] = None
    else:
        if normal and equal_var:
            k = len(groups)
            allv = [v for g in groups for v in g]
            grand = mean(allv)
            ss_between = sum(len(g) * (mean(g) - grand) ** 2 for g in groups)
            ss_within = sum((v - mean(g)) ** 2 for g in groups for v in g)
            df1 = k - 1; df2 = len(allv) - k
            F = (ss_between / df1) / (ss_within / df2) if ss_within > 0 else None
            out["test"] = "one-way ANOVA(近似)"; out["statistic"] = round(F, 4) if F is not None else None
            out["p"] = round(_f_pvalue(F, df1, df2), 6) if F is not None else None
        else:
            k = len(groups)
            H = _kruskal_h(groups)
            out["test"] = "Kruskal-Wallis(近似)"; out["statistic"] = round(H, 4)
            out["p"] = round(_chisq_pvalue(H, k - 1), 6)
        out["method_note"] = "scipy unavailable; stdlib approx"

    # eta-squared
    allv = [v for g in groups for v in g]
    grand = mean(allv)
    ss_between = sum(len(g) * (mean(g) - grand) ** 2 for g in groups)
    ss_total = sum((v - grand) ** 2 for v in allv)
    eta2 = ss_between / ss_total if ss_total else None
    out["effect_size"] = {"type": "eta-squared", "value": round(eta2, 4) if eta2 is not None else None,
                          "magnitude": "small" if eta2 and eta2 < 0.06 else ("medium" if eta2 and eta2 < 0.14 else "large")}
    return out


def categorical_test(a, b):
    # build contingency table
    cats = sorted(set(a) | set(b))
    idx = {c: i for i, c in enumerate(cats)}
    table = [[0] * len(cats) for _ in range(len(cats))]
    for x, y in zip(a, b):
        table[idx[x]][idx[y]] += 1
    n = sum(sum(r) for r in table)
    out = {"categories": cats, "contingency": table}
    if _HAVE_SCIPY:
        chi2, p, dof, expected = st.chi2_contingency(table)
        out["test"] = "chi-square"; out["statistic"] = float(chi2); out["df"] = int(dof); out["p"] = float(p)
        min_expected = min(min(r) for r in expected)
        if min_expected < 5:
            try:
                od, p_f = st.fisher_exact([[table[0][0], table[0][1]], [table[1][0], table[1][1]]]) if len(cats) == 2 else (None, None)
                if od is not None:
                    out["test"] = "Fisher exact"; out["statistic"] = float(od); out["p"] = float(p_f)
            except Exception:
                pass
    else:
        row_sums = [sum(r) for r in table]
        col_sums = [sum(table[i][j] for i in range(len(cats))) for j in range(len(cats))]
        chi2 = 0.0
        for i in range(len(cats)):
            for j in range(len(cats)):
                e = row_sums[i] * col_sums[j] / n if n else 0
                if e > 0:
                    chi2 += (table[i][j] - e) ** 2 / e
        df = (len(cats) - 1) * (len(cats) - 1)
        out["test"] = "chi-square(近似)"; out["statistic"] = round(chi2, 4); out["df"] = df
        out["p"] = round(_chisq_pvalue(chi2, df), 6) if df > 0 else None
        out["method_note"] = "scipy unavailable; stdlib approx"
    r, c = len(cats), len(cats)
    v = math.sqrt((out.get("statistic") or 0) / (n * min(r - 1, c - 1))) if n and min(r - 1, c - 1) > 0 else None
    out["effect_size"] = {"type": "Cramér's V", "value": round(v, 4) if v is not None else None,
                          "magnitude": "small" if v and v < 0.3 else ("medium" if v and v < 0.5 else "large")}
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
    x = numeric_series(xs); y = numeric_series(ys)
    n = min(len(x), len(y))
    x, y = x[:n], y[:n]
    if _HAVE_SCIPY:
        if method == "spearman":
            rho, p = st.spearmanr(x, y)
        else:
            rho, p = st.pearsonr(x, y)
        return {"method": method, "r": float(rho), "p": float(p), "n": n}
    # stdlib fallback
    if method == "spearman":
        rx, ry = _rank_avg(x), _rank_avg(y)
        r = _pearson_r(rx, ry)
        p = _corr_pvalue(r, n)
        return {"method": "spearman", "r": round(r, 6) if r is not None else None,
                "p": round(p, 6) if p is not None else None, "n": n, "method_note": "scipy unavailable; stdlib rank approx"}
    r = _pearson_r(x, y)
    p = _corr_pvalue(r, n)
    return {"method": "pearson", "r": round(r, 6) if r is not None else None,
            "p": round(p, 6) if p is not None else None, "n": n, "method_note": "scipy unavailable; stdlib t approx"}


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


def _read_case_id():
    import os, json as _json
    for p in ("/input/case.json", "/app/input/case.json"):
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    return _json.load(fh).get("case_id")
            except Exception:
                pass
    return None


def _write_result_json(result, out_dir, case_id=None):
    """把脚本的真实输出写进 result.json，保证 result 来自真实执行。"""
    import os, json as _json
    rid = case_id or _read_case_id()
    res = {"case_id": rid}
    if isinstance(result, dict):
        res.update(result)
    else:
        res["output"] = result
    res.setdefault("status", "success")
    if res.get("status") != "success" and "status_reason" not in res:
        res["status_reason"] = res.get("status_reason") or res.get("error") or ""
    p = os.path.join(out_dir, "result.json")
    try:
        os.makedirs(out_dir, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            _json.dump(res, fh, ensure_ascii=False, indent=2)
    except Exception:
        try:
            p = os.path.join(os.getcwd(), "result.json")
            with open(p, "w", encoding="utf-8") as fh:
                _json.dump(res, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass
    return p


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
    p.add_argument("--paired", action="store_true"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("correlate")
    p.add_argument("json"); p.add_argument("--x", required=True); p.add_argument("--y", required=True)
    p.add_argument("--method", choices=["pearson", "spearman"], default="pearson"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("categorical")
    p.add_argument("json"); p.add_argument("--col1", required=True); p.add_argument("--col2", required=True)
    p.add_argument("-o", "--out", default="-")

    args = ap.parse_args(argv)

    def emit(obj):
        s = json.dumps(obj, ensure_ascii=False, indent=2)
        if args.out == "-":
            print(s)
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(s)

    result = None
    if args.cmd == "read-db":
        result = read_db(args.db, args.table, args.query)
        emit(result)
    elif args.cmd == "read-table":
        result = load_json(args.file) if args.file.endswith(".json") else read_csv(args.file)
        emit(result)
    elif args.cmd == "describe":
        d = load_json(args.json)
        res = {col: describe_column(vals) for col, vals in d["columns"].items()}
        result = {"descriptive_stats": res, "meta": d.get("meta", {}), "scipy_available": _HAVE_SCIPY}
        emit(result)
    elif args.cmd == "compare":
        d = load_json(args.json)
        cols = d["columns"]
        outcome = cols[args.outcome]
        group_col = cols[args.group]
        groups_map = {}
        for g, v in zip(group_col, outcome):
            f = to_float(v)
            if f is not None:
                groups_map.setdefault(g, []).append(f)
        groups = list(groups_map.values())
        names = list(groups_map.keys())
        if len(groups) == 2:
            res = two_group_compare(groups[0], groups[1], paired=args.paired)
            res["groups"] = {names[0]: "A", names[1]: "B"}
        elif len(groups) >= 3:
            res = multi_group_compare(groups)
            res["groups"] = {names[i]: f"group{i}" for i in range(len(groups))}
        else:
            res = {"error": "need >=2 groups"}
        res["scipy_available"] = _HAVE_SCIPY
        result = res
        emit(res)
    elif args.cmd == "correlate":
        d = load_json(args.json)
        result = correlate(d["columns"][args.x], d["columns"][args.y], args.method)
        emit(result)
    elif args.cmd == "categorical":
        d = load_json(args.json)
        result = categorical_test(d["columns"][args.col1], d["columns"][args.col2])
        emit(result)
    _write_result_json(result or {}, "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
