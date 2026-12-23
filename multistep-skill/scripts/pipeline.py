#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Resumable CSV/TSV/JSON/SQLite analysis with explicit finalization.

The five-stage runner implements import/alignment, non-destructive cleaning,
descriptive statistics/complete-case correlations, one real PNG+PDF figure, and
a Markdown report.  Independent-group inference runs only when --outcome and
--group are explicitly paired.  Only ``finalize`` writes result.json.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import sqlite3
import statistics
import struct
import sys
import time

import stats_core


MISSING = {"", "-", ".", "na", "n/a", "nan", "null", "none", "nil", "missing",
           "未检出", "未检测", "低于检出限", "nd", "nq"}
VALID_STATUSES = {"success", "partial", "unable_to_judge", "refused"}
STAGES = ["import", "clean", "stats", "visualize", "report"]


class PipelineError(RuntimeError):
    pass


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _json_dump(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    os.replace(str(temporary), str(path))


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _artifact(path, rows=None):
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise PipelineError(f"artifact missing or empty: {path}")
    result = {"path": str(path.resolve()), "sha256": _sha256(path), "bytes": path.stat().st_size}
    if rows is not None:
        result["n_rows"] = rows
    return result


def is_missing(value):
    if value is None:
        return True
    return str(value).strip().lower() in MISSING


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


def infer_type(values):
    non_missing = [v for v in values if not is_missing(v)]
    if not non_missing:
        return "empty"
    if all(to_float(v) is not None for v in non_missing):
        return "numeric"
    dt_re = re.compile(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}")
    if all(dt_re.match(str(v)) for v in non_missing[:20]):
        return "datetime"
    unique = set(str(v).strip() for v in non_missing)
    if len(unique) <= max(20, len(non_missing) * 0.3):
        return "categorical"
    return "text"


def read_csv(path):
    raw = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    try:
        delimiter = csv.Sniffer().sniff(text[:4096]).delimiter
    except Exception:
        delimiter = "\t" if Path(path).suffix.lower() == ".tsv" else ","
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames or any(not h for h in reader.fieldnames):
        raise PipelineError("CSV requires a non-empty header row")
    if len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise PipelineError("CSV contains duplicate column names")
    rows = []
    for row in reader:
        if None in row:
            raise PipelineError("CSV row has more values than the header")
        rows.append({h: (row.get(h) or "").strip() for h in reader.fieldnames})
    columns = {h: [row[h] for row in rows] for h in reader.fieldnames}
    return {"columns": columns, "meta": {"source": str(Path(path).resolve()), "n_rows": len(rows)}}


def _read_json_data(path):
    with Path(path).open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if isinstance(value, dict) and "columns" in value and isinstance(value["columns"], dict):
        columns = value["columns"]
        if not columns or not all(isinstance(v, list) for v in columns.values()) or len({len(v) for v in columns.values()}) != 1:
            raise PipelineError("JSON columns must be non-empty equal-length arrays")
        n_rows = len(next(iter(columns.values())))
        return {"columns": columns, "meta": {"source": str(Path(path).resolve()), "n_rows": n_rows}}
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        value = value["records"]
    elif isinstance(value, dict) and isinstance(value.get("data"), list):
        value = value["data"]
    if isinstance(value, list) and value and all(isinstance(row, dict) for row in value):
        fields = list(dict.fromkeys(key for row in value for key in row))
        return {"columns": {field: [row.get(field) for row in value] for field in fields},
                "meta": {"source": str(Path(path).resolve()), "n_rows": len(value)}}
    if isinstance(value, dict) and value and all(isinstance(v, list) for v in value.values()):
        if len({len(v) for v in value.values()}) != 1:
            raise PipelineError("JSON columns must have equal lengths")
        return {"columns": value, "meta": {"source": str(Path(path).resolve()), "n_rows": len(next(iter(value.values())))}}
    raise PipelineError("JSON must contain row objects, {records:[...]}, or equal-length column arrays")


def read_db(path, table=None, query=None):
    """Read one SQLite table or one read-only SELECT/WITH statement."""
    if table is not None and query is not None:
        raise PipelineError("--table and --query are mutually exclusive")
    if query is not None:
        if not re.match(r"^\s*(SELECT|WITH)\b", query, re.I):
            raise PipelineError("query must be a read-only SELECT/WITH statement")
        statement = query.strip()
        if ";" in statement.rstrip(";"):
            raise PipelineError("query must contain exactly one SQL statement")
    uri = "file:" + Path(path).resolve().as_posix() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        connection.execute("PRAGMA query_only=ON")
        if query is not None:
            try:
                cursor = connection.execute(query)
            except sqlite3.Error as exc:
                raise PipelineError("read-only SQLite query failed: " + str(exc)) from exc
        else:
            tables = [row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            if table is None:
                if len(tables) != 1:
                    raise PipelineError("SQLite requires --table unless exactly one user table exists")
                table = tables[0]
            if table not in tables:
                raise PipelineError(f"unknown SQLite user table: {table}")
            cursor = connection.execute('SELECT * FROM "' + table.replace('"', '""') + '"')
        if cursor.description is None:
            raise PipelineError("SQLite query did not return rows")
        fields = [item[0] for item in cursor.description]
        if not fields or any(not field for field in fields) or len(fields) != len(set(fields)):
            raise PipelineError("SQLite result requires unique, non-empty column names")
        rows = cursor.fetchall()
        return {"columns": {field: [row[i] for row in rows] for i, field in enumerate(fields)},
                "meta": {"source": str(Path(path).resolve()), "table": table,
                         "query": query, "n_rows": len(rows)}}
    finally:
        connection.close()


def field_align(data):
    output = []
    for name, values in data.get("columns", {}).items():
        inferred = infer_type(values)
        n = len(values)
        missing = sum(1 for value in values if is_missing(value))
        entry = {"raw": name, "name": name, "inferred_type": inferred, "type": inferred,
                 "n": n, "missing": missing, "missing_rate": round(missing / n, 4) if n else 0,
                 "unique": len(set(str(v).strip() for v in values if not is_missing(v))),
                 "unit": "unknown(查字典)"}
        if inferred == "numeric":
            numbers = [to_float(v) for v in values if to_float(v) is not None]
            if numbers:
                entry.update({"min": min(numbers), "max": max(numbers)})
        output.append(entry)
    return {"field_map": output, "source": data.get("meta", {})}


def profile(data):
    columns = data.get("columns", {})
    result = {"n_rows": data.get("meta", {}).get("n_rows", 0), "columns": {}}
    keys = list(columns)
    if keys:
        rows = [tuple(columns[key][i] for key in keys) for i in range(len(columns[keys[0]]))]
        result["duplicate_rows"] = len(rows) - len(set(rows))
    for name, values in columns.items():
        inferred = infer_type(values)
        entry = {"type": inferred, "missing": sum(1 for value in values if is_missing(value))}
        if inferred == "numeric":
            numbers = [to_float(value) for value in values if to_float(value) is not None]
            if numbers:
                entry["mean"] = round(statistics.mean(numbers), 6)
                entry["sd"] = round(statistics.stdev(numbers), 6) if len(numbers) > 1 else None
        result["columns"][name] = entry
    return result


def save_checkpoint(stage, data, checkpoint_dir, meta=None):
    checkpoint_dir = Path(checkpoint_dir)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    path = checkpoint_dir / f"{stage}.json"
    payload = {"stage": stage, "timestamp": time.time(), "status": "complete", "data": data}
    if meta:
        payload["meta"] = meta
    _json_dump(path, payload)
    return {"checkpoint": str(path.resolve()), "stage": stage, "status": "complete"}


def _flatten(value, prefix=""):
    items = {}
    if isinstance(value, dict):
        for key, child in value.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            if isinstance(child, dict):
                items.update(_flatten(child, path))
            else:
                items[path] = child
    return items


def report_backfill(template, data):
    """Compatibility helper; unresolved placeholders remain visible."""
    flat = _flatten(data)
    leaves = {}
    for key, value in flat.items():
        leaves.setdefault(key.split(".")[-1], []).append(value)

    def replace(match):
        key = match.group(1)
        if key in flat:
            return str(flat[key])
        candidates = leaves.get(key.split(".")[-1], [])
        if len(candidates) == 1:
            return str(candidates[0])
        return match.group(0)

    return re.sub(r"\{\{\s*([\w.\-]+)\s*\}\}", replace, template)


def report_backfill_strict(template, data):
    """Return text and an honest report; ambiguous/unresolved values are errors."""
    flat = _flatten(data)
    leaves = {}
    for key, value in flat.items():
        leaves.setdefault(key.split(".")[-1], []).append((key, value))
    unresolved, ambiguous, replacements = [], [], []
    placeholder = re.compile(r"\{\{\s*([\w.\-]+)\s*\}\}")

    def replace(match):
        key = match.group(1)
        if key in flat:
            replacements.append(key)
            return str(flat[key])
        candidates = leaves.get(key.split(".")[-1], [])
        if len(candidates) == 1:
            replacements.append(candidates[0][0])
            return str(candidates[0][1])
        if len(candidates) > 1:
            ambiguous.append({"placeholder": key, "candidates": [item[0] for item in candidates]})
        else:
            unresolved.append(key)
        return match.group(0)

    text = placeholder.sub(replace, template)
    residual = re.findall(r"\{\{.*?\}\}", text, flags=re.S)
    if "{{" in text and not residual:
        residual = ["unclosed {{ placeholder"]
    errors = []
    if unresolved:
        errors.append("unresolved placeholders: " + ", ".join(sorted(set(unresolved))))
    if ambiguous:
        errors.append("ambiguous placeholders: " + ", ".join(item["placeholder"] for item in ambiguous))
    if residual:
        errors.append("residual {{...}} placeholders remain")
    return text, {"filled": not errors, "status": "success" if not errors else "partial",
                  "status_reason": None if not errors else "; ".join(errors),
                  "replacements": replacements, "unresolved": sorted(set(unresolved)),
                  "ambiguous": ambiguous, "residual": residual}


def _quantile(values, probability):
    ordered = sorted(values)
    if not ordered:
        return None
    position = (len(ordered) - 1) * probability
    lower = int(math.floor(position)); upper = int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    return ordered[lower] * (upper - position) + ordered[upper] * (position - lower)


def _pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return None, "n<2"
    mx, my = statistics.mean(xs), statistics.mean(ys)
    xx = sum((x - mx) ** 2 for x in xs); yy = sum((y - my) ** 2 for y in ys)
    if xx == 0 or yy == 0:
        return None, "zero variance"
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(xx * yy), None


def compute_stats(data, fields, outcome=None, group=None, posthoc="holm"):
    numeric_names = [entry["raw"] for entry in fields["field_map"] if entry["inferred_type"] == "numeric"]
    descriptive = {}
    numeric_values = {}
    for name in numeric_names:
        values = [to_float(value) for value in data["columns"][name]]
        numbers = [value for value in values if value is not None]
        numeric_values[name] = values
        descriptive[name] = {
            "n": len(numbers), "missing": len(values) - len(numbers),
            "mean": statistics.mean(numbers) if numbers else None,
            "sd_sample": statistics.stdev(numbers) if len(numbers) > 1 else None,
            "min": min(numbers) if numbers else None, "q1": _quantile(numbers, 0.25),
            "median": _quantile(numbers, 0.5), "q3": _quantile(numbers, 0.75),
            "max": max(numbers) if numbers else None,
        }
    correlations = []
    for i, left in enumerate(numeric_names):
        for right in numeric_names[i + 1:]:
            pairs = [(a, b) for a, b in zip(numeric_values[left], numeric_values[right]) if a is not None and b is not None]
            xs, ys = [pair[0] for pair in pairs], [pair[1] for pair in pairs]
            value, reason = _pearson(xs, ys)
            correlations.append({"x": left, "y": right, "method": "Pearson", "complete_case_n": len(pairs),
                                 "r": value, "unavailable_reason": reason, "p_value": None})
    inference = None
    if outcome is not None or group is not None:
        if outcome is None or group is None:
            raise PipelineError("--outcome and --group must be supplied together")
        inference = stats_core.independent_analysis(data, outcome, group, posthoc=posthoc)
    return {"descriptive": descriptive, "correlations": correlations,
            "inference": inference, "inferential_tests": [inference] if inference is not None else [],
            "test_policy": ("Explicit independent-group analysis; paired/repeated-measures designs are not supported."
                            if inference is not None else
                            "No automatic hypothesis tests, p-values, effect sizes, or causal claims; inference requires explicit --outcome and --group."),
            "correlation_policy": "Pearson r uses pairwise complete cases and no significance test; n is reported for every pair."}


def _inspect_png(path):
    raw = Path(path).read_bytes()
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise PipelineError(f"invalid PNG: {path}")
    width, height = struct.unpack(">II", raw[16:24])
    dpi = None
    offset = 8
    while offset + 12 <= len(raw):
        length = struct.unpack(">I", raw[offset:offset + 4])[0]
        kind = raw[offset + 4:offset + 8]
        chunk = raw[offset + 8:offset + 8 + length]
        if kind == b"pHYs" and len(chunk) == 9 and chunk[8] == 1:
            xppm, yppm = struct.unpack(">II", chunk[:8])
            dpi = round((xppm + yppm) / 2.0 * 0.0254, 2)
        offset += length + 12
    try:
        from PIL import Image
        with Image.open(path) as image:
            image.verify()
    except ImportError:
        pass
    return {"path": str(Path(path).resolve()), "format": "PNG", "dims": [width, height],
            "width_px": width, "height_px": height, "dpi": dpi, "requested_dpi": 300,
            "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _inspect_pdf(path):
    raw = Path(path).read_bytes()
    if len(raw) < 100 or not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-2048:]:
        raise PipelineError(f"invalid PDF: {path}")
    return {"path": str(Path(path).resolve()), "format": "PDF", "vector": True,
            "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def make_figure(data, fields, png_path, pdf_path, outcome=None, group=None):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception as exc:
        raise PipelineError(f"Matplotlib is required for the run/visualize stage: {exc}")
    numeric = [entry["raw"] for entry in fields["field_map"] if entry["inferred_type"] == "numeric"]
    categorical = [entry["raw"] for entry in fields["field_map"] if entry["inferred_type"] == "categorical"]
    fig, ax = plt.subplots(figsize=(4.2, 3.0))
    fig.patch.set_facecolor("white")
    matplotlib.rcParams.update({"font.size": 8, "pdf.fonttype": 42, "savefig.dpi": 300})
    spec, caption, n_plotted = {}, "", 0
    if outcome is not None and group is not None:
        if outcome not in data["columns"] or group not in data["columns"]:
            raise PipelineError("requested outcome/group column is missing for the figure")
        categories, series = [], []
        pairs = [(g, to_float(v)) for g, v in zip(data["columns"][group], data["columns"][outcome])
                 if not is_missing(g) and to_float(v) is not None]
        categories = list(dict.fromkeys(g for g, _ in pairs))
        if len(categories) > 12:
            raise PipelineError("requested group boxplot supports at most 12 observed categories")
        for category in categories:
            series.append([value for observed, value in pairs if observed == category])
        if not any(series):
            raise PipelineError("requested outcome/group figure has no joint complete cases")
        box = ax.boxplot(series, tick_labels=[str(value) for value in categories], patch_artist=True, showfliers=True)
        for patch in box["boxes"]:
            patch.set_facecolor("#0072B2"); patch.set_alpha(0.65)
        for median in box["medians"]:
            median.set_color("black")
        ax.set_xlabel(group); ax.set_ylabel(outcome); ax.tick_params(axis="x", rotation=35)
        ax.set_title("Observed outcome by independent group")
        spec = {"type": "boxplot", "x": group, "y": outcome,
                "complete_case_n": len(pairs), "category_n": dict(zip(map(str, categories), map(len, series))),
                "groups": [{"name": category, "n": len(values)} for category, values in zip(categories, series)]}
        caption = f"Figure 1. Boxplots of {outcome} by {group}; joint complete cases n={len(pairs)}. Boxes show observed quartiles; no significance annotations are drawn."
        n_plotted = len(pairs)
    elif len(numeric) >= 2:
        x, y = numeric[:2]
        pairs = [(to_float(a), to_float(b)) for a, b in zip(data["columns"][x], data["columns"][y])]
        pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
        if not pairs:
            raise PipelineError("selected scatter columns have no complete numeric rows")
        ax.scatter([p[0] for p in pairs], [p[1] for p in pairs], s=24, color="#0072B2",
                   marker="o", alpha=0.8, edgecolor="black", linewidth=0.3)
        ax.set_xlabel(x); ax.set_ylabel(y); ax.set_title("Pairwise complete-case scatter")
        spec = {"type": "scatter", "x": x, "y": y, "complete_case_n": len(pairs)}
        caption = f"Figure 1. Scatter plot of {x} and {y}; pairwise complete cases n={len(pairs)}. No fit, error bars, or significance test is drawn."
        n_plotted = len(pairs)
    elif numeric and categorical:
        value, group = numeric[0], categorical[0]
        categories = list(dict.fromkeys(str(v) if not is_missing(v) else "(missing)" for v in data["columns"][group]))
        if len(categories) > 12:
            raise PipelineError("automatic boxplot supports at most 12 categories; facet/aggregate explicitly instead")
        series = []
        for category in categories:
            values = [to_float(v) for v, g in zip(data["columns"][value], data["columns"][group])
                      if (str(g) if not is_missing(g) else "(missing)") == category and to_float(v) is not None]
            series.append(values)
        if not any(series):
            raise PipelineError("selected boxplot has no numeric values")
        box = ax.boxplot(series, tick_labels=categories, patch_artist=True, showfliers=True)
        for patch in box["boxes"]:
            patch.set_facecolor("#0072B2"); patch.set_alpha(0.65)
        for median in box["medians"]:
            median.set_color("black")
        ax.set_xlabel(group); ax.set_ylabel(value); ax.tick_params(axis="x", rotation=35)
        ax.set_title("Observed values by category")
        spec = {"type": "boxplot", "x": group, "y": value, "category_n": dict(zip(categories, map(len, series)))}
        caption = f"Figure 1. Boxplots of {value} by {group}; boxes show observed quartiles and points beyond whiskers remain visible. No error bars or significance annotations are drawn."
        n_plotted = sum(map(len, series))
    elif numeric:
        value = numeric[0]
        values = [to_float(v) for v in data["columns"][value]]
        values = [v for v in values if v is not None]
        if not values:
            raise PipelineError("selected histogram has no numeric values")
        ax.hist(values, bins=10, color="#0072B2", edgecolor="black", linewidth=0.5)
        ax.set_xlabel(value); ax.set_ylabel("Count"); ax.set_title("Observed distribution")
        spec = {"type": "histogram", "x": value, "n": len(values)}
        caption = f"Figure 1. Histogram of {value}; non-missing numeric n={len(values)}. No density, error bars, or significance annotations are drawn."
        n_plotted = len(values)
    elif categorical:
        group = categorical[0]
        values = [str(v) if not is_missing(v) else "(missing)" for v in data["columns"][group]]
        categories = list(dict.fromkeys(values))
        if len(categories) > 30:
            raise PipelineError("automatic count bar chart supports at most 30 categories")
        counts = [values.count(category) for category in categories]
        ax.bar(range(len(categories)), counts, color="#0072B2", edgecolor="black", linewidth=0.5)
        ax.set_xticks(range(len(categories)), categories, rotation=45, ha="right")
        ax.set_ylim(bottom=0); ax.set_ylabel("Count"); ax.set_xlabel(group)
        spec = {"type": "bar_count", "x": group, "counts": dict(zip(categories, counts)), "zero_baseline": True}
        caption = f"Figure 1. Counts of {group}; bar lengths start at zero. No error bars or significance annotations are drawn."
        n_plotted = len(values)
    else:
        raise PipelineError("no numeric or categorical column is suitable for the minimal automatic figure")
    fig.tight_layout()
    Path(png_path).parent.mkdir(parents=True, exist_ok=True)
    Path(pdf_path).parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(png_path, dpi=300, bbox_inches="tight")
    fig.savefig(pdf_path, dpi=300, bbox_inches="tight")
    plt.close(fig)
    png_info = _inspect_png(png_path); pdf_info = _inspect_pdf(pdf_path)
    if png_info["dpi"] is None or abs(png_info["dpi"] - 300) > 0.1:
        raise PipelineError(f"PNG measured dpi {png_info['dpi']} != 300")
    return [png_info, pdf_info], spec, caption, n_plotted


def _figure_alignment_errors(spec, stats, outcome=None, group=None):
    """Check that an explicit comparison and its figure use identical rows/groups."""
    errors = []
    inference = stats.get("inference") if isinstance(stats, dict) else None
    if outcome is None and group is None:
        if inference is not None:
            errors.append("figure request has no outcome/group but statistics contain inference")
        return errors
    if outcome is None or group is None or not isinstance(inference, dict):
        errors.append("explicit figure request requires paired outcome/group and statistics.inference")
        return errors
    if inference.get("outcome") != outcome or inference.get("group") != group:
        errors.append("figure request and statistics.inference outcome/group differ")
    if spec.get("type") != "boxplot" or spec.get("x") != group or spec.get("y") != outcome:
        errors.append("explicit outcome/group figure must be the matching grouped boxplot")
    expected_n = inference.get("n_complete")
    if spec.get("n_plotted") != expected_n or spec.get("complete_case_n") != expected_n:
        errors.append("figure n_plotted/complete_case_n does not match inference.n_complete")
    descriptions = inference.get("group_descriptives")
    if not isinstance(descriptions, list):
        errors.append("inference.group_descriptives must be a list for figure alignment")
        return errors
    expected_groups = [{"name": item.get("name"), "n": item.get("n")}
                       for item in descriptions if isinstance(item, dict)]
    if len(expected_groups) != len(descriptions) or spec.get("groups") != expected_groups:
        errors.append("figure group order/n does not match inference group_descriptives")
    counts = [item["n"] for item in expected_groups]
    if not all(isinstance(n, int) and not isinstance(n, bool) for n in counts) or sum(counts) != expected_n:
        errors.append("inference group n values do not sum to n_complete")
    return errors


def _load_json(path):
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _same_inputs(expected, recorded):
    def simplified(items):
        return [{"path": item.get("path"), "sha256": item.get("sha256"),
                 "options": item.get("options")} for item in items]
    return simplified(expected) == simplified(recorded or [])


def execute_pipeline(args, resume=False):
    case_path = Path(args.case); data_path = Path(args.data)
    work = Path(args.work); output = Path(args.output)
    suffix = data_path.suffix.lower()
    if suffix not in {".csv", ".tsv", ".json", ".db", ".sqlite", ".sqlite3"}:
        raise PipelineError("run/resume supports CSV/TSV/JSON and .db/.sqlite/.sqlite3")
    outcome, group = getattr(args, "outcome", None), getattr(args, "group", None)
    posthoc = getattr(args, "posthoc", "holm")
    design = getattr(args, "design", "independent")
    if (outcome is None) != (group is None):
        raise PipelineError("--outcome and --group must be supplied together")
    if design != "independent" or getattr(args, "paired", False) or getattr(args, "pair_id", None):
        raise PipelineError("paired/repeated-measures designs are explicitly unsupported; this runner accepts independent groups only")
    if outcome is None and posthoc != "holm":
        raise PipelineError("--posthoc requires explicit --outcome and --group")
    case = _load_json(case_path)
    if not isinstance(case, dict) or not case.get("case_id"):
        raise PipelineError("case must be an object with non-empty case_id")
    if not data_path.is_file():
        raise PipelineError(f"data file not found: {data_path}")
    table, query = getattr(args, "table", None), getattr(args, "query", None)
    if suffix not in {".db", ".sqlite", ".sqlite3"} and (table is not None or query is not None):
        raise PipelineError("--table/--query are valid only for SQLite input")
    work.mkdir(parents=True, exist_ok=True); output.mkdir(parents=True, exist_ok=True)
    checkpoints_dir = work / "checkpoints"; checkpoints_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = checkpoints_dir / "manifest.json"
    manifest = _load_json(manifest_path) if resume and manifest_path.is_file() else {"stages": []}
    manifest.update({"case_id": case["case_id"], "pipeline": STAGES, "pipeline_status": "running",
                     "capability": "CSV/TSV/JSON/SQLite descriptive statistics; optional explicit independent-group inference; one real figure"})
    _json_dump(manifest_path, manifest)
    source_path = Path(__file__).resolve(); stats_source_path = Path(stats_core.__file__).resolve()
    records = {}

    def load_record(stage):
        path = checkpoints_dir / f"{stage}.json"
        return _load_json(path) if path.is_file() else None

    def stage(stage_name, input_specs, producer):
        expected = []
        for input_spec in input_specs:
            path, rows = input_spec[:2]
            item = _artifact(path, rows)
            if len(input_spec) == 3:
                item["options"] = input_spec[2]
            expected.append(item)
        previous = load_record(stage_name) if resume else None
        if previous and previous.get("status") == "complete":
            if not _same_inputs(expected, previous.get("inputs", [])):
                print(f"resume: rerun {stage_name}; input hash or table/query/analysis options changed")
            else:
                try:
                    for item in previous.get("outputs", []):
                        current = _artifact(item["path"], item.get("n_rows"))
                        if current["sha256"] != item["sha256"]:
                            raise PipelineError("output hash changed")
                    records[stage_name] = previous
                    print(f"resume: skip {stage_name}; all input/output SHA256 values match")
                    return previous
                except Exception:
                    print(f"resume: rerun {stage_name}; output missing or hash mismatch")
        try:
            outputs = producer()
            row_counts = [item["n_rows"] for item in outputs if isinstance(item.get("n_rows"), int)]
            record = {"stage": stage_name, "status": "complete", "inputs": expected, "outputs": outputs,
                      "n_rows": row_counts[0] if row_counts else None,
                      "rows_before": row_counts[0] if row_counts else None,
                      "rows_after": row_counts[-1] if row_counts else None}
            _json_dump(checkpoints_dir / f"{stage_name}.json", record)
            records[stage_name] = record
            manifest["stages"] = [item for item in manifest.get("stages", []) if item.get("stage") != stage_name] + [record]
            manifest["stages"].sort(key=lambda item: STAGES.index(item["stage"]))
            _json_dump(manifest_path, manifest)
            return record
        except Exception as exc:
            failure = {"stage": stage_name, "status": "failed", "status_reason": str(exc), "inputs": expected, "outputs": []}
            _json_dump(checkpoints_dir / f"{stage_name}.json", failure)
            manifest["stages"] = [item for item in manifest.get("stages", []) if item.get("stage") != stage_name] + [failure]
            manifest["pipeline_status"] = "failed"
            _json_dump(manifest_path, manifest)
            raise

    raw_snapshot = work / "raw_snapshot" / data_path.name
    aligned_path = work / "aligned.json"; field_map_path = work / "field_map.json"

    def import_stage():
        raw_snapshot.parent.mkdir(parents=True, exist_ok=True)
        # All input types, especially SQLite, are snapshotted before any read.
        shutil.copyfile(data_path, raw_snapshot)
        if raw_snapshot.suffix.lower() in {".csv", ".tsv"}:
            data = read_csv(raw_snapshot)
        elif raw_snapshot.suffix.lower() == ".json":
            data = _read_json_data(raw_snapshot)
        else:
            data = read_db(raw_snapshot, table=table, query=query)
        if not data["meta"]["n_rows"]:
            raise PipelineError("input contains no rows")
        fields = field_align(data)
        data["meta"]["source"] = str(data_path.resolve())
        data["meta"]["snapshot"] = str(raw_snapshot.resolve())
        _json_dump(aligned_path, data); _json_dump(field_map_path, fields)
        rows = data["meta"]["n_rows"]
        return [_artifact(raw_snapshot, rows), _artifact(aligned_path, rows), _artifact(field_map_path, rows)]

    input_options = {"format": suffix, "table": table, "query": query}
    stage("import", [(case_path, None), (data_path, None, input_options),
                     (source_path, None), (stats_source_path, None)], import_stage)
    clean_path = work / "clean.json"; cleaning_path = work / "cleaning.json"

    def clean_stage():
        data = _load_json(aligned_path); fields = _load_json(field_map_path)
        n_rows = data["meta"]["n_rows"]
        duplicate_rows = profile(data).get("duplicate_rows", 0)
        cleaning = {"rows_before": n_rows, "rows_after": n_rows, "steps": [
            {"rule": "mark textual missing tokens; retain rows and values", "rows_before": n_rows, "rows_after": n_rows,
             "rows_removed": 0, "reason": "no deletion or imputation is justified without a task-specific rule"},
            {"rule": "report exact duplicate rows; retain them", "rows_before": n_rows, "rows_after": n_rows,
             "rows_removed": 0, "duplicate_rows": duplicate_rows, "reason": "duplicates are not automatically erroneous"}],
            "missing_by_field": {entry["raw"]: entry["missing"] for entry in fields["field_map"]}}
        _json_dump(clean_path, data); _json_dump(cleaning_path, cleaning)
        return [_artifact(clean_path, n_rows), _artifact(cleaning_path, n_rows)]

    stage("clean", [(raw_snapshot, None), (aligned_path, None), (field_map_path, None),
                    (source_path, None), (stats_source_path, None)], clean_stage)
    stats_path = work / "stats.json"
    analysis_options = {"design": "independent", "outcome": outcome, "group": group,
                        "posthoc": posthoc if outcome is not None else None}

    def stats_stage():
        clean_data = _load_json(clean_path)
        stats = compute_stats(clean_data, _load_json(field_map_path), outcome, group, posthoc)
        _json_dump(stats_path, stats)
        return [_artifact(stats_path, clean_data["meta"]["n_rows"])]

    stage("stats", [(clean_path, None), (field_map_path, None),
                    (source_path, None, analysis_options), (stats_source_path, None)], stats_stage)
    png_path = output / "analysis_figure.png"; pdf_path = output / "analysis_figure.pdf"
    plot_code = output / "analysis_figure.py"; plot_stats_code = output / "stats_core.py"
    figure_spec_path = work / "figure_spec.json"
    caption_path = output / "analysis_figure_caption.md"; invocation_path = work / "figure_invocation.json"

    def visualize_stage():
        data = _load_json(clean_path); fields = _load_json(field_map_path)
        stats = _load_json(stats_path)
        figures, spec, caption, n_plotted = make_figure(data, fields, png_path, pdf_path, outcome, group)
        shutil.copyfile(source_path, plot_code); shutil.copyfile(stats_source_path, plot_stats_code)
        spec.update({"caption": caption, "n_plotted": n_plotted, "figures": figures})
        alignment_errors = _figure_alignment_errors(spec, stats, outcome, group)
        if alignment_errors:
            raise PipelineError("; ".join(alignment_errors))
        _json_dump(figure_spec_path, spec)
        caption_path.write_text(caption + "\n", encoding="utf-8")
        command = [sys.executable, str(plot_code.resolve()), "run", "--case", str(case_path.resolve()),
                   "--data", str(data_path.resolve()), "--work", str(work.resolve()), "--output", str(output.resolve())]
        for flag, value in (("--table", table), ("--query", query), ("--outcome", outcome), ("--group", group)):
            if value is not None:
                command += [flag, str(value)]
        if outcome is not None:
            command += ["--posthoc", posthoc, "--design", "independent"]
        _json_dump(invocation_path, {"python": sys.executable, "script": str(plot_code.resolve()),
                                     "stats_core": str(plot_stats_code.resolve()), "command": command})
        return [_artifact(png_path), _artifact(pdf_path), _artifact(plot_code), _artifact(plot_stats_code),
                _artifact(figure_spec_path, n_plotted), _artifact(caption_path), _artifact(invocation_path)]

    stage("visualize", [(clean_path, None), (field_map_path, None), (stats_path, None),
                        (case_path, None, {"output_dir": str(output.resolve())}),
                        (data_path, None, input_options),
                        (source_path, None, analysis_options), (stats_source_path, None)], visualize_stage)
    report_path = output / "report.md"

    def report_stage():
        data = _load_json(clean_path); fields = _load_json(field_map_path); stats = _load_json(stats_path)
        cleaning = _load_json(cleaning_path); spec = _load_json(figure_spec_path)
        def fmt(value):
            if value is None:
                return "n/a"
            if isinstance(value, list):
                return "[" + ", ".join(fmt(item) for item in value) + "]"
            return f"{value:.6g}" if isinstance(value, (int, float)) else str(value)
        lines = ["# Analysis report", "", f"Case: `{case['case_id']}`", "",
                 "## Scope and data", "", f"Source: `{data['meta']['source']}`  ",
                 f"Rows: {data['meta']['n_rows']}; columns: {len(data['columns'])}.  ",
                 "Units and semantics not present in the input remain unknown; none were guessed.", "",
                 "## Field alignment", "", "| Field | Inferred type | Missing | Unique | Unit |", "|---|---|---:|---:|---|"]
        if data["meta"].get("table") is not None:
            lines[6:6] = [f"SQLite table: `{data['meta']['table']}`; the original DB was snapshotted before read-only access.", ""]
        elif data["meta"].get("query") is not None:
            lines[6:6] = [f"SQLite read-only query: `{data['meta']['query']}`; the original DB was snapshotted before access.", ""]
        for entry in fields["field_map"]:
            lines.append(f"| {entry['raw']} | {entry['inferred_type']} | {entry['missing']} | {entry['unique']} | {entry['unit']} |")
        lines += ["", "## Cleaning", "", f"Rows before/after: {cleaning['rows_before']}/{cleaning['rows_after']}. No imputation, outlier removal, or duplicate removal was performed.", "",
                  "## Descriptive statistics", "", "| Variable | n | Mean | Sample SD | Median | Min | Max |", "|---|---:|---:|---:|---:|---:|---:|"]
        for name, values in stats["descriptive"].items():
            lines.append(f"| {name} | {values['n']} | {fmt(values['mean'])} | {fmt(values['sd_sample'])} | {fmt(values['median'])} | {fmt(values['min'])} | {fmt(values['max'])} |")
        lines += ["", "## Correlations (pairwise complete cases)", "", "| x | y | n | Pearson r |", "|---|---|---:|---:|"]
        if stats["correlations"]:
            for item in stats["correlations"]:
                lines.append(f"| {item['x']} | {item['y']} | {item['complete_case_n']} | {'n/a' if item['r'] is None else format(item['r'], '.6g')} |")
        else:
            lines.append("| n/a | n/a | 0 | n/a |")
        inference = stats.get("inference")
        if inference is None:
            lines += ["", "No automatic hypothesis test, p-value, effect size, or causal conclusion is produced. Explicit --outcome/--group was not requested."]
        else:
            lines += ["", "## Independent-group inference (explicit request)", "",
                      f"Outcome: `{inference['outcome']}`; grouping column: `{inference['group']}`. Design: independent groups only; no pairing or repeated-measures analysis is claimed.", "",
                      f"Joint complete-case policy: {inference['n_complete']} retained and {inference['n_excluded']} excluded from {inference['n_input']} rows. Exclusion is based only on missing/unparseable outcome or missing group in the same original row.", "",
                      "| Group | n | Mean | Sample SD | Mean 95% CI |", "|---|---:|---:|---:|---:|"]
            for description in inference["group_descriptives"]:
                lines.append(f"| {description['name']} | {description['n']} | {fmt(description['mean'])} | {fmt(description['sd_sample'])} | {fmt(description['mean_ci'])} |")
            lines += ["", "### Assumptions and method selection", ""]
            for name, assumption in zip(inference["group_names"], inference["assumption_normality"]):
                lines.append(f"- `{name}`: {assumption['method']}, W={fmt(assumption.get('W'))}, p={fmt(assumption.get('p'))}, status={assumption['status']}. {assumption.get('reason') or assumption.get('conclusion')}")
            variance_check = inference["assumption_variance_homogeneity"]
            lines.append(f"- Variance: {variance_check['method']}, statistic={fmt(variance_check.get('statistic'))}, p={fmt(variance_check.get('p'))}, status={variance_check['status']}. {variance_check.get('reason') or variance_check.get('conclusion')}")
            effect = inference.get("effect_size") or {}
            lines += ["", "### Test, effect size, and uncertainty", "",
                      f"Selected test: **{inference['test']}**; status={inference.get('status', 'success')}; statistic={fmt(inference.get('statistic'))}; df={fmt(inference.get('df'))}; p={fmt(inference.get('p'))}.",
                      f"Effect size: {fmt(effect.get('type'))}={fmt(effect.get('value'))}; CI={fmt(effect.get('ci'))}."]
            if effect.get("reason"):
                lines.append("Effect size unavailable: " + str(effect["reason"]))
            if effect.get("ci_note"):
                lines.append("Effect-size CI: " + str(effect["ci_note"]))
            if inference.get("reason"):
                lines.append(f"Unavailable reason: {inference['reason']}. An unavailable assumption or test is not reported as a passed assumption or a null result.")
            if inference.get("method_note"):
                lines.append(inference["method_note"])
            lines += ["", "A non-significant p-value is not evidence of equivalence. These observational comparisons do not establish causation; confidence intervals and p-values quantify only the stated method's uncertainty.", "",
                      "### Excluded rows (zero-based input row_index)", ""]
            if inference["excluded_rows"]:
                for item in inference["excluded_rows"]:
                    lines.append(f"- row_index={item['row_index']}: group={item['group']!r}, outcome={item['outcome']!r}; {item['reason']}")
            else:
                lines.append("None.")
            posthoc = inference.get("posthoc")
            if posthoc:
                lines += ["", "### Multiple comparisons", "", f"Method: {posthoc['method']}; status={posthoc['status']}.", ""]
                if posthoc.get("reason"):
                    lines.append(posthoc["reason"])
                if posthoc.get("results"):
                    lines += ["| Group 1 | Group 2 | Mean difference | Effect size | Raw p | Adjusted p | Mean-difference CI |", "|---|---|---:|---|---:|---:|---:|"]
                    for item in posthoc["results"]:
                        item_effect = item.get("effect_size") or {}
                        effect_text = (f"{fmt(item_effect.get('type'))}={fmt(item_effect.get('value'))}"
                                       if item_effect else "n/a")
                        lines.append(f"| {item['group1']} | {item['group2']} | {fmt(item.get('mean_difference'))} | {effect_text} | {fmt(item.get('p'))} | {fmt(item.get('adjusted_p'))} | {fmt(item.get('ci'))} |")
                    if any((item.get("effect_size") or {}).get("type") == "rank-biserial correlation"
                           for item in posthoc["results"]):
                        lines += ["", "Pairwise Mann-Whitney effect is rank-biserial correlation `2*U1/(n1*n2)-1` (positive means group 1 > group 2); its CI is not implemented and remains null. Mean difference is descriptive, not the Mann-Whitney estimand."]
        lines += ["", "## Figure", "", "![Analysis figure](analysis_figure.png)", "", spec["caption"], "",
                  "Files: [PDF](analysis_figure.pdf), [plot code](analysis_figure.py), [statistics core](stats_core.py).", "",
                  "## Limitations", "", "The runner supports CSV/TSV/JSON and one SQLite table or one read-only SELECT/WITH extraction, descriptive statistics, pairwise-complete Pearson correlations, explicit independent-group comparisons, and one figure. It does not implement automatic multi-table joins, domain-specific cleaning, paired/repeated-measures tests, or causal inference.", ""]
        report_path.write_text("\n".join(lines), encoding="utf-8")
        if "{{" in report_path.read_text(encoding="utf-8"):
            raise PipelineError("generated report contains residual placeholders")
        return [_artifact(report_path, data["meta"]["n_rows"])]

    stage("report", [(clean_path, None), (stats_path, None), (figure_spec_path, None), (png_path, None), (pdf_path, None),
                     (cleaning_path, None), (field_map_path, None),
                     (case_path, None, {"output_dir": str(output.resolve())}),
                     (source_path, None, analysis_options), (stats_source_path, None)], report_stage)
    manifest["pipeline_status"] = "success"
    _json_dump(manifest_path, manifest)
    checkpoint_summaries = [{"stage": name, "status": records[name]["status"],
                             "checkpoint": str((checkpoints_dir / f"{name}.json").resolve())} for name in STAGES]
    spec = _load_json(figure_spec_path); stats = _load_json(stats_path); data = _load_json(clean_path)
    uncertainty = ["Units require a data dictionary."]
    if stats.get("inference") is None:
        uncertainty.append("No inferential analysis was requested or automatically performed.")
    else:
        uncertainty.append("Only the explicit independent-group comparison was performed; paired/repeated-measures and causal claims are unsupported.")
        if stats["inference"].get("status") == "unavailable":
            uncertainty.append(stats["inference"].get("reason", "The selected inferential test was unavailable."))
    draft = {
        "case_id": case["case_id"], "status": "success", "pipeline": STAGES,
        "analysis_request": analysis_options,
        "data_summary": {"source": str(data_path.resolve()), "table": data["meta"].get("table"),
                         "query": data["meta"].get("query"), "snapshot": data["meta"].get("snapshot"),
                         "n_rows": data["meta"]["n_rows"], "n_cols": len(data["columns"])},
        "field_map": _load_json(field_map_path)["field_map"], "cleaning": _load_json(cleaning_path),
        "statistics": stats, "figures": spec["figures"],
        "report": {"path": str(report_path.resolve()), "numbers_from": str(stats_path.resolve())},
        "figure_spec": {"path": str(figure_spec_path.resolve())},
        "checkpoints": checkpoint_summaries,
        "manifest": {"path": str(manifest_path.resolve())},
        "caption": spec["caption"],
        "evidence": [{"claim": "five-stage resumable execution", "source": str(manifest_path.resolve())},
                     {"claim": "actual plotting code", "source": str(plot_code.resolve())},
                     {"claim": "descriptive statistics and correlations", "source": str(stats_path.resolve())}],
        "uncertainty": uncertainty,
        "unreported": [], "conflicts": [], "change_log": [],
    }
    draft_path = work / "result_draft.json"; _json_dump(draft_path, draft)
    return {"status": "success", "draft": str(draft_path.resolve()), "manifest": str(manifest_path.resolve()),
            "stages": checkpoint_summaries, "figures": spec["figures"], "report": str(report_path.resolve())}


def _get_path(value, dotted):
    current = value
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _contract_requirements(contract):
    required, properties, recognized = [], {}, False
    if isinstance(contract, list):
        recognized = True
        for item in contract:
            if isinstance(item, str):
                required.append(item)
            elif isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("required", True):
                required.append(item["name"]); properties[item["name"]] = item
    elif isinstance(contract, dict):
        if isinstance(contract.get("schema"), dict):
            return _contract_requirements(contract["schema"])
        for key in ("required", "required_fields"):
            if isinstance(contract.get(key), list) and all(isinstance(v, str) for v in contract[key]):
                required.extend(contract[key]); recognized = True
            elif isinstance(contract.get(key), dict):
                recognized = True
                for name, spec in contract[key].items():
                    required.append(name)
                    properties[name] = {"type": spec} if isinstance(spec, str) else spec
        if isinstance(contract.get("properties"), dict):
            properties.update(contract["properties"]); recognized = True
        fields = contract.get("fields")
        if isinstance(fields, list):
            recognized = True
            for item in fields:
                if isinstance(item, str):
                    required.append(item)
                elif isinstance(item, dict) and isinstance(item.get("name"), str):
                    properties[item["name"]] = item
                    if item.get("required", False):
                        required.append(item["name"])
        elif isinstance(fields, dict):
            recognized = True; properties.update(fields)
            for name, spec in fields.items():
                if spec is True or (isinstance(spec, dict) and spec.get("required", False)):
                    required.append(name)
                elif isinstance(spec, str):
                    required.append(name); properties[name] = {"type": spec}
        if not recognized and contract and all(isinstance(v, (dict, bool, str)) for v in contract.values()):
            recognized = True; properties.update(contract)
            for name, spec in contract.items():
                if spec is True or (isinstance(spec, dict) and spec.get("required", False)):
                    required.append(name)
                elif isinstance(spec, str):
                    required.append(name); properties[name] = {"type": spec}
    return list(dict.fromkeys(required)), properties, recognized


def _looks_like_path(value):
    return isinstance(value, str) and bool(value.strip()) and "\n" not in value and "{{" not in value and bool(
        re.search(r"\.(png|pdf|json|csv|md|py|txt|tsv|sqlite3?|db)$", value, re.I) or "/" in value or "\\" in value)


def _artifact_references(value):
    refs = []
    path_keys = {"path", "file", "artifact", "output_path", "report_path", "script_path", "snapshot_path", "caption_path", "checkpoint", "numbers_from"}
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = key.lower()
            if normalized in path_keys or normalized.endswith("_path"):
                if isinstance(item, str):
                    refs.append((key, item))
            elif normalized in {"report", "script", "snapshot"} and _looks_like_path(item):
                refs.append((key, item))
            elif normalized == "source" and "claim" in value and _looks_like_path(item):
                refs.append((key, item))
            elif normalized in {"figures", "artifacts", "outputs"} and isinstance(item, list):
                for child in item:
                    if isinstance(child, str) and _looks_like_path(child):
                        refs.append((key, child))
                    else:
                        refs.extend(_artifact_references(child))
            elif isinstance(item, (dict, list)):
                refs.extend(_artifact_references(item))
    elif isinstance(value, list):
        for item in value:
            refs.extend(_artifact_references(item))
    return refs


def _resolve_artifact(reference, output_path, draft_path):
    candidate = Path(reference)
    if candidate.is_absolute():
        return candidate
    output_candidate = Path(output_path).parent / candidate
    draft_candidate = Path(draft_path).parent / candidate
    if output_candidate.is_file():
        return output_candidate
    if draft_candidate.is_file():
        return draft_candidate
    return output_candidate


def _validate_figures(figures, output_path, draft_path):
    errors, checks = [], []
    if not isinstance(figures, list):
        return ["figures must be a list"], checks
    for index, entry in enumerate(figures):
        if not isinstance(entry, dict):
            errors.append(f"figures[{index}] must be an object"); continue
        try:
            path = _resolve_artifact(entry.get("path", ""), output_path, draft_path)
            fmt = str(entry.get("format", "")).upper()
            if fmt in {"PNG", "PDF"} and path.suffix.lower() != "." + fmt.lower():
                errors.append(f"figures[{index}] format {fmt} conflicts with extension {path.suffix}")
                continue
            if fmt == "PNG" or path.suffix.lower() == ".png":
                actual = _inspect_png(path)
                if entry.get("dims") is not None and entry["dims"] != actual["dims"]:
                    errors.append(f"figures[{index}] dims do not match PNG")
                if "width_px" in entry and "height_px" in entry and [entry["width_px"], entry["height_px"]] != actual["dims"]:
                    errors.append(f"figures[{index}] width/height do not match PNG")
                if entry.get("dpi") is not None and actual["dpi"] is not None and abs(float(entry["dpi"]) - actual["dpi"]) > 0.1:
                    errors.append(f"figures[{index}] dpi does not match PNG")
                if entry.get("sha256") and entry["sha256"] != actual["sha256"]:
                    errors.append(f"figures[{index}] sha256 does not match PNG")
                if entry.get("bytes") is not None and entry["bytes"] != actual["bytes"]:
                    errors.append(f"figures[{index}] bytes do not match PNG")
                checks.append(actual)
            elif fmt == "PDF" or path.suffix.lower() == ".pdf":
                actual = _inspect_pdf(path)
                if entry.get("sha256") and entry["sha256"] != actual["sha256"]:
                    errors.append(f"figures[{index}] sha256 does not match PDF")
                if entry.get("bytes") is not None and entry["bytes"] != actual["bytes"]:
                    errors.append(f"figures[{index}] bytes do not match PDF")
                checks.append(actual)
            else:
                errors.append(f"figures[{index}] has unknown format")
        except Exception as exc:
            errors.append(f"figures[{index}]: {exc}")
    return errors, checks


def _validate_success_evidence(result, output_path, draft_path):
    """Re-read the immutable stage chain and bind the draft to its exact artifacts."""
    errors = []
    summaries = result.get("checkpoints")
    if not isinstance(summaries, list):
        return ["checkpoints must be a list for successful finalization"]
    by_stage = {}
    for summary in summaries:
        if not isinstance(summary, dict) or summary.get("stage") not in STAGES:
            errors.append("checkpoint summary has an unknown or missing stage")
            continue
        stage_name = summary["stage"]
        if stage_name in by_stage:
            errors.append(f"duplicate checkpoint summary: {stage_name}")
        else:
            by_stage[stage_name] = summary
    records = {}
    for stage_name in STAGES:
        summary = by_stage.get(stage_name)
        if summary is None:
            errors.append(f"missing checkpoint summary: {stage_name}")
            continue
        try:
            checkpoint_path = _resolve_artifact(summary.get("checkpoint", ""), output_path, draft_path)
            record = _load_json(checkpoint_path)
            if not isinstance(record, dict):
                raise PipelineError("checkpoint must be an object")
            records[stage_name] = record
            if record.get("stage") != stage_name or record.get("status") != "complete" or summary.get("status") != "complete":
                errors.append(f"checkpoint is not complete: {stage_name}")
            for kind in ("inputs", "outputs"):
                items = record.get(kind)
                if not isinstance(items, list) or not items:
                    errors.append(f"{stage_name} checkpoint has no {kind}")
                    continue
                for item in items:
                    actual = _artifact(item["path"], item.get("n_rows"))
                    for key in ("sha256", "bytes"):
                        if item.get(key) != actual[key]:
                            errors.append(f"{stage_name} {kind} {key} mismatch: {item['path']}")
        except Exception as exc:
            errors.append(f"cannot verify {stage_name} checkpoint chain: {exc}")

    request = result.get("analysis_request") or {}
    for stage_name in ("stats", "visualize", "report"):
        record = records.get(stage_name, {})
        option_items = [item for item in record.get("inputs", []) if isinstance(item, dict)
                        and isinstance(item.get("options"), dict) and "outcome" in item["options"]]
        if len(option_items) != 1 or option_items[0].get("options") != request:
            errors.append(f"{stage_name} analysis options do not match result.analysis_request")

    def declared_output(stage_name, filename):
        matches = [Path(item["path"]).resolve() for item in records.get(stage_name, {}).get("outputs", [])
                   if isinstance(item, dict) and Path(item.get("path", "")).name == filename]
        if len(matches) != 1:
            errors.append(f"{stage_name} checkpoint must declare exactly one {filename}")
            return None
        return matches[0]

    stats_path = declared_output("stats", "stats.json")
    report_path = declared_output("report", "report.md")
    figure_spec_path = declared_output("visualize", "figure_spec.json")
    png_path = declared_output("visualize", "analysis_figure.png")
    pdf_path = declared_output("visualize", "analysis_figure.pdf")
    report = result.get("report") if isinstance(result.get("report"), dict) else {}
    if stats_path is not None:
        if _resolve_artifact(report.get("numbers_from", ""), output_path, draft_path).resolve() != stats_path:
            errors.append("report.numbers_from is not the stats-stage stats.json")
        else:
            try:
                if _load_json(stats_path) != result.get("statistics"):
                    errors.append("result.statistics differs from report.numbers_from stats.json")
            except Exception as exc:
                errors.append(f"cannot compare result.statistics with stats.json: {exc}")
    if report_path is not None and _resolve_artifact(report.get("path", ""), output_path, draft_path).resolve() != report_path:
        errors.append("result.report.path is not the report-stage report.md")

    spec = None
    figure_spec = result.get("figure_spec") if isinstance(result.get("figure_spec"), dict) else {}
    if figure_spec_path is not None:
        if _resolve_artifact(figure_spec.get("path", ""), output_path, draft_path).resolve() != figure_spec_path:
            errors.append("result.figure_spec.path is not the visualize-stage figure_spec.json")
        else:
            try:
                spec = _load_json(figure_spec_path)
            except Exception as exc:
                errors.append(f"cannot read figure_spec.json: {exc}")
    if spec is not None:
        if spec.get("figures") != result.get("figures"):
            errors.append("result.figures differs from figure_spec.json")
        if spec.get("caption") != result.get("caption"):
            errors.append("result.caption differs from figure_spec.json")
        errors.extend(_figure_alignment_errors(spec, result.get("statistics") or {},
                                               request.get("outcome"), request.get("group")))
    expected_figures = {path for path in (png_path, pdf_path) if path is not None}
    actual_figures = set()
    figures = result.get("figures")
    for entry in figures if isinstance(figures, list) else []:
        if isinstance(entry, dict):
            actual_figures.add(_resolve_artifact(entry.get("path", ""), output_path, draft_path).resolve())
    if expected_figures != actual_figures:
        errors.append("result.figures are not exactly the visualize-stage PNG and PDF")

    try:
        manifest_reference = (result.get("manifest") or {}).get("path", "")
        manifest_path = _resolve_artifact(manifest_reference, output_path, draft_path)
        manifest = _load_json(manifest_path)
        if manifest.get("pipeline_status") != "success" or manifest.get("pipeline") != STAGES:
            errors.append("manifest is not a successful five-stage manifest")
        manifest_records = {item.get("stage"): item for item in manifest.get("stages", []) if isinstance(item, dict)}
        for stage_name, record in records.items():
            if manifest_records.get(stage_name) != record:
                errors.append(f"manifest stage differs from checkpoint: {stage_name}")
    except Exception as exc:
        errors.append(f"cannot verify manifest: {exc}")
    return errors


def finalize(case_path, draft_path, output_path):
    errors, warnings = [], []
    try:
        case = _load_json(case_path)
        if not isinstance(case, dict):
            raise PipelineError("case must be an object")
    except Exception as exc:
        case = {}; errors.append(f"case read failed: {exc}")
    try:
        draft = _load_json(draft_path)
        if not isinstance(draft, dict):
            raise PipelineError("draft must be an object")
    except Exception as exc:
        draft = {}; errors.append(f"draft read failed: {exc}")
    case_id = case.get("case_id")
    if not isinstance(case_id, (str, int)) or isinstance(case_id, bool) or (isinstance(case_id, str) and not case_id.strip()):
        errors.append("case.case_id must be a non-empty string or integer")
    if "case_id" not in draft or type(draft.get("case_id")) is not type(case_id) or draft.get("case_id") != case_id:
        errors.append("draft.case_id must exactly match case.case_id including JSON type")
    result = dict(draft); result["case_id"] = case_id
    if result.get("status") not in VALID_STATUSES:
        errors.append("draft.status must be explicitly set and valid")
    if result.get("status") != "success" and not str(result.get("status_reason", "")).strip():
        errors.append("non-success draft requires status_reason")
    required, properties, recognized = _contract_requirements(case.get("output_contract"))
    if case.get("output_contract") is not None and not recognized:
        warnings.append("unrecognized output_contract; no required fields inferred")
    for name in required:
        present, value = _get_path(result, name)
        if not present or value is None or (isinstance(value, str) and not value.strip()):
            errors.append(f"required output_contract field missing or empty: {name}")
    for name, spec in properties.items():
        present, value = _get_path(result, name)
        if not present or not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        types = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool}
        if expected in types and (not isinstance(value, types[expected]) or (expected in {"number", "integer"} and isinstance(value, bool))):
            errors.append(f"output_contract field {name} expected {expected}")
    artifact_checks = []
    for key, reference in _artifact_references(result):
        candidate = _resolve_artifact(reference, output_path, draft_path)
        exists = candidate.is_file() and candidate.stat().st_size > 0
        artifact_checks.append({"key": key, "declared": reference, "resolved": str(candidate.resolve()), "exists_nonempty": exists})
        if not exists:
            errors.append(f"referenced artifact missing or empty ({key}): {reference}")
    figure_errors, figure_checks = _validate_figures(result.get("figures", []), output_path, draft_path)
    errors.extend(figure_errors)
    if result.get("status") == "success":
        if not result.get("figures"):
            errors.append("successful pipeline finalization requires a real figure")
        report = result.get("report", {})
        report_reference = report.get("path", "") if isinstance(report, dict) else str(report)
        report_path = _resolve_artifact(report_reference, output_path, draft_path)
        try:
            if "{{" in report_path.read_text(encoding="utf-8"):
                errors.append("report contains residual {{...}} placeholders")
        except Exception as exc:
            errors.append(f"report cannot be reread: {exc}")
        checkpoints = result.get("checkpoints", [])
        completed = {item.get("stage") for item in checkpoints if isinstance(item, dict) and item.get("status") == "complete"}
        if completed != set(STAGES):
            errors.append(f"successful result requires all five completed stages; got {sorted(completed)}")
        request = result.get("analysis_request") or {}
        requested_outcome, requested_group = request.get("outcome"), request.get("group")
        if (requested_outcome is None) != (requested_group is None):
            errors.append("analysis_request outcome/group must be paired")
        elif requested_outcome is not None:
            inference = result.get("statistics", {}).get("inference")
            if not isinstance(inference, dict):
                errors.append("explicit outcome/group request requires statistics.inference")
            else:
                if inference.get("outcome") != requested_outcome or inference.get("group") != requested_group:
                    errors.append("statistics.inference does not match analysis_request outcome/group")
                required_keys = {"design", "test", "status", "statistic", "df", "p", "effect_size",
                                 "assumption_normality", "assumption_variance_homogeneity",
                                 "group_descriptives", "n_input", "n_complete", "n_excluded", "excluded_rows"}
                missing = sorted(required_keys - set(inference))
                if missing:
                    errors.append("explicit inference is incomplete; missing: " + ", ".join(missing))
                if inference.get("design") != "independent":
                    errors.append("only independent-group inference may be finalized by this runner")
                if inference.get("status") not in {"success", "unavailable"}:
                    errors.append("inference.status must be success or unavailable")
                if inference.get("status") == "unavailable" and not str(inference.get("reason", "")).strip():
                    errors.append("unavailable inference requires an explicit reason")
                if inference.get("status") == "unavailable" and inference.get("p") is not None:
                    errors.append("unavailable inference must not contain a p-value")
                if inference.get("status") == "success":
                    p_value = inference.get("p")
                    if p_value is None:
                        errors.append("successful inference requires a p-value")
                    elif isinstance(p_value, bool) or not isinstance(p_value, (int, float)) or not math.isfinite(p_value) or not 0 <= p_value <= 1:
                        errors.append("successful inference p-value must be finite and within [0,1]")
                if not isinstance(inference.get("effect_size"), dict):
                    errors.append("inference.effect_size must be an object")
                posthoc_result = inference.get("posthoc")
                if isinstance(posthoc_result, dict):
                    for item in posthoc_result.get("results", []):
                        if not isinstance(item, dict):
                            errors.append("posthoc results must be objects")
                            continue
                        if (posthoc_result.get("status") == "unavailable" or item.get("status") == "unavailable") and (
                                item.get("p") is not None or item.get("adjusted_p") is not None):
                            errors.append("unavailable posthoc comparison must not contain raw or adjusted p-values")
                descriptions = inference.get("group_descriptives", [])
                if not isinstance(descriptions, list) or len(descriptions) < 2:
                    errors.append("explicit inference requires at least two group descriptions")
                else:
                    for description in descriptions:
                        if not all(key in description for key in ("name", "n", "mean", "sd_sample", "mean_ci")):
                            errors.append("group description lacks n/mean/SD/mean CI")
                            break
                if inference.get("n_input") != inference.get("n_complete", 0) + inference.get("n_excluded", 0):
                    errors.append("inference joint complete-case counts do not reconcile")
                excluded_rows = inference.get("excluded_rows")
                if not isinstance(excluded_rows, list):
                    errors.append("inference.excluded_rows must be a list")
                elif inference.get("n_excluded") != len(excluded_rows):
                    errors.append("inference n_excluded does not match excluded_rows")
                if isinstance(descriptions, list) and descriptions:
                    group_counts = [item.get("n") for item in descriptions if isinstance(item, dict)]
                    if not all(isinstance(n, int) and not isinstance(n, bool) for n in group_counts):
                        errors.append("inference group n values must be integers")
                    elif sum(group_counts) != inference.get("n_complete"):
                        errors.append("inference group n values do not sum to n_complete")
                    if [item.get("name") for item in descriptions if isinstance(item, dict)] != inference.get("group_names"):
                        errors.append("inference group_descriptives order differs from group_names")
        errors.extend(_validate_success_evidence(result, output_path, draft_path))
    if errors:
        result["status"] = "partial"
        previous = str(result.get("status_reason", "")).strip()
        result["status_reason"] = (previous + "; " if previous else "") + " | ".join(dict.fromkeys(errors))
    result["finalization"] = {"contract_recognized": recognized, "required_fields_checked": required,
                              "warnings": warnings, "errors": errors, "artifacts": artifact_checks,
                              "figure_measurements": figure_checks, "written_by": "finalize", "reread_verified": False}
    _json_dump(output_path, result)
    reread = _load_json(output_path)
    if reread != result or reread.get("case_id") != case_id:
        raise PipelineError("result write/reread mismatch")
    reread["finalization"]["reread_verified"] = True
    _json_dump(output_path, reread)
    verified = _load_json(output_path)
    if verified != reread or not verified["finalization"]["reread_verified"]:
        raise PipelineError("final reread verification failed")
    return verified


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="multistep-data-analysis orchestration helper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "resume", "execute"):
        help_text = ("run all five stages and finalize result.json in one command" if name == "execute"
                     else f"{name} the five-stage CSV/TSV/JSON/SQLite pipeline; does not write result.json")
        runner = sub.add_parser(name, help=help_text)
        runner.add_argument("--case", required=True); runner.add_argument("--data", required=True)
        runner.add_argument("--work", required=True); runner.add_argument("--output", required=True)
        runner.add_argument("--table", help="SQLite user table; automatic only when exactly one exists")
        runner.add_argument("--query", help="one read-only SELECT/WITH statement")
        runner.add_argument("--outcome", help="numeric outcome; requires --group")
        runner.add_argument("--group", help="independent grouping column; requires --outcome")
        runner.add_argument("--posthoc", choices=["none", "holm", "bonferroni", "tukey"], default="holm")
        runner.add_argument("--design", choices=["independent", "paired", "repeated-measures"], default="independent")
        runner.add_argument("--paired", action="store_true", help="unsupported; retained to reject explicitly")
        runner.add_argument("--pair-id", help="unsupported; retained to reject explicitly")
    read = sub.add_parser("read-data"); read.add_argument("file"); read.add_argument("--table"); read.add_argument("--query"); read.add_argument("-o", "--out", default="-")
    align = sub.add_parser("field-align"); align.add_argument("json"); align.add_argument("-o", "--out", default="-")
    prof = sub.add_parser("profile"); prof.add_argument("json"); prof.add_argument("-o", "--out", default="-")
    checkpoint = sub.add_parser("checkpoint"); checkpoint.add_argument("--stage", required=True); checkpoint.add_argument("--data", required=True); checkpoint.add_argument("--dir", required=True); checkpoint.add_argument("--meta")
    report = sub.add_parser("report"); report.add_argument("--template", required=True); report.add_argument("--data", required=True); report.add_argument("-o", "--out", required=True)
    final = sub.add_parser("finalize", help="validate draft and explicitly write result.json; run last")
    final.add_argument("--case", required=True); final.add_argument("--draft", required=True); final.add_argument("--output", required=True)
    args = ap.parse_args(argv)

    def emit(value, out="-"):
        text = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
        if out == "-":
            print(text)
        else:
            path = Path(out); path.parent.mkdir(parents=True, exist_ok=True); path.write_text(text + "\n", encoding="utf-8")

    try:
        if args.cmd in {"run", "resume", "execute"}:
            draft_path = Path(args.work) / "result_draft.json"
            try:
                pipeline_result = execute_pipeline(args, resume=args.cmd == "resume")
                if args.cmd != "execute":
                    emit(pipeline_result); return 0
                result = finalize(args.case, draft_path, Path(args.output) / "result.json")
                emit(result); return 0 if result["status"] == "success" else 1
            except Exception as exc:
                failure = {"case_id": None, "status": "partial", "status_reason": f"pipeline {args.cmd} failed: {exc}",
                           "pipeline": STAGES, "figures": [], "checkpoints": []}
                try:
                    case = _load_json(args.case); failure["case_id"] = case.get("case_id")
                except Exception:
                    pass
                checkpoint_dir = Path(args.work) / "checkpoints"
                if checkpoint_dir.is_dir():
                    for name in STAGES:
                        path = checkpoint_dir / f"{name}.json"
                        if path.is_file():
                            try:
                                record = _load_json(path)
                                failure["checkpoints"].append({"stage": name, "status": record.get("status"), "checkpoint": str(path.resolve())})
                            except Exception as checkpoint_exc:
                                failure["status_reason"] += f"; unreadable checkpoint {name}: {checkpoint_exc}"
                _json_dump(draft_path, failure)
                if args.cmd == "execute":
                    try:
                        result = finalize(args.case, draft_path, Path(args.output) / "result.json")
                        emit(result)
                    except Exception as finalize_exc:
                        failure["status_reason"] += f"; execute finalization failed: {finalize_exc}"
                        emit(failure)
                else:
                    emit(failure)
                return 1
        if args.cmd == "read-data":
            if args.file.lower().endswith(".json"):
                result = _read_json_data(args.file)
            elif args.file.lower().endswith((".db", ".sqlite", ".sqlite3")):
                result = read_db(args.file, args.table, args.query)
            else:
                result = read_csv(args.file)
            emit(result, args.out); return 0
        if args.cmd == "field-align":
            emit(field_align(_load_json(args.json)), args.out); return 0
        if args.cmd == "profile":
            emit(profile(_load_json(args.json)), args.out); return 0
        if args.cmd == "checkpoint":
            emit(save_checkpoint(args.stage, _load_json(args.data), args.dir, json.loads(args.meta) if args.meta else None)); return 0
        if args.cmd == "report":
            template = Path(args.template).read_text(encoding="utf-8")
            filled, detail = report_backfill_strict(template, _load_json(args.data))
            path = Path(args.out); path.parent.mkdir(parents=True, exist_ok=True); path.write_text(filled, encoding="utf-8")
            result = {"out": str(path.resolve()), **detail}; emit(result)
            return 0 if result["filled"] else 1
        if args.cmd == "finalize":
            result = finalize(args.case, args.draft, args.output); emit(result)
            return 0 if result["status"] == "success" else 1
    except Exception as exc:
        print(f"{args.cmd} failed: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
