#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""multistep-data-analysis 的确定性编排助手。

把「导入→清洗→统计→出图→报告」五段流水线中可固化的部分做成确定性函数：
读表/读库、字段对齐（类型/单位推断）、行数影响追踪、检查点存取、报告数字回填。
统计与绘图仍由 Agent 用 scientific-python（scipy/matplotlib）完成，本脚本负责编排
与证据链。纯标准库，无第三方依赖。

子命令：
  read-data   <db|csv|json> [--table T]        -> 读数据为 data.json
  field-align data.json                         -> 字段对齐建议（类型/缺失/唯一值）
  profile     data.json                         -> 逐列画像 + 缺失/异常/重复检测
  checkpoint  --stage S --data <json> --dir D [--meta M]   -> 存检查点
  report      --template T --data <json> -o O   -> {{path}} 占位符回填
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import sqlite3
import sys
import time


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
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = str(v).strip().replace(",", "")
    if s.lower() in MISSING:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def infer_type(values):
    """推断列类型：numeric / categorical / datetime / text。"""
    non_missing = [v for v in values if not is_missing(v)]
    if not non_missing:
        return "empty"
    numeric = [to_float(v) for v in non_missing]
    if all(f is not None for f in numeric):
        return "numeric"
    # datetime 粗判
    dt_re = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}")
    if all(dt_re.match(str(v)) for v in non_missing[:20]):
        return "datetime"
    uniq = set(str(v).strip() for v in non_missing)
    if len(uniq) <= max(20, len(non_missing) * 0.3):
        return "categorical"
    return "text"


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
    rows = [r for r in csv.reader(io.StringIO(text), delimiter=delim) if any(c.strip() for c in r)]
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
    return {"columns": {h: [r[i] for r in rows] for i, h in enumerate(headers)},
            "meta": {"source": path, "table": table, "n_rows": len(rows)}}


def field_align(data):
    cols = data.get("columns", {})
    out = []
    for name, vals in cols.items():
        t = infer_type(vals)
        n = len(vals)
        nm = sum(1 for v in vals if is_missing(v))
        uniq = len(set(str(v).strip() for v in vals if not is_missing(v)))
        entry = {"raw": name, "inferred_type": t, "n": n, "missing": nm,
                 "missing_rate": round(nm / n, 4) if n else 0, "unique": uniq}
        if t == "numeric":
            nums = [to_float(v) for v in vals if to_float(v) is not None]
            if nums:
                entry.update({"min": min(nums), "max": max(nums), "unit": "unknown(查字典)"})
        out.append(entry)
    return {"field_map": out, "source": data.get("meta", {})}


def profile(data):
    cols = data.get("columns", {})
    res = {"n_rows": data.get("meta", {}).get("n_rows", 0), "columns": {}}
    # 主键/重复检测：用整行元组
    rows = []
    keys = list(cols.keys())
    if keys:
        for i in range(len(cols[keys[0]])):
            rows.append(tuple(cols[k][i] for k in keys))
        uniq_rows = set(rows)
        res["duplicate_rows"] = len(rows) - len(uniq_rows)
    for name, vals in cols.items():
        t = infer_type(vals)
        c = {"type": t, "missing": sum(1 for v in vals if is_missing(v))}
        if t == "numeric":
            nums = [to_float(v) for v in vals if to_float(v) is not None]
            if nums:
                mean = sum(nums) / len(nums)
                sd = (sum((x - mean) ** 2 for x in nums) / (len(nums) - 1)) ** 0.5 if len(nums) > 1 else 0.0
                lo, hi = mean - 3 * sd, mean + 3 * sd
                c["mean"] = round(mean, 6); c["sd"] = round(sd, 6)
                c["outliers_3sd"] = sum(1 for x in nums if x < lo or x > hi)
        res["columns"][name] = c
    return res


def save_checkpoint(stage, data, ckpt_dir, meta=None):
    os.makedirs(ckpt_dir, exist_ok=True)
    fname = f"{stage}.json"
    payload = {"stage": stage, "timestamp": time.time(), "data": data}
    if meta:
        payload["meta"] = meta
    with open(os.path.join(ckpt_dir, fname), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return {"checkpoint": os.path.join(ckpt_dir, fname), "stage": stage}


def _flatten(d, prefix=""):
    items = {}
    for k, v in d.items():
        key = f"{prefix}.{k}" if prefix else k
        if isinstance(v, dict):
            items.update(_flatten(v, key))
        else:
            items[key] = v
    return items


def report_backfill(template, data):
    flat = _flatten(data)
    def repl(m):
        key = m.group(1)
        v = flat.get(key, flat.get(key.split(".")[-1], m.group(0)))
        return str(v)
    return re.sub(r"\{\{\s*([\w.\-]+)\s*\}\}", repl, template)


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
    ap = argparse.ArgumentParser(description="multistep-data-analysis orchestration helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("read-data")
    p.add_argument("file"); p.add_argument("--table"); p.add_argument("--query"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("field-align")
    p.add_argument("json"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("profile")
    p.add_argument("json"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("checkpoint")
    p.add_argument("--stage", required=True); p.add_argument("--data", required=True); p.add_argument("--dir", required=True)
    p.add_argument("--meta", default=None)

    p = sub.add_parser("report")
    p.add_argument("--template", required=True); p.add_argument("--data", required=True); p.add_argument("-o", "--out", required=True)

    args = ap.parse_args(argv)

    def load(p):
        with open(p, encoding="utf-8") as fh:
            return json.load(fh)

    def emit(obj):
        s = json.dumps(obj, ensure_ascii=False, indent=2)
        if getattr(args, "out", "-") == "-":
            print(s)
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                fh.write(s)

    result = None
    if args.cmd == "read-data":
        if args.file.endswith(".json"):
            result = load(args.file)
        elif args.file.endswith((".db", ".sqlite", ".sqlite3")):
            result = read_db(args.file, args.table, args.query)
        else:
            result = read_csv(args.file)
        emit(result)
    elif args.cmd == "field-align":
        result = field_align(load(args.json))
        emit(result)
    elif args.cmd == "profile":
        result = profile(load(args.json))
        emit(result)
    elif args.cmd == "checkpoint":
        result = save_checkpoint(args.stage, load(args.data), args.dir, json.loads(args.meta) if args.meta else None)
        emit(result)
    elif args.cmd == "report":
        with open(args.template, encoding="utf-8") as fh:
            tpl = fh.read()
        filled = report_backfill(tpl, load(args.data))
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(filled)
        result = {"out": args.out, "filled": True}
        print(json.dumps(result, ensure_ascii=False))
    _write_result_json(result or {}, args.dir if args.cmd == "checkpoint" else "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
