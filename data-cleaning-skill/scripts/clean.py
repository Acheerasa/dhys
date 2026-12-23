#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scientific-data-cleaner 的确定性清洗助手（纯 Python 标准库，无第三方依赖）。

子命令：
  infer        <file>  自动探测编码/分隔符并把表解析为 JSON（{headers, rows, meta}）
  numbers      <json>  把文本列解析成数值，报告解析失败与哨兵值
  outliers     <json>  对数值列做 IQR / MAD 异常诊断，输出 flags
  dedup        <json>  报告重复；仅显式 --keep 时合并
  report       <json>  从清洗后数据生成字段级质量报告
  run          <csv> --rules R --cleaned C --report Q  按明确规则端到端清洗
  execute      --workorder W  从显式 JSON 工作单完成 run、草稿与 finalize
  finalize     --case case.json --draft result_draft.json --output result.json

诊断命令不会自动写 /app/output/result.json；只有 finalize 写最终结果。

设计原则：
  - 不插补缺失/无效值，只标注；
  - 单位/编码转换留映射，不静默丢精度；
  - 每次运行确定性、可复跑，产物可逐字段核对。
"""

from __future__ import annotations

import argparse
import codecs
import csv
import hashlib
import io
import json
import math
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

# Only blank values are missing without a data dictionary. Even familiar tokens
# such as "NA", "ND", "-", "." and "null" can be real categorical strings;
# every non-blank missing sentinel therefore requires an explicit field rule.
MISSING_TOKENS = set()
CENSORED_TOKENS = {"<lod", "未检出", "低于检出限"}
NOT_MEASURED_TOKENS = {"未检测", "未报告", "not measured", "not_measured"}
UNIT_RE = r"(?:mg/L|ug/L|µg/L|μg/L|g/L|mg/ml|ng/ml|%|‰|kg|g|mg|µg|μg|ng|pg|mol|M|mM|uM|µM|μM|s|min|h|day|d)"

# 常见 mojibake 修复表：UTF-8 字节被误读为 Latin-1/Windows-1252 的显示。
_MOJIBAKE = {
    "\u00c2\u00b5": "\u00b5",   # Âµ -> µ
    "\u00c3\u00a9": "\u00e9",   # Ã© -> é
    "\u00c3\u00a8": "\u00e8",   # Ã¨ -> è
    "\u00c3\u00a7": "\u00e7",   # Ã§ -> ç
    "\u00c3\u00b6": "\u00f6",   # Ã¶ -> ö
    "\u00c3\u00bc": "\u00fc",   # Ã¼ -> ü
    "\u00c3\u00a4": "\u00e4",   # Ã¤ -> ä
    "\u00c3\u00a5": "\u00e5",   # Ã¥ -> å
    "\u00e2\u0080\u0093": "\u2013",  # â€“ -> –
    "\u00e2\u0080\u0094": "\u2014",  # â€” -> —
    "\u00e2\u0080\u0099": "\u2019",  # â€™ -> '
    "\u00e2\u0080\u009c": "\u201c",  # â€œ -> “
    "\u00e2\u0080\u009d": "\u201d",  # â€ -> ”
    "\u00e2\u0080\u00b0": "\u2030",  # â€° -> ‰
    "\u00c2\u00b0": "\u00b0",   # Â° -> °
    "\u00c2\u00b1": "\u00b1",   # Â± -> ±
    "\u00ce\u00b2": "\u03b2",   # Î² -> β
    "\u00ce\u00bc": "\u03bc",   # Î¼ -> μ
    "\u00cf\u0083": "\u03c3",   # Ïƒ -> σ
    "\u00cf\u0086": "\u03c6",   # Ï† -> φ
    "\u00e2\u0089\u00a4": "\u2264",  # â‰¤ -> ≤
    "\u00e2\u0089\u00a5": "\u2265",  # â‰¥ -> ≥
}


def fix_mojibake(text: str) -> str:
    if not isinstance(text, str):
        return text
    for bad, good in _MOJIBAKE.items():
        text = text.replace(bad, good)
    return text


def _try_decode(raw: bytes) -> tuple[str, str]:
    """Return (encoding, text) by trying common encodings, preferring no U+FFFD."""
    candidates = ["utf-8-sig", "utf-8", "gb18030", "gbk", "cp1252", "latin-1"]
    best, best_text, best_bad = None, None, 1 << 30
    for enc in candidates:
        try:
            text = raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        bad = text.count("\ufffd")
        # gb18030 almost never fails; penalise a decode that yields many CJK from
        # a non-CJK file is hard, so prefer fewest replacement chars first.
        if bad < best_bad:
            best, best_text, best_bad = enc, text, bad
    if best is None:
        return "latin-1", raw.decode("latin-1", errors="replace")
    return best, best_text


def _detect_delimiter(text: str) -> str:
    lines = [ln for ln in text.splitlines()[:20] if ln.strip()]
    if not lines:
        return ","
    sample = "\n".join(lines)
    cands = [(",", 0), ("\t", 0), (";", 0), ("|", 0)]
    # count delimiters outside double quotes in the sample
    for ch, _ in cands:
        inside = False
        cnt = 0
        for c in sample:
            if c == '"':
                inside = not inside
            elif c == ch and not inside:
                cnt += 1
        cands = [(cc, (cnt if cc == ch else n)) for cc, n in cands]
    counts = {ch: n for ch, n in cands}
    best = max(counts, key=counts.get)
    # no strong signal -> comma
    if counts[best] == 0:
        return ","
    return best


def infer_table(path: str):
    with open(path, "rb") as fh:
        raw = fh.read()
    enc, text = _try_decode(raw)
    delim = _detect_delimiter(text)
    # use csv.Sniffer to refine, fall back to detected delimiter
    try:
        sn = csv.Sniffer()
        d = sn.sniff(text[:4096], delimiters=",\t;|")
        delim = d.delimiter
    except Exception:
        pass
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows = [list(r) for r in reader]
    rows = [r for r in rows if any(c.strip() for c in r)]  # drop fully empty rows
    if not rows:
        return {"headers": [], "rows": [], "meta": {"encoding": enc, "delimiter": delim, "n_rows": 0}}
    headers = [h.strip() for h in rows[0]]
    data = rows[1:]
    return {
        "headers": headers,
        "rows": data,
        "meta": {
            "encoding": enc,
            "delimiter": delim,
            "n_rows": len(data),
            "n_cols": len(headers),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "path": path,
        },
    }


_SCI_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")
_PAREN_NUM = re.compile(r"^\(([+-]?\d+\.?\d*)\)$")
_PCT = re.compile(r"^([+-]?\d+\.?\d*)\s*%$")


def classify_missing(value, field_rule=None):
    """Return missing/censored status without treating numbers as global sentinels.

    field_rule may contain missing_sentinels, censored_sentinels and
    not_measured_sentinels. Explicit sentinels are compared as trimmed strings;
    numeric sentinels therefore act only on fields that declare them.
    """
    rule = field_rule or {}
    raw = "" if value is None else str(value).strip()
    low = raw.lower()
    explicit = {str(v).strip().lower() for v in rule.get("missing_sentinels", [])}
    if raw == "" or low in MISSING_TOKENS or low in explicit:
        return {"status": "missing", "missing": True, "censored": False,
                "reason": "blank_or_declared_missing"}
    censored = CENSORED_TOKENS | {str(v).strip().lower() for v in rule.get("censored_sentinels", [])}
    numeric_bound = re.match(
        r"^<\s*[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?(?:\s*[A-Za-zµμ%‰/]+)?$",
        low,
    )
    if low in censored or numeric_bound:
        return {"status": "censored", "missing": False, "censored": True,
                "reason": "below_limit_of_detection"}
    not_measured = NOT_MEASURED_TOKENS | {str(v).strip().lower() for v in rule.get("not_measured_sentinels", [])}
    if low in not_measured:
        return {"status": "not_measured", "missing": True, "censored": False,
                "reason": "not_measured_or_not_reported"}
    return {"status": "valid", "missing": False, "censored": False, "reason": None}


def parse_number(s, field_rule=None):
    """Return a six-tuple: (ok, value, raw_unit, status, parse_error, raw).

    ``value`` is in the *raw* numeric scale: 12% yields 12 with raw_unit="%";
    no percentage or unit conversion is performed implicitly. Censored values
    never return ok=True, including "<0.01". Existing internal callers consume
    the first two tuple items; reporting callers consume the full metadata.
    """
    raw = s
    classification = classify_missing(s, field_rule)
    if classification["status"] != "valid":
        return (False, None, None, classification["status"], None, raw)
    if isinstance(s, (int, float)) and not isinstance(s, bool):
        value = float(s)
        return (math.isfinite(value), value if math.isfinite(value) else None,
                None, "numeric" if math.isfinite(value) else "parse_error",
                None if math.isfinite(value) else "non_finite_number", raw)
    t = str(s).strip()
    unit = None
    numeric_text = t
    m = re.match(r"^(.+?)\s*(" + UNIT_RE + r")$", t, flags=re.I)
    if m and m.group(1).strip():
        numeric_text, unit = m.group(1).strip(), m.group(2)
    # Validate only the numeric part, so valid "1,234 mg" is accepted while
    # "12,34 mg" remains an explicit error. Never delete invalid punctuation.
    compact = numeric_text.replace(" ", "")
    if "," in compact and not re.match(
            r"^[+-]?(?:\d{1,3}(?:,\d{3})+)(?:\.\d+)?(?:[eE][+-]?\d+)?$", compact):
        return (False, None, unit, "parse_error", "invalid_thousands_separator", raw)
    numeric_text = compact.replace(",", "")
    negative_parentheses = False
    pm = _PAREN_NUM.match(numeric_text)
    if pm:
        numeric_text = pm.group(1)
        negative_parentheses = True
    if not _SCI_NUM.match(numeric_text):
        return (False, None, unit, "parse_error", "not_a_number", raw)
    try:
        value = float(numeric_text)
    except ValueError:
        return (False, None, unit, "parse_error", "not_a_number", raw)
    if negative_parentheses:
        value = -value
    if not math.isfinite(value):
        return (False, None, unit, "parse_error", "non_finite_number", raw)
    return (True, value, unit, "numeric", None, raw)


def detect_outliers_series(values, method="iqr", field_rule=None):
    """Return per-index flags: {idx: {value, flag, reason}} for numeric series."""
    nums = []
    for i, v in enumerate(values):
        ok, nv = parse_number(v, field_rule)[:2]
        if ok and isinstance(nv, float) and not (math.isnan(nv) or math.isinf(nv)):
            nums.append((i, nv))
    if len(nums) < 4:
        return {}
    vs = [n for _, n in nums]
    flags = {}
    if method == "iqr":
        s = sorted(vs)
        q1 = s[len(s) // 4]
        q3 = s[(3 * len(s)) // 4]
        iqr = q3 - q1
        if iqr <= 0:
            return {}
        lo, hi = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        for i, v in nums:
            if v < lo or v > hi:
                flags[i] = {"value": v, "flag": "outlier", "reason": f"outside 1.5*IQR [{lo:.6g},{hi:.6g}]"}
    else:  # MAD robust z
        med = sorted(vs)[len(vs) // 2]
        mad = sorted(abs(v - med) for v in vs)[len(vs) // 2]
        if mad <= 0:
            return {}
        for i, v in nums:
            z = 0.6745 * (v - med) / mad
            if abs(z) > 3.5:
                flags[i] = {"value": v, "flag": "outlier", "reason": f"|robust z|={abs(z):.3g}>3.5"}
    return flags


def normalize_key(s):
    """归一化用于近似去重的主键值。"""
    if s is None:
        return ""
    t = str(s).strip()
    t = t.lower()
    t = re.sub(r"\s+", " ", t)
    # 全角转半角
    t = t.translate(str.maketrans("０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺａｂｃｄｅｆｇｈｉｊｋｌｍｎｏｐｑｒｓｔｕｖｗｘｙｚ",
                                   "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"))
    return t


def dedup_rows(table, keys=None, keep=None, normalize=False, field_rules=None):
    """Report duplicates and merge only when ``keep`` explicitly selects a rule.

    Key comparison is exact unless ``normalize=True`` is explicitly requested.
    keys must all be actual headers. Rows with any blank/missing key are never
    merged. ``keep`` is one of first/last/most_complete; without it the original
    rows are returned unchanged and duplicate groups are only reported.
    Row numbers are source CSV row numbers (header is row 1).
    """
    headers = table["headers"]
    rows = table["rows"]
    keys = list(keys or [])
    field_rules = field_rules or {}
    if not isinstance(normalize, bool):
        raise ValueError("dedup normalize must be true or false")
    missing_headers = [k for k in keys if k not in headers]
    if missing_headers:
        raise ValueError("dedup key columns not found: " + ", ".join(missing_headers))
    if keep not in (None, "first", "last", "most_complete"):
        raise ValueError("keep must be first, last, most_complete, or omitted (report only)")
    kidx = [headers.index(k) for k in keys]
    buckets = OrderedDict()
    invalid_key_rows = []
    for i, row in enumerate(rows):
        if keys:
            key_values = [row[j] if j < len(row) else "" for j in kidx]
            if any(classify_missing(v, field_rules.get(k))["missing"]
                   for v, k in zip(key_values, keys)):
                invalid_key_rows.append(i)
                continue
            signature = tuple(
                normalize_key(v) if normalize else ("" if v is None else str(v))
                for v in key_values
            )
            kind = "key"
        else:
            signature = tuple(row)
            kind = "exact"
        buckets.setdefault((kind, signature), []).append(i)
    groups = []
    merge_by_row = {}
    log = []
    for (kind, signature), indices in buckets.items():
        if len(indices) < 2:
            continue
        if keep == "last":
            retained = indices[-1]
        elif keep == "most_complete":
            # Deterministic: maximum non-missing cells, then earliest source row.
            retained = max(indices, key=lambda i: (
                sum(not classify_missing(v, field_rules.get(h))["missing"]
                    for h, v in zip(headers, rows[i])), -i))
        else:
            retained = indices[0]
        group = {
            "kind": kind,
            "keys": keys,
            "key": list(signature) if keys else None,
            "source_rows": [i + 2 for i in indices],
            "original_row_indices": indices,
            "retained_source_row": retained + 2 if keep else None,
            "action": "merge" if keep else "report_only",
            "keep_rule": keep,
            "normalized": normalize if keys else False,
        }
        groups.append(group)
        if keep:
            for i in indices:
                if i != retained:
                    merge_by_row[i] = retained
                    log.append({"action": "merge_duplicate", "source_row": i + 2,
                                "original_row_index": i, "retained_source_row": retained + 2,
                                "fields": keys or headers, "keys": keys,
                                "old_value": rows[i], "new_value": None,
                                "rule": keep, "reason": "explicit duplicate keep rule"})
    for i in invalid_key_rows:
        log.append({"action": "retain_missing_key", "source_row": i + 2,
                    "original_row_index": i, "fields": keys, "keys": keys, "old_value": rows[i],
                    "new_value": rows[i], "reason": "missing key; duplicate status unresolved"})
    kept = [row for i, row in enumerate(rows) if i not in merge_by_row]
    if not groups and not log:
        log.append({"action": "no_duplicates_found", "affected_rows": 0})
    return kept, groups, log


def row_reconciliation(table, audit=None):
    audit = audit or {}
    raw_rows = audit.get("raw_rows")
    raw = len(raw_rows) if isinstance(raw_rows, list) else audit.get("raw_count", "unreported")
    cleaned = len(table.get("rows", []))
    changes = audit.get("change_log", table.get("change_log", []))
    dropped = sum(1 for c in changes if c.get("action") in {"drop_row", "drop"}) if changes else (0 if audit else "unreported")
    if isinstance(raw, int) and isinstance(dropped, int):
        merged = raw - cleaned - dropped
        if merged < 0:
            merged = "unreported"
    else:
        merged = "unreported"
    return {"raw": raw, "cleaned": cleaned, "dropped": dropped, "merged": merged}


def _numeric_field(rule, values):
    """Use dictionary type first; otherwise require numeric evidence in the column."""
    rule = rule or {}
    data_type = str(rule.get("data_type", "")).strip().lower()
    if data_type in {"text", "string", "categorical", "category", "date", "datetime"}:
        return False
    if data_type in {"numeric", "number", "integer", "int", "float", "decimal"}:
        return True
    if any(k in rule for k in ("source_unit", "target_unit", "value_range", "min", "max")):
        return True
    return any(parse_number(v, rule)[0] for v in values)


def _change_source_row(change):
    row = change.get("source_row")
    if row is not None:
        return row
    index = change.get("original_row_index")
    return index + 2 if index is not None else None


def field_report(table, audit=None):
    headers = table["headers"]
    rows = table["rows"]
    n = len(rows)
    rules = audit.get("field_rules", {}) if audit else {}
    changes = audit.get("change_log", table.get("change_log", [])) if audit is not None else table.get("change_log")
    conversions = audit.get("conversion_log", table.get("conversion_log", [])) if audit is not None else table.get("conversion_log")
    groups = audit.get("duplicate_groups", table.get("duplicate_groups", [])) if audit is not None else table.get("duplicate_groups")
    retained = set(audit.get("retained_source_rows", [])) if audit else None

    def is_retained(change):
        source_row = _change_source_row(change)
        return retained is None or source_row is None or source_row in retained

    report = []
    for ci, h in enumerate(headers):
        col = [r[ci] if ci < len(r) else "" for r in rows]
        rule = rules.get(h)
        statuses = [classify_missing(v, rule) for v in col]
        missing = sum(s["missing"] for s in statuses)
        censored = sum(s["censored"] for s in statuses)
        numeric_ok = 0
        parse_err = 0
        raw_units = Counter()
        numeric_field = _numeric_field(rule, col)
        if numeric_field:
            for v, status in zip(col, statuses):
                if status["status"] != "valid":
                    continue
                res = parse_number(v, rule)
                if res[0]:
                    numeric_ok += 1
                    if res[2] is not None:
                        raw_units[res[2]] += 1
                elif res[3] == "parse_error":
                    parse_err += 1
        all_field_changes = [
            c for c in (changes or [])
            if c.get("field") == h or h in (c.get("fields") or [])
        ]
        field_conversions = [
            c for c in (conversions or []) if c.get("field") == h and is_retained(c)
        ]
        if audit and audit.get("outlier_mode") == "explicit_value_range":
            field_outliers = [
                c for c in all_field_changes
                if c.get("action") == "flag_outlier" and is_retained(c)
            ]
            outlier_count = len(field_outliers)
            outlier_rows = sorted(_change_source_row(c) for c in field_outliers)
        else:
            outlier_flags = detect_outliers_series(col, field_rule=rule) if numeric_ok >= 4 else {}
            outlier_count = len(outlier_flags)
            outlier_rows = [i + 2 for i in sorted(outlier_flags)]
        field_groups = []
        for group in groups or []:
            if group.get("kind") == "exact" or h in group.get("keys", []):
                field_groups.append(group)
        affected = sorted({
            row for row in (_change_source_row(c) for c in all_field_changes + field_conversions)
            if row is not None
        })
        actions = sorted({
            str(c.get("action", c.get("rule", "change")))
            for c in all_field_changes + field_conversions
        })
        report.append({
            "field": h,
            "n": n,
            "data_type": "numeric" if numeric_field else "text_or_unspecified",
            "missing": missing,
            "missing_rate": round(missing / n, 4) if n else 0,
            "censored": censored,
            "censored_rate": round(censored / n, 4) if n else 0,
            "numeric_count": numeric_ok,
            "parse_errors": parse_err,
            "raw_units": dict(raw_units),
            "outliers": outlier_count,
            "outlier_rows": outlier_rows,
            "outlier_scope": (
                ("explicit_value_range" if rule and any(
                    k in rule for k in ("value_range", "min", "max")) else "not_requested")
                if audit and audit.get("outlier_mode") == "explicit_value_range"
                else "diagnostic_iqr"
            ),
            "duplicate_groups": len(field_groups) if groups is not None else "unreported",
            "conversions": len(field_conversions) if conversions is not None else "unreported",
            "action": actions if changes is not None or conversions is not None else "unreported",
            "affected_rows": affected if changes is not None or conversions is not None else "unreported",
        })
    return report


UNIT_FACTORS = {
    ("mg/l", "μg/ml"): 1.0, ("µg/ml", "mg/l"): 1.0, ("μg/ml", "mg/l"): 1.0,
    ("g/l", "mg/ml"): 1.0, ("g", "mg"): 1000.0, ("mg", "μg"): 1000.0,
    ("mg", "µg"): 1000.0, ("μg", "ng"): 1000.0, ("µg", "ng"): 1000.0,
    ("kg", "g"): 1000.0, ("h", "min"): 60.0, ("min", "s"): 60.0,
    ("d", "h"): 24.0, ("day", "h"): 24.0,
    ("m", "mm"): 1000.0, ("mm", "um"): 1000.0,
    ("mm", "µm"): 1000.0, ("mm", "μm"): 1000.0,
    ("%", "fraction"): 0.01, ("fraction", "%"): 100.0,
    ("%", "‰"): 10.0, ("‰", "%"): 0.1,
}


def _explicit_value_range(rule):
    """Return an explicitly declared (minimum, maximum), never a guessed range."""
    minimum, maximum = rule.get("min"), rule.get("max")
    declared = rule.get("value_range")
    if declared is not None:
        if minimum is not None or maximum is not None:
            raise ValueError("use either value_range or min/max, not both")
        if isinstance(declared, dict):
            minimum, maximum = declared.get("min"), declared.get("max")
        elif isinstance(declared, (list, tuple)) and len(declared) == 2:
            minimum, maximum = declared
        else:
            raise ValueError("value_range must be [min, max] or an object with min/max")
    bounds = []
    for label, value in (("min", minimum), ("max", maximum)):
        if value is None:
            bounds.append(None)
            continue
        if isinstance(value, bool):
            raise ValueError("QC " + label + " must be a finite number")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError("QC " + label + " must be a finite number")
        if not math.isfinite(number):
            raise ValueError("QC " + label + " must be a finite number")
        bounds.append(number)
    if bounds[0] is not None and bounds[1] is not None and bounds[0] > bounds[1]:
        raise ValueError("QC minimum exceeds maximum")
    return bounds[0], bounds[1]


def apply_field_rules(table, field_rules):
    """Apply explicit conversions and QC flags; never impute or drop a value."""
    rows = [list(r) for r in table["rows"]]
    headers = table["headers"]
    change_log, conversion_log = [], []
    for field, rule in field_rules.items():
        if field not in headers:
            raise ValueError("field rule references missing column: " + field)
        if not isinstance(rule, dict):
            raise ValueError("field rule must be an object: " + field)
        ci = headers.index(field)
        target_unit = rule.get("target_unit")
        minimum, maximum = _explicit_value_range(rule)
        numeric_field = _numeric_field(rule, [r[ci] if ci < len(r) else "" for r in rows])
        for i, row in enumerate(rows):
            old = row[ci] if ci < len(row) else ""
            parsed = parse_number(old, rule)
            base = {"field": field, "source_row": i + 2, "original_row_index": i,
                    "old_value": old}
            if parsed[3] in {"missing", "not_measured", "censored"}:
                change_log.append({**base, "new_value": old, "action": "flag_" + parsed[3],
                                   "status": parsed[3], "reason": "value retained; no imputation"})
                continue
            if not numeric_field:
                continue
            if not parsed[0]:
                change_log.append({**base, "new_value": old, "action": "flag_parse_error",
                                   "status": "parse_error", "parse_error": parsed[4],
                                   "reason": "value retained"})
                continue
            value, raw_unit = parsed[1], parsed[2]
            source_unit = raw_unit if raw_unit is not None else rule.get("source_unit")
            conversion_failed = False
            if target_unit is not None:
                if source_unit is None:
                    change_log.append({**base, "new_value": old, "action": "conversion_unavailable",
                                       "raw_unit": raw_unit, "target_unit": target_unit,
                                       "reason": "source unit not declared"})
                    conversion_failed = True
                else:
                    if str(source_unit).lower() == str(target_unit).lower():
                        factor = 1.0
                    else:
                        factor = UNIT_FACTORS.get((str(source_unit).lower(), str(target_unit).lower()))
                    if factor is None:
                        change_log.append({**base, "new_value": old, "action": "conversion_unavailable",
                                           "raw_unit": source_unit, "target_unit": target_unit,
                                           "reason": "no explicit conversion factor"})
                        conversion_failed = True
                    else:
                        value = value * factor
                        # 17 significant digits preserve a binary64 round trip.
                        row[ci] = format(value, ".17g")
                        entry = {**base, "new_value": row[ci], "old_unit": source_unit,
                                 "raw_unit": raw_unit, "new_unit": target_unit, "factor": factor,
                                 "action": "convert_unit", "status": parsed[3]}
                        conversion_log.append(entry)
                        change_log.append(dict(entry))
            if not conversion_failed and (minimum is not None or maximum is not None):
                if ((minimum is not None and value < minimum) or
                        (maximum is not None and value > maximum)):
                    change_log.append({
                        **base, "new_value": row[ci], "action": "flag_outlier",
                        "status": "outlier_physical", "outlier": "physical",
                        "qc_value": value, "value_range": [minimum, maximum],
                        "unit": target_unit if target_unit is not None else source_unit,
                        "reason": "outside explicit value_range; value retained",
                    })
    return {"headers": headers, "rows": rows, "meta": dict(table.get("meta", {}))}, change_log, conversion_log


def build_cell_audit(raw, cleaned, field_rules, retained_indices, changes):
    """One auditable entry per cleaned cell, retaining raw value and diagnostics."""
    headers = cleaned["headers"]
    numeric_fields = {}
    for ci, field in enumerate(headers):
        values = [r[ci] if ci < len(r) else "" for r in raw["rows"]]
        numeric_fields[field] = _numeric_field(field_rules.get(field), values)
    by_cell = {}
    for change in changes:
        field = change.get("field")
        source_row = _change_source_row(change)
        if field is not None and source_row is not None:
            by_cell.setdefault((source_row, field), []).append(change)
    audit = []
    for cleaned_index, original_index in enumerate(retained_indices):
        source_row = original_index + 2
        raw_row = raw["rows"][original_index]
        cleaned_row = cleaned["rows"][cleaned_index]
        for ci, field in enumerate(headers):
            rule = field_rules.get(field) or {}
            raw_value = raw_row[ci] if ci < len(raw_row) else ""
            value = cleaned_row[ci] if ci < len(cleaned_row) else ""
            parsed = parse_number(raw_value, rule)
            if parsed[3] in {"missing", "not_measured", "censored"}:
                status = parsed[3]
            elif numeric_fields[field]:
                status = parsed[3]
            else:
                status = "text"
            source_unit = (parsed[2] if parsed[2] is not None else rule.get("source_unit")) if numeric_fields[field] else None
            parse_error = parsed[4] if numeric_fields[field] else None
            entry = {
                "source_row": source_row,
                "original_row_index": original_index,
                "field": field,
                "raw_value": raw_value,
                "value": value,
                "status": status,
                "raw_unit": parsed[2] if numeric_fields[field] else None,
                "source_unit": source_unit,
                "target_unit": rule.get("target_unit"),
                "parse_error": parse_error,
                "error": parse_error,
                "outlier": None,
                "changed": raw_value != value,
            }
            for change in by_cell.get((source_row, field), []):
                if change.get("action") == "flag_outlier":
                    entry["outlier"] = change.get("outlier", "physical")
                elif change.get("action") == "conversion_unavailable":
                    entry["error"] = change.get("reason", "conversion unavailable")
                    entry["conversion_status"] = "unavailable"
                elif change.get("action") == "convert_unit":
                    entry["conversion_status"] = "converted"
            audit.append(entry)
    return audit


def run_cleaning(input_path, rules_path, cleaned_path, report_path):
    protected = {Path(input_path).resolve(), Path(rules_path).resolve()}
    destinations = [Path(cleaned_path).resolve(), Path(report_path).resolve()]
    if any(path in protected for path in destinations):
        raise ValueError("cleaned/report destination must not overwrite input or rules")
    if len(set(destinations)) != len(destinations):
        raise ValueError("cleaned and report destinations must be different")
    with open(rules_path, encoding="utf-8") as fh:
        rules = json.load(fh)
    if not isinstance(rules, dict):
        raise ValueError("rules JSON must be an object")
    field_rules = rules.get("field_rules", rules.get("fields", {}))
    if not isinstance(field_rules, dict):
        raise ValueError("field_rules must be an object keyed by field name")
    raw = infer_table(input_path)
    converted, changes, conversions = apply_field_rules(raw, field_rules)
    dedup_rule = rules.get("dedup", {})
    if not isinstance(dedup_rule, dict):
        raise ValueError("dedup must be an object")
    keys = dedup_rule.get("keys", [])
    keep = dedup_rule.get("keep")
    cleaned_rows, groups, dedup_log = dedup_rows(
        converted, keys, keep, normalize=dedup_rule.get("normalize", False),
        field_rules=field_rules,
    )
    cleaned = {"headers": converted["headers"], "rows": cleaned_rows, "meta": converted.get("meta", {})}
    changes.extend(dedup_log)
    merged_indices = {
        c["original_row_index"] for c in dedup_log if c.get("action") == "merge_duplicate"
    }
    retained_indices = [i for i in range(len(raw["rows"])) if i not in merged_indices]
    if len(retained_indices) != len(cleaned_rows):
        raise RuntimeError("internal row-lineage reconciliation failed")
    cells = build_cell_audit(raw, cleaned, field_rules, retained_indices, changes)
    audit = {"raw_rows": raw["rows"], "field_rules": field_rules,
             "change_log": changes, "conversion_log": conversions,
             "duplicate_groups": groups, "outlier_mode": "explicit_value_range",
             "retained_source_rows": [i + 2 for i in retained_indices]}
    totals = row_reconciliation(cleaned, audit)
    uncertainty = ([{"item": "duplicate_groups",
                     "reason": "reported only; no explicit keep rule"}] if groups and not keep else [])
    uncertainty.extend({
        "item": "unit_conversion", "field": c.get("field"),
        "source_row": _change_source_row(c), "reason": c.get("reason"),
    } for c in changes if c.get("action") == "conversion_unavailable")
    quality = {"fields": field_report(cleaned, audit), "row_totals": totals,
               "duplicate_groups": groups, "change_log": changes,
               "conversion_log": conversions, "cell_audit": cells,
               "rules_source": rules_path, "uncertainty": uncertainty}
    cleaned_path = Path(cleaned_path)
    report_path = Path(report_path)
    cleaned_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with cleaned_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(cleaned["headers"])
        writer.writerows(cleaned["rows"])
    with report_path.open("w", encoding="utf-8") as fh:
        json.dump(quality, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    # Re-read both products so a successful return means the artifacts exist and parse.
    with cleaned_path.open(encoding="utf-8", newline="") as fh:
        reread = list(csv.reader(fh))
    with report_path.open(encoding="utf-8") as fh:
        json.load(fh)
    if len(reread) != len(cleaned["rows"]) + 1:
        raise IOError("cleaned CSV row-count verification failed")
    return {"cleaned_data": str(cleaned_path), "quality_report": str(report_path),
            "row_totals": totals, "duplicate_groups": len(groups),
            "merges_applied": any(c.get("action") == "merge_duplicate" for c in dedup_log),
            "uncertainty": quality["uncertainty"]}


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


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
    # A JSON Schema with properties but no required list explicitly requires none.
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
    if "case_id" in case:
        result["case_id"] = case["case_id"]
    else:
        result["case_id"] = None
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


def execute_workorder(workorder_path):
    """Execute a fully explicit JSON workorder, then draft and finalize result.json.

    All paths are resolved relative to the workorder file. This command does not
    parse natural language or infer cleaning rules; ``result_base`` supplies any
    case-specific contract fields and an explicit initial status.
    """
    with open(workorder_path, encoding="utf-8") as fh:
        workorder = json.load(fh)
    if not isinstance(workorder, dict):
        raise ValueError("executable workorder must be a JSON object")
    required_paths = ("case", "input", "rules", "cleaned", "report", "draft", "result")
    missing = [key for key in required_paths if not isinstance(workorder.get(key), str) or not workorder[key]]
    if missing:
        raise ValueError("workorder path fields missing or invalid: " + ", ".join(missing))
    base = workorder.get("result_base")
    if not isinstance(base, dict):
        raise ValueError("result_base must be an object containing case-specific fields and explicit status")
    root = Path(workorder_path).resolve().parent

    def resolve(key):
        path = Path(workorder[key])
        return path if path.is_absolute() else root / path

    case_path = resolve("case")
    input_path = resolve("input")
    rules_path = resolve("rules")
    cleaned_path = resolve("cleaned")
    report_path = resolve("report")
    draft_path = resolve("draft")
    result_path = resolve("result")
    protected = {case_path.resolve(), input_path.resolve(), rules_path.resolve()}
    destinations = [cleaned_path.resolve(), report_path.resolve(), draft_path.resolve(), result_path.resolve()]
    if any(path in protected for path in destinations):
        raise ValueError("workorder destinations must not overwrite case, input, or rules")
    if len(set(destinations)) != len(destinations):
        raise ValueError("workorder cleaned/report/draft/result destinations must be different")
    summary = run_cleaning(str(input_path), str(rules_path), str(cleaned_path), str(report_path))
    with report_path.open(encoding="utf-8") as fh:
        quality = json.load(fh)
    with rules_path.open(encoding="utf-8") as fh:
        rules = json.load(fh)
    draft = dict(base)
    draft["cleaned_table"] = {
        "path": str(cleaned_path), "rows": summary["row_totals"]["cleaned"],
    }
    draft["quality_report"] = quality
    draft["cell_audit"] = quality["cell_audit"]
    draft["change_log"] = quality["change_log"]
    draft["conversion_log"] = quality["conversion_log"]
    draft["run_summary"] = summary
    if "rules_applied" not in draft:
        draft["rules_applied"] = [
            {"field": field, "rule": rule, "basis": str(rules_path)}
            for field, rule in rules.get("field_rules", rules.get("fields", {})).items()
        ]
        if rules.get("dedup"):
            draft["rules_applied"].append({
                "field": rules["dedup"].get("keys", []),
                "rule": rules["dedup"], "basis": str(rules_path),
            })
    existing_uncertainty = draft.get("uncertainty", [])
    if not isinstance(existing_uncertainty, list):
        existing_uncertainty = [existing_uncertainty]
    draft["uncertainty"] = existing_uncertainty + quality.get("uncertainty", [])
    unavailable = [c for c in quality["change_log"] if c.get("action") == "conversion_unavailable"]
    if unavailable and draft.get("status") == "success":
        draft["status"] = "partial"
        draft["status_reason"] = (
            "explicit unit conversion unavailable for " + str(len(unavailable)) +
            " cell(s); original values retained; see uncertainty and cell_audit"
        )
    draft_path.parent.mkdir(parents=True, exist_ok=True)
    with draft_path.open("w", encoding="utf-8") as fh:
        json.dump(draft, fh, ensure_ascii=False, indent=2, allow_nan=False)
        fh.write("\n")
    return finalize_result(str(case_path), str(draft_path), str(result_path))


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="Deterministic scientific-data cleaning helper.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("infer", help="detect encoding/delimiter and parse table")
    p.add_argument("file")
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("report", help="field-level quality report from a parsed table JSON")
    p.add_argument("json")
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("outliers", help="outlier flags per numeric column")
    p.add_argument("json")
    p.add_argument("-o", "--out", default="-")
    p.add_argument("--method", choices=["iqr", "mad"], default="iqr")

    p = sub.add_parser("dedup", help="report duplicates; merge only with an explicit --keep rule")
    p.add_argument("json")
    p.add_argument("--keys", default="", help="comma-separated header names; every key must exist")
    p.add_argument("--keep", choices=["first", "last", "most_complete"], default=None,
                   help="explicit merge/retention rule; omit for report-only")
    p.add_argument("--normalize", action="store_true",
                   help="explicitly normalize key case/space/full-width characters")
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("run", help="execute an explicit cleaning-rules JSON")
    p.add_argument("input", help="input CSV/TSV")
    p.add_argument("--rules", required=True, help="UTF-8 rules JSON")
    p.add_argument("--cleaned", required=True, help="cleaned_data.csv destination")
    p.add_argument("--report", required=True, help="quality report JSON destination")
    p.add_argument("-o", "--out", default="-", help="run summary JSON")

    p = sub.add_parser("execute", help="run and finalize from an explicit JSON workorder")
    p.add_argument("--workorder", required=True, help="UTF-8 executable workorder JSON")

    p = sub.add_parser("fix-encoding", help="repair common mojibake in a text file")
    p.add_argument("file")
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("finalize", help="validate a draft and write the final result.json")
    p.add_argument("--case", required=True)
    p.add_argument("--draft", required=True)
    p.add_argument("--output", required=True)

    args = ap.parse_args(argv)
    if args.cmd in {"finalize", "execute"}:
        try:
            if args.cmd == "finalize":
                result = finalize_result(args.case, args.draft, args.output)
            else:
                result = execute_workorder(args.workorder)
        except Exception as exc:
            print(args.cmd + " failed: " + str(exc), file=sys.stderr)
            return 1
        if args.cmd == "execute":
            # Keep the Agent-facing console small; full per-cell evidence is in result.json.
            summary = {
                "case_id": result.get("case_id"), "status": result.get("status"),
                "row_totals": result.get("quality_report", {}).get("row_totals"),
                "cleaned_data": result.get("run_summary", {}).get("cleaned_data"),
                "quality_report": result.get("run_summary", {}).get("quality_report"),
            }
            if result.get("status_reason"):
                summary["status_reason"] = result["status_reason"]
            print(json.dumps(summary, ensure_ascii=False, indent=2))
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") == "success" else 2

    def emit(obj):
        s = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)
        if args.out == "-":
            sys.stdout.write(s + "\n")
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(s + "\n")

    try:
        if args.cmd == "infer":
            emit(infer_table(args.file))
        elif args.cmd == "report":
            with open(args.json, encoding="utf-8") as fh:
                t = json.load(fh)
            result = {"fields": field_report(t), "row_totals": row_reconciliation(t),
                      "duplicate_groups": t.get("duplicate_groups", "unreported"),
                      "conversion_log": t.get("conversion_log", "unreported"),
                      "change_log": t.get("change_log", "unreported")}
            emit(result)
        elif args.cmd == "outliers":
            with open(args.json, encoding="utf-8") as fh:
                t = json.load(fh)
            out = {}
            for ci, h in enumerate(t["headers"]):
                col = [r[ci] if ci < len(r) else "" for r in t["rows"]]
                fl = detect_outliers_series(col, args.method)
                if fl:
                    out[h] = fl
            emit(out)
        elif args.cmd == "dedup":
            with open(args.json, encoding="utf-8") as fh:
                t = json.load(fh)
            keys = [k.strip() for k in args.keys.split(",") if k.strip()]
            kept, groups, log = dedup_rows(
                t, keys, args.keep, normalize=args.normalize,
                field_rules=t.get("field_rules", {}),
            )
            result = {"headers": t["headers"], "rows": kept, "meta": t.get("meta", {}),
                      "duplicate_groups": groups, "n_duplicate_groups": len(groups),
                      "n_rows_removed": len(t["rows"]) - len(kept),
                      "action": "merge" if args.keep else "report_only", "change_log": log}
            emit(result)
        elif args.cmd == "run":
            emit(run_cleaning(args.input, args.rules, args.cleaned, args.report))
        elif args.cmd == "fix-encoding":
            with open(args.file, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
            fixed = fix_mojibake(text)
            if args.out == "-":
                sys.stdout.write(fixed)
            else:
                with open(args.out, "w", encoding="utf-8") as fh:
                    fh.write(fixed)
    except Exception as exc:
        print(args.cmd + " failed: " + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
