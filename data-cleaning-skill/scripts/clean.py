#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scientific-data-cleaner 的确定性清洗助手（纯 Python 标准库，无第三方依赖）。

子命令：
  infer        <file>  自动探测编码/分隔符并把表解析为 JSON（{headers, rows, meta}）
  numbers      <json>  把文本列解析成数值，报告解析失败与哨兵值
  outliers     <json>  对数值列做 IQR / MAD 异常诊断，输出 flags
  dedup        <json>  按主键做精确 + 近似归一化去重
  report       <json>  从清洗后数据生成字段级质量报告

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

MISSING_TOKENS = {"", "-", ".", "na", "n/a", "nan", "null", "none", "nil",
                  "missing", "-999", "-9999", "-999.0", "-9999.0", "9999",
                  "未检出", "未检测", "低于检出限", "n.d.", "nd", "nq", "无"}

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


def parse_number(s):
    if isinstance(s, (int, float)):
        return (True, float(s))
    t = str(s).strip()
    if t.lower() in MISSING_TOKENS:
        return (False, None, "missing")
    # thousands separators + possible trailing unit text
    t2 = t.replace(",", "")
    m = _SCI_NUM.match(t2)
    if m:
        try:
            return (True, float(t2))
        except ValueError:
            pass
    m = _PAREN_NUM.match(t)
    if m:
        return (True, -float(m.group(1)))
    m = _PCT.match(t)
    if m:
        return (True, float(m.group(1)) / 100.0)
    # "1,234.5 mg/L" style: strip common unit suffixes then retry
    t3 = re.sub(r"\s*(mg/L|ug/L|µg/L|μg/L|g/L|mg/ml|ng/ml|%|‰|kg|g|mg|µg|μg|ng|pg|mol|M|mM|uM|µM|μM|s|min|h|day|d)$", "", t2, flags=re.I)
    m = _SCI_NUM.match(t3)
    if m:
        try:
            return (True, float(t3))
        except ValueError:
            pass
    return (False, t, "parse_error")


def detect_outliers_series(values, method="iqr"):
    """Return per-index flags: {idx: {value, flag, reason}} for numeric series."""
    nums = []
    for i, v in enumerate(values):
        ok, nv = parse_number(v)[:2]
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


def dedup_rows(table, keys=None):
    """Deduplicate rows.  keys: list of header names to use as primary key.
    Returns (kept_rows, duplicate_groups, change_log)."""
    headers = table["headers"]
    rows = table["rows"]
    if keys is None or len(keys) == 0:
        # no keys -> exact whole-row dedup only
        seen = {}
        kept = []
        groups = []
        for i, r in enumerate(rows):
            sig = tuple(r)
            if sig in seen:
                groups.append({"kind": "exact", "first_row": seen[sig], "dup_row": i})
            else:
                seen[sig] = i
                kept.append(r)
        return kept, groups, []
    kidx = [headers.index(k) for k in keys if k in headers]
    if not kidx:
        return rows, [], []
    seen = {}
    kept = []
    groups = []
    log = []
    for i, r in enumerate(rows):
        sig = tuple(normalize_key(r[j]) if j < len(r) else "" for j in kidx)
        if sig in seen:
            groups.append({"kind": "key", "first_row": seen[sig], "dup_row": i})
        else:
            seen[sig] = i
            kept.append(r)
    return kept, groups, log


def field_report(table):
    headers = table["headers"]
    rows = table["rows"]
    n = len(rows)
    report = []
    for ci, h in enumerate(headers):
        col = [r[ci] if ci < len(r) else "" for r in rows]
        missing = sum(1 for v in col if str(v).strip().lower() in MISSING_TOKENS or str(v).strip() == "")
        numeric_ok = 0
        parse_err = 0
        values = []
        for v in col:
            res = parse_number(v)
            if res[0]:
                numeric_ok += 1
                values.append(res[1])
            elif len(res) > 2 and res[2] == "parse_error":
                parse_err += 1
        outlier_flags = detect_outliers_series(col) if numeric_ok >= 4 else {}
        report.append({
            "field": h,
            "n": n,
            "missing": missing,
            "missing_rate": round(missing / n, 4) if n else 0,
            "numeric_count": numeric_ok,
            "parse_errors": parse_err,
            "outliers": len(outlier_flags),
            "outlier_rows": sorted(outlier_flags.keys()),
        })
    return report


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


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

    p = sub.add_parser("dedup", help="deduplicate by primary key columns")
    p.add_argument("json")
    p.add_argument("--keys", default="", help="comma-separated header names")
    p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("fix-encoding", help="repair common mojibake in a text file")
    p.add_argument("file")
    p.add_argument("-o", "--out", default="-")

    args = ap.parse_args(argv)

    def emit(obj):
        s = json.dumps(obj, ensure_ascii=False, indent=2)
        if args.out == "-":
            sys.stdout.write(s)
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(s)

    result = None
    if args.cmd == "infer":
        result = infer_table(args.file)
        emit(result)
    elif args.cmd == "report":
        with open(args.json, encoding="utf-8") as fh:
            t = json.load(fh)
        result = {"fields": field_report(t), "row_totals": {"rows": len(t["rows"]), "cols": len(t["headers"])}}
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
        result = out
        emit(out)
    elif args.cmd == "dedup":
        with open(args.json, encoding="utf-8") as fh:
            t = json.load(fh)
        keys = [k.strip() for k in args.keys.split(",") if k.strip()]
        kept, groups, log = dedup_rows(t, keys)
        result = {"headers": t["headers"], "rows": kept, "meta": t.get("meta", {}),
                  "duplicate_groups": groups, "n_duplicates": len(groups), "change_log": log}
        emit(result)
    elif args.cmd == "fix-encoding":
        with open(args.file, encoding="utf-8", errors="replace") as fh:
            text = fh.read()
        fixed = fix_mojibake(text)
        if args.out == "-":
            sys.stdout.write(fixed)
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(fixed)
        result = {"fixed": True, "out": args.out}
    _write_result_json(result or {}, "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
