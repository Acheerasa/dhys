#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Deterministic scientific plotting, validation, and explicit finalization.

Only ``finalize`` writes result.json.  ``chart --purpose --structure`` remains a
recommendation mode; ``chart --data ...`` executes a real Matplotlib plot and
writes a draft plus reproducibility artifacts.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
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

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    from matplotlib import font_manager
    import numpy as np
    _HAVE_MPL = True
except Exception:
    plt = None
    mcolors = None
    font_manager = None
    np = None
    _HAVE_MPL = False


OKABE_ITO = {
    "blue": "#0072B2", "orange": "#E69F00", "green": "#009E73",
    "red": "#D55E00", "purple": "#CC79A7", "yellow": "#F0E442",
    "gray": "#999999", "black": "#000000",
}
OKABE_ITO_SEQ = list(OKABE_ITO.values())[:7]
MARKERS = ["o", "s", "^", "D", "v", "P", "X"]
LINESTYLES = ["-", "--", "-.", ":", (0, (5, 1)), (0, (3, 1, 1, 1)), (0, (1, 1))]
HATCHES = ["", "//", "\\\\", "..", "xx", "--", "++"]
VALID_STATUSES = {"success", "partial", "unable_to_judge", "refused"}


class ChartError(RuntimeError):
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
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")
    os.replace(str(tmp), str(path))


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def luminance(hex_color):
    c = hex_color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def check_grayscale(palette, threshold=0.05):
    lums = [(c, round(luminance(c), 3)) for c in palette]
    collisions = [
        [a[0], b[0]] for i, a in enumerate(lums) for b in lums[i + 1:]
        if abs(a[1] - b[1]) < threshold
    ]
    return {
        "distinguishable": not collisions,
        "luminance": lums,
        "threshold": threshold,
        "collisions": collisions,
    }


CHART_RULES = {
    ("distribution", "single_continuous"): {"choose": "histogram / density / boxplot",
                                             "reject": ["pie (无连续信息)", "bar (丢分布形状)"]},
    ("compare", "categorical_x_continuous"): {"choose": "boxplot / violin / dot+error bar",
                                               "reject": ["pie (角度比较不可靠)"]},
    ("compare", "few_groups_mean"): {"choose": "bar + optional error bar (baseline from 0)",
                                      "reject": ["truncated-baseline bar (夸大差异)"]},
    ("trend", "time_series"): {"choose": "line plot", "reject": ["grouped bar (时间看序列走向)"]},
    ("correlation", "two_continuous"): {"choose": "scatter (+fit)", "reject": ["line (无序)"]},
    ("correlation", "many_continuous"): {"choose": "scatter matrix / correlation heatmap",
                                          "reject": ["单图硬塞多系列"]},
    ("composition", "part_of_whole"): {"choose": "stacked bar (few classes) / 100% stacked",
                                        "reject": ["pie (多类角度难比较)"]},
    ("multivariate", "continuous_x_continuous_x_cat"): {"choose": "faceted scatter / grouped scatter",
                                                         "reject": ["单图过多系列"]},
}


def recommend_chart(purpose, structure):
    key = (purpose, structure)
    if key in CHART_RULES:
        return {"purpose": purpose, "structure": structure, **CHART_RULES[key]}
    return {"purpose": purpose, "structure": structure, "choose": "按数据类型与目的人工判定", "reject": []}


def publication_setup(width_in=3.5, height_in=2.8, font_size=8, use_scientific_font=True):
    params = {
        "figure.figsize": (width_in, height_in), "figure.dpi": 100,
        "savefig.dpi": 300, "font.size": font_size, "axes.labelsize": font_size,
        "axes.titlesize": font_size, "xtick.labelsize": font_size - 1,
        "ytick.labelsize": font_size - 1, "legend.fontsize": font_size - 1,
        "lines.linewidth": 0.8, "axes.linewidth": 0.6, "axes.grid": False,
        "pdf.fonttype": 42, "ps.fonttype": 42, "svg.fonttype": "none",
    }
    if _HAVE_MPL:
        plt.rcParams.update(params)
    return params


def save_publication(fig, base_path, dpi=300, close=True):
    saved = []
    if fig is None or not _HAVE_MPL:
        return saved
    pdf = str(base_path) + ".pdf"
    png = str(base_path) + ".png"
    fig.savefig(pdf, format="pdf", bbox_inches="tight", dpi=dpi)
    fig.savefig(png, format="png", bbox_inches="tight", dpi=dpi)
    saved = [pdf, png]
    if close:
        plt.close(fig)
    return saved


def set_chinese_font(preferred=("SimHei", "Microsoft YaHei", "Noto Sans CJK SC", "Arial Unicode MS")):
    if not _HAVE_MPL or font_manager is None:
        return None
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in preferred:
        if name in available:
            plt.rcParams["font.sans-serif"] = [name] + list(plt.rcParams.get("font.sans-serif", []))
            plt.rcParams["axes.unicode_minus"] = False
            return name
    return None


def _betacf(a, b, x):
    """Continued fraction for the regularized incomplete beta function."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1.0, a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, 301):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < 3e-14:
            return h
    raise ArithmeticError("incomplete beta continued fraction did not converge")


def _regularized_beta(x, a, b):
    if not 0.0 <= x <= 1.0:
        raise ValueError("beta x outside [0,1]")
    if x in (0.0, 1.0):
        return x
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b)
                     + a * math.log(x) + b * math.log1p(-x))
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - front * _betacf(b, a, 1.0 - x) / b


def _student_t_cdf(t, df):
    x = df / (df + t * t)
    tail = 0.5 * _regularized_beta(x, df / 2.0, 0.5)
    return 1.0 - tail if t >= 0 else tail


def _fallback_t_ppf(probability, df):
    """Inverse Student-t CDF using incomplete beta plus bracketed bisection."""
    if not 0.0 < probability < 1.0 or not math.isfinite(df) or df <= 0:
        raise ValueError("invalid t probability or degrees of freedom")
    if probability < 0.5:
        return -_fallback_t_ppf(1.0 - probability, df)
    lo, hi = 0.0, 1.0
    while _student_t_cdf(hi, df) < probability:
        hi *= 2.0
        if hi > 1e12:
            raise ArithmeticError("could not bracket t quantile")
    for _ in range(120):
        mid = (lo + hi) / 2.0
        if _student_t_cdf(mid, df) < probability:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def student_t_critical(df, confidence=0.95):
    """Return (critical value, method); never substitutes 1.96 for unknown df."""
    if df is None or not isinstance(df, int) or df <= 0:
        return None, "unavailable: positive integer degrees of freedom required"
    probability = 0.5 + confidence / 2.0
    try:
        from scipy.stats import t as student_t
        value = float(student_t.ppf(probability, df))
        if not math.isfinite(value):
            raise ArithmeticError("non-finite scipy t quantile")
        return value, f"scipy.stats.t.ppf({probability:.6g}, df={df})"
    except Exception as scipy_error:
        try:
            value = _fallback_t_ppf(probability, df)
            if not math.isfinite(value):
                raise ArithmeticError("non-finite fallback t quantile")
            return value, f"incomplete-beta inverse CDF (df={df}); SciPy unavailable: {type(scipy_error).__name__}"
        except Exception as fallback_error:
            return None, f"unavailable: SciPy and fallback failed ({type(fallback_error).__name__}: {fallback_error})"


def error_bar_definition(etype, values):
    n = len(values)
    if n < 2:
        return {"type": etype, "n": n, "value": None, "status": "unavailable", "note": "n<2，无法计算误差"}
    mean = sum(values) / n
    sd = statistics.stdev(values)
    if etype == "sd":
        return {"type": "SD", "n": n, "value": round(sd, 6), "status": "ok", "note": "标准差，描述离散程度"}
    if etype == "sem":
        return {"type": "SEM", "n": n, "value": round(sd / math.sqrt(n), 6), "status": "ok", "note": "均值标准误 = SD/√n"}
    if etype == "ci95":
        df = n - 1
        tc, method = student_t_critical(df)
        if tc is None:
            return {"type": "95% CI", "n": n, "df": df, "value": None,
                    "critical_value": None, "critical_method": method,
                    "status": "unavailable", "note": "t 临界值不可用，不能回退为 1.96"}
        return {"type": "95% CI", "n": n, "df": df, "value": round(tc * sd / math.sqrt(n), 6),
                "critical_value": tc, "critical_method": method, "status": "ok",
                "note": "均值 95% 置信区间半宽，双侧 Student t"}
    return {"type": etype, "n": n, "value": None, "status": "unavailable", "note": "未知误差线类型"}


def _read_csv(path):
    with Path(path).open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or any(not h for h in reader.fieldnames):
            raise ChartError("CSV requires a non-empty header row")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ChartError("CSV contains duplicate column names")
        rows = [dict(row) for row in reader]
    return rows, reader.fieldnames


def _read_json(path):
    with Path(path).open("r", encoding="utf-8-sig") as handle:
        value = json.load(handle)
    if isinstance(value, dict) and isinstance(value.get("records"), list):
        value = value["records"]
    elif isinstance(value, dict) and isinstance(value.get("data"), list):
        value = value["data"]
    if isinstance(value, list):
        if not value or not all(isinstance(row, dict) for row in value):
            raise ChartError("JSON list input must contain row objects")
        fields = list(dict.fromkeys(key for row in value for key in row))
        return value, fields
    if isinstance(value, dict) and isinstance(value.get("columns"), dict):
        value = value["columns"]
    if isinstance(value, dict) and value and all(isinstance(v, list) for v in value.values()):
        lengths = {len(v) for v in value.values()}
        if len(lengths) != 1:
            raise ChartError("JSON column arrays must have equal lengths")
        fields = list(value)
        return [dict(zip(fields, vals)) for vals in zip(*(value[k] for k in fields))], fields
    raise ChartError("JSON must be row objects, {records:[...]}, or equal-length column arrays")


def _read_sqlite(path, table=None, query=None):
    uri = "file:" + Path(path).resolve().as_posix() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    try:
        if query:
            if not re.match(r"^\s*(SELECT|WITH)\b", query, re.I):
                raise ChartError("SQLite --query must be a single SELECT/WITH statement")
            cursor = connection.execute(query)
        else:
            tables = [r[0] for r in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            if not table:
                if len(tables) != 1:
                    raise ChartError("SQLite input requires --table unless exactly one user table exists")
                table = tables[0]
            if table not in tables:
                raise ChartError(f"SQLite table not found: {table}")
            cursor = connection.execute('SELECT * FROM "' + table.replace('"', '""') + '"')
        fields = [item[0] for item in cursor.description]
        return [dict(zip(fields, row)) for row in cursor.fetchall()], fields
    finally:
        connection.close()


def _read_data(path, table=None, query=None):
    path = Path(path)
    if not path.is_file():
        raise ChartError(f"data file does not exist: {path}")
    suffix = path.suffix.lower()
    if suffix in {".db", ".sqlite", ".sqlite3"} or table or query:
        rows, fields = _read_sqlite(path, table, query)
        kind = "sqlite"
    elif suffix == ".json":
        rows, fields = _read_json(path)
        kind = "json"
    elif suffix in {".csv", ".tsv", ".txt"}:
        rows, fields = _read_csv(path)
        kind = "csv"
    else:
        raise ChartError("supported data formats: CSV, JSON, SQLite (.db/.sqlite/.sqlite3)")
    if not rows:
        raise ChartError("input contains no data rows")
    return rows, fields, {"kind": kind, "source": str(path.resolve()), "n_rows": len(rows), "n_columns": len(fields)}


def _number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(str(value).strip().replace(",", ""))
        return number if math.isfinite(number) else None
    except (ValueError, TypeError):
        return None


def _ordered(values):
    return list(dict.fromkeys(str(v) for v in values))


def _numeric_rows(rows, fields):
    result = []
    for row in rows:
        converted = {field: _number(row.get(field)) for field in fields}
        if all(converted[field] is not None for field in fields):
            result.append(converted)
    return result


def _require_fields(fields, requested):
    for field in requested:
        if field and field not in fields:
            raise ChartError(f"column not found: {field}; available={fields}")


def _pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    xx = sum((x - mx) ** 2 for x in xs)
    yy = sum((y - my) ** 2 for y in ys)
    if xx <= 0 or yy <= 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / math.sqrt(xx * yy)


def _inspect_png(path):
    path = Path(path)
    raw = path.read_bytes()
    if len(raw) < 33 or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        raise ChartError(f"not a valid PNG: {path}")
    width, height = struct.unpack(">II", raw[16:24])
    dpi = None
    offset = 8
    while offset + 12 <= len(raw):
        length = struct.unpack(">I", raw[offset:offset + 4])[0]
        kind = raw[offset + 4:offset + 8]
        data = raw[offset + 8:offset + 8 + length]
        if kind == b"pHYs" and len(data) == 9 and data[8] == 1:
            xppm, yppm = struct.unpack(">II", data[:8])
            dpi = round((xppm + yppm) / 2.0 * 0.0254, 2)
        offset += length + 12
    try:
        from PIL import Image
        with Image.open(path) as image:
            image.verify()
    except ImportError:
        pass
    return {"width_px": width, "height_px": height, "dims": [width, height],
            "dpi": dpi, "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _inspect_pdf(path):
    raw = Path(path).read_bytes()
    if len(raw) < 100 or not raw.startswith(b"%PDF-") or b"%%EOF" not in raw[-2048:]:
        raise ChartError(f"not a valid non-empty PDF: {path}")
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(), "vector": True}


def _figure_entry(path, fmt, dpi=None):
    path = Path(path)
    if fmt == "PNG":
        measured = _inspect_png(path)
        return {"path": str(path.resolve()), "format": "PNG", **measured,
                "requested_dpi": dpi, "dpi_measured": measured["dpi"]}
    return {"path": str(path.resolve()), "format": "PDF", **_inspect_pdf(path)}


def _style_readability(colors, fallback_kind=None):
    gray = check_grayscale(colors)
    fallback = not gray["distinguishable"] and len(colors) > 1
    return {
        "palette": "Okabe-Ito",
        "grayscale": gray,
        "grayscale_check": "passed" if gray["distinguishable"] else "failed_color_only",
        "overall": "pass" if gray["distinguishable"] else "redundant_encoding_applied",
        "redundant_encoding": {
            "required": fallback,
            "rule": "亮度差 < 0.05 时必须用每组唯一的 " + (fallback_kind or "shape/linestyle") + " 补充，不能仅依赖颜色",
            "applied": fallback,
            "kind": fallback_kind if fallback else None,
        },
        "min_font_pt": 8,
    }


def _case_id_from(path):
    if not path:
        return None
    with Path(path).open("r", encoding="utf-8") as handle:
        case = json.load(handle)
    return case.get("case_id") if isinstance(case, dict) else None


def _path_identity(path):
    return os.path.normcase(str(Path(path).resolve()))


def _draft_path_identities(draft, draft_path):
    """Resolve declared draft artifacts without discarding repeated references."""
    identities = set()
    for _, reference in _artifact_references(draft):
        candidate = Path(reference)
        if not candidate.is_absolute():
            candidate = Path(draft_path).parent / candidate
        identities.add(_path_identity(candidate))
    return identities


def _planned_artifact_paths(args, out, pdf):
    stem = out.stem
    return [
        out, pdf,
        out.parent / f"{stem}_plot.py",
        out.parent / f"{stem}_data{Path(args.data).suffix.lower()}",
        out.parent / f"{stem}_plot_data.json",
        out.parent / f"{stem}_caption.md",
        out.parent / f"{stem}_invocation.json",
    ]


def _load_append_draft(args, draft, out, pdf, current_case_id):
    """Fail before drawing if append would mix cases or overwrite an artifact."""
    if not args.append or not draft.exists():
        return None
    try:
        with draft.open("r", encoding="utf-8") as handle:
            existing = json.load(handle)
    except Exception as exc:
        raise ChartError(f"--append could not read existing draft: {exc}")
    if not isinstance(existing, dict):
        raise ChartError("--append existing draft must be a JSON object")
    if ("case_id" not in existing or type(existing.get("case_id")) is not type(current_case_id)
            or existing.get("case_id") != current_case_id):
        raise ChartError("--append draft.case_id must exactly match this chart case_id (including JSON type)")
    if existing.get("status") != "success":
        raise ChartError("--append requires an existing successful draft; resolve its partial/failure status first")
    existing_paths = _draft_path_identities(existing, draft)
    for planned in _planned_artifact_paths(args, out, pdf):
        if _path_identity(planned) in existing_paths:
            raise ChartError(f"--append duplicate artifact path would overwrite an existing declaration: {planned.resolve()}")
    return existing


def _chart_run(result, index):
    figures = result.get("figures", [])
    figure_name = Path(figures[0]["path"]).name if figures and isinstance(figures[0], dict) else f"chart_{index}"
    run = {"chart_index": index, "figure_name": figure_name}
    for key in ("data_summary", "data_preparation", "chart_selection", "encoding", "annotation",
                "caption", "readability", "figures", "evidence"):
        if key in result:
            run[key] = result[key]
    return run


def _merge_artifact_lists(previous, current, label):
    merged = list(previous) + list(current)
    seen = {}
    for entry in merged:
        reference = entry.get("path") if isinstance(entry, dict) else entry if isinstance(entry, str) else None
        if not reference:
            continue
        identity = _path_identity(reference)
        if identity in seen:
            raise ChartError(f"--append duplicate {label} path is not allowed: {reference}")
        seen[identity] = reference
    return merged


def _aggregate_readability(runs):
    records = [run.get("readability", {}) for run in runs]
    failed = []
    for run, readability in zip(runs, records):
        gray = readability.get("grayscale") if isinstance(readability, dict) else None
        check = str(readability.get("grayscale_check", "")).lower() if isinstance(readability, dict) else ""
        if ((isinstance(gray, dict) and gray.get("distinguishable") is False)
                or check in {"failed", "fail", "failed_color_only"}):
            failed.append((run, readability))
    collisions = []
    for run, readability in failed:
        gray = readability.get("grayscale", {})
        collisions.append({"chart_index": run["chart_index"], "figure_name": run["figure_name"],
                           "collisions": gray.get("collisions", []) if isinstance(gray, dict) else []})
    if failed:
        fallbacks = [r.get("redundant_encoding", {}) for _, r in failed]
        applied = all(isinstance(f, dict) and f.get("required") and f.get("applied") for f in fallbacks)
        kinds = sorted({str(f.get("kind")) for f in fallbacks if isinstance(f, dict) and f.get("kind")})
        overall = "redundant_encoding_applied" if applied else "failed_color_only"
        grayscale_check = "failed_color_only"
    else:
        overall_values = [str(r.get("overall", "")).lower() for r in records]
        overall = "pass" if all(v in {"pass", "passed", "ok", "success"} for v in overall_values) else "review_required"
        grayscale_check = "passed" if overall == "pass" else "mixed"
        applied = False
        kinds = []
    font_sizes = [r.get("min_font_pt") for r in records
                  if isinstance(r, dict) and isinstance(r.get("min_font_pt"), (int, float))]
    return {
        "palette": "per-chart; see chart_runs",
        "grayscale": {"distinguishable": not failed, "collisions": collisions,
                      "aggregation": "any_chart_failure_controls"},
        "grayscale_check": grayscale_check,
        "overall": overall,
        "redundant_encoding": {
            "required": bool(failed),
            "applied": bool(failed) and applied,
            "kind": ", ".join(kinds) if kinds else None,
            "rule": "每个灰度碰撞图都必须实际应用冗余编码；任一失败不得聚合为 pass",
        },
        "min_font_pt": min(font_sizes) if font_sizes else None,
    }


def _combined_caption(runs):
    return "\n\n".join(f"Figure file: {run['figure_name']}\n\n{run.get('caption', '')}" for run in runs)


def _merge_append_result(existing, new):
    if "chart_runs" in existing:
        previous_runs = existing["chart_runs"]
        if (not isinstance(previous_runs, list) or not previous_runs
                or not all(isinstance(run, dict) for run in previous_runs)):
            raise ChartError("--append existing chart_runs must be a non-empty list of objects")
        runs = [dict(run) for run in previous_runs]
    else:
        runs = [_chart_run(existing, 1)]
    runs.append(_chart_run(new, len(runs) + 1))

    merged = dict(existing)
    merged["case_id"] = new["case_id"]
    merged["status"] = "success"
    merged.pop("status_reason", None)
    merged["figures"] = _merge_artifact_lists(existing.get("figures", []), new["figures"], "figure")
    merged["evidence"] = _merge_artifact_lists(existing.get("evidence", []), new["evidence"], "evidence")
    for key in ("uncertainty", "unreported", "conflicts", "change_log"):
        previous = existing.get(key, [])
        current = new.get(key, [])
        if isinstance(previous, list) and isinstance(current, list):
            merged[key] = previous + current
    merged["chart_runs"] = runs
    # Keep familiar top-level contract fields and their original types.  The
    # first chart remains the compatibility view; every per-chart value is explicit.
    for key in ("data_summary", "data_preparation", "chart_selection", "encoding", "annotation"):
        first = runs[0].get(key)
        aggregate = dict(first) if isinstance(first, dict) else {"value": first}
        aggregate["aggregate_scope"] = "first-chart compatibility fields; see per_chart and chart_runs"
        aggregate["per_chart"] = [
            {"chart_index": run["chart_index"], "figure_name": run["figure_name"], "value": run.get(key)}
            for run in runs
        ]
        merged[key] = aggregate
    merged["caption"] = _combined_caption(runs)
    merged["readability"] = _aggregate_readability(runs)
    merged.setdefault("change_log", []).append(
        f"Appended chart {len(runs)} ({runs[-1]['figure_name']}); all chart_runs and artifact paths retained."
    )
    return merged


def execute_chart(args):
    if not _HAVE_MPL:
        raise ChartError("Matplotlib/NumPy are required for actual chart mode")
    current_case_id = _case_id_from(args.case)
    out = Path(args.out)
    if out.suffix.lower() != ".png":
        raise ChartError("--out must name a .png file")
    pdf = Path(args.pdf) if args.pdf else out.with_suffix(".pdf")
    if pdf.suffix.lower() != ".pdf":
        raise ChartError("--pdf must name a .pdf file")
    draft = Path(args.draft) if args.draft else out.with_suffix(".draft.json")
    existing = _load_append_draft(args, draft, out, pdf, current_case_id)
    rows, fields, source = _read_data(args.data, args.table, args.query)
    chart_type = args.type
    _require_fields(fields, [args.group] if chart_type == "heatmap" else [args.x, args.y, args.group])
    out.parent.mkdir(parents=True, exist_ok=True)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    publication_setup(args.width, args.height, 8)
    fig, ax = plt.subplots(figsize=(args.width, args.height))
    colors = OKABE_ITO_SEQ
    caption_extra = ""
    plot_records = []
    error_definition = None
    n_plotted = 0
    fallback_kind = None

    if chart_type == "heatmap":
        if args.group:
            raise ChartError("heatmap correlation mode does not accept --group")
        variables = [v.strip() for v in (args.x or "").split(",") if v.strip()]
        if args.y:
            variables.extend(v.strip() for v in args.y.split(",") if v.strip())
        variables = list(dict.fromkeys(variables))
        if len(variables) < 2:
            raise ChartError("heatmap requires --x col1,col2[,col3...] (optionally additional --y columns)")
        _require_fields(fields, variables)
        complete = _numeric_rows(rows, variables)
        if len(complete) < 2:
            raise ChartError("heatmap requires at least two complete-case numeric rows")
        matrix = []
        for a in variables:
            matrix.append([_pearson([r[a] for r in complete], [r[b] for r in complete]) for b in variables])
        shown = np.array([[np.nan if value is None else value for value in row] for row in matrix], dtype=float)
        image = ax.imshow(shown, cmap="viridis", vmin=-1, vmax=1)
        ax.set_xticks(range(len(variables)), variables, rotation=45, ha="right")
        ax.set_yticks(range(len(variables)), variables)
        for i in range(len(variables)):
            for j in range(len(variables)):
                ax.text(j, i, "n/a" if matrix[i][j] is None else f"{matrix[i][j]:.2f}",
                        ha="center", va="center", fontsize=7)
        fig.colorbar(image, ax=ax, label="Pearson r (complete cases)")
        n_plotted = len(complete)
        plot_records = complete
        caption_extra = f" Complete-case n={n_plotted} across all {len(variables)} variables; constant or undefined correlations are shown as n/a."
        readability = {"palette": "viridis", "grayscale_check": "not_applicable_continuous_correlation_with_numeric_annotations",
                       "overall": "pass", "min_font_pt": 8, "colorbar_range": [-1, 1]}
        ax.set_title("Complete-case Pearson correlation")
    else:
        if not args.x:
            raise ChartError(f"{chart_type} requires --x")
        if chart_type in {"boxplot", "bar", "line", "scatter"} and not args.y:
            raise ChartError(f"{chart_type} requires --y")
        variables = [args.x] + ([args.y] if args.y else []) + ([args.group] if args.group else [])
        for row in rows:
            if all(row.get(v) is not None and str(row.get(v)).strip() != "" for v in variables):
                plot_records.append(dict(row))
        groups = _ordered(row[args.group] for row in plot_records) if args.group else ["all"]
        if len(groups) > 7:
            raise ChartError("more than 7 groups: facet or aggregate before plotting")
        used_colors = colors[:len(groups)]
        fallback_kind = "linestyle" if chart_type == "line" else "marker" if chart_type == "scatter" else "hatch"

        if chart_type == "histogram":
            converted = []
            for row in plot_records:
                value = _number(row.get(args.x))
                if value is not None:
                    item = {args.x: value}
                    if args.group:
                        item[args.group] = str(row[args.group])
                    converted.append(item)
            plot_records = converted
            values = [r[args.x] for r in converted]
            if not values:
                raise ChartError("histogram has no numeric x values")
            bins = np.linspace(min(values), max(values), 11) if min(values) != max(values) else 10
            for index, group in enumerate(groups):
                vals = [r[args.x] for r in converted if not args.group or r[args.group] == group]
                if vals:
                    ax.hist(vals, bins=bins, alpha=0.55, color=used_colors[index],
                            edgecolor="black", linewidth=0.5, label=group,
                            hatch=HATCHES[index % len(HATCHES)])
            ax.set_xlabel(args.x); ax.set_ylabel("Count")
            n_plotted = len(converted)
        elif chart_type in {"boxplot", "bar"}:
            numeric = []
            for row in plot_records:
                value = _number(row.get(args.y))
                if value is not None:
                    item = {args.x: str(row[args.x]), args.y: value}
                    if args.group:
                        item[args.group] = str(row[args.group])
                    numeric.append(item)
            plot_records = numeric
            if not numeric:
                raise ChartError(f"{chart_type} has no numeric y values")
            categories = _ordered(row[args.x] for row in numeric)
            width = 0.8 / len(groups)
            for gi, group in enumerate(groups):
                series = [[r[args.y] for r in numeric if r[args.x] == category
                           and (not args.group or r[args.group] == group)] for category in categories]
                positions = [i + (gi - (len(groups) - 1) / 2) * width for i in range(len(categories))]
                if chart_type == "boxplot":
                    nonempty = [(pos, vals) for pos, vals in zip(positions, series) if vals]
                    if nonempty:
                        box = ax.boxplot([vals for _, vals in nonempty], positions=[pos for pos, _ in nonempty],
                                         widths=width * 0.9, patch_artist=True, showfliers=True)
                        for patch in box["boxes"]:
                            patch.set_facecolor(used_colors[gi]); patch.set_alpha(0.65)
                            patch.set_hatch(HATCHES[gi % len(HATCHES)])
                        for median in box["medians"]:
                            median.set_color("black")
                        ax.plot([], [], color=used_colors[gi], label=group)
                else:
                    means = [sum(vals) / len(vals) if vals else np.nan for vals in series]
                    errors = None
                    if args.errorbar:
                        definitions = [error_bar_definition(args.errorbar, vals) if len(vals) >= 2 else
                                       error_bar_definition(args.errorbar, vals) for vals in series]
                        unavailable = [d for d in definitions if d["status"] != "ok" and d["n"] > 0]
                        if unavailable:
                            raise ChartError("requested error bars unavailable: " + unavailable[0]["note"])
                        errors = [d["value"] if d["status"] == "ok" else 0.0 for d in definitions]
                        error_definition = {"type": args.errorbar, "per_category": definitions,
                                            "critical_values": sorted({d.get("critical_method") for d in definitions if d.get("critical_method")})}
                    ax.bar(positions, means, width=width * 0.9, yerr=errors, capsize=3 if errors else 0,
                           color=used_colors[gi], edgecolor="black", linewidth=0.5,
                           hatch=HATCHES[gi % len(HATCHES)], label=group)
            ax.set_xticks(range(len(categories)), categories)
            ax.set_xlabel(args.x); ax.set_ylabel(args.y if chart_type == "boxplot" else f"Mean {args.y}")
            if chart_type == "bar":
                ax.axhline(0, color="black", linewidth=0.6)
                bottom = min(0.0, min(r[args.y] for r in numeric))
                ax.set_ylim(bottom=bottom)
                caption_extra = " Bar length uses a zero baseline."
            n_plotted = len(numeric)
        elif chart_type in {"line", "scatter"}:
            converted = []
            for row in plot_records:
                xval, yval = _number(row.get(args.x)), _number(row.get(args.y))
                if xval is None or yval is None:
                    continue
                item = {args.x: xval, args.y: yval}
                if args.group:
                    item[args.group] = str(row[args.group])
                converted.append(item)
            plot_records = converted
            if not converted:
                raise ChartError(f"{chart_type} requires numeric x and y values")
            for gi, group in enumerate(groups):
                points = [r for r in converted if not args.group or r[args.group] == group]
                points.sort(key=lambda r: r[args.x])
                xs, ys = [r[args.x] for r in points], [r[args.y] for r in points]
                if chart_type == "line":
                    ax.plot(xs, ys, color=used_colors[gi], marker=MARKERS[gi], markersize=3,
                            linestyle=LINESTYLES[gi], label=group)
                else:
                    ax.scatter(xs, ys, color=used_colors[gi], marker=MARKERS[gi], s=24,
                               alpha=0.8, edgecolor="black", linewidth=0.3, label=group)
            ax.set_xlabel(args.x); ax.set_ylabel(args.y)
            n_plotted = len(converted)
        else:
            raise ChartError(f"unsupported chart type: {chart_type}")
        readability = _style_readability(used_colors, fallback_kind)

    if args.group and chart_type != "heatmap":
        ax.legend(title=args.group, frameon=False)
    if chart_type != "heatmap":
        ax.set_title(f"{chart_type}: " + ", ".join(v for v in [args.x, args.y] if v))
    fig.tight_layout()
    fig.savefig(out, format="png", dpi=args.dpi, bbox_inches="tight")
    fig.savefig(pdf, format="pdf", dpi=args.dpi, bbox_inches="tight")
    plt.close(fig)
    figures = [_figure_entry(out, "PNG", args.dpi), _figure_entry(pdf, "PDF")]
    if figures[0]["dpi"] is None or abs(figures[0]["dpi"] - args.dpi) > 0.1:
        raise ChartError(f"PNG measured DPI {figures[0]['dpi']} does not match requested {args.dpi}")

    stem = out.stem
    script_path = out.parent / f"{stem}_plot.py"
    shutil.copyfile(Path(__file__).resolve(), script_path)
    snapshot_path = out.parent / f"{stem}_data{Path(args.data).suffix.lower()}"
    shutil.copyfile(args.data, snapshot_path)
    plot_data_path = out.parent / f"{stem}_plot_data.json"
    _json_dump(plot_data_path, {"columns": list(plot_records[0]) if plot_records else [],
                                "rows": plot_records, "n_rows": len(plot_records),
                                "complete_case_variables": variables})
    caption = (f"Figure 1. {chart_type} of " + ", ".join(v for v in [args.x, args.y] if v) +
               f"; source rows={source['n_rows']}, plotted rows={n_plotted}.")
    if args.group:
        caption += f" Groups are defined by {args.group}."
    if error_definition:
        caption += f" Error bars show {args.errorbar.upper()} with group-specific n; no significance test was performed."
    else:
        caption += " No error bars or significance annotations are drawn."
    caption += caption_extra
    caption_path = out.parent / f"{stem}_caption.md"
    caption_path.write_text(caption + "\n", encoding="utf-8")
    invocation_path = out.parent / f"{stem}_invocation.json"
    _json_dump(invocation_path, {"python": sys.executable, "script": str(script_path.resolve()),
                                 "arguments": vars(args), "matplotlib": matplotlib.__version__})
    result = {
        "case_id": current_case_id,
        "status": "success",
        "data_summary": {**source, "n_plotted": n_plotted,
                         "fields": [{"name": f, "role": "x" if f == args.x else "y" if f == args.y else "group" if f == args.group else "unused"} for f in fields]},
        "data_preparation": {"missing": [{"rule": "complete cases for plotted variables only",
                                           "rows_excluded": source["n_rows"] - n_plotted}],
                             "outliers": [], "duplicates_removed": 0,
                             "change_log": ["No imputation or outlier removal"]},
        "chart_selection": {"chosen": chart_type, "reason": "explicit user selection validated against required fields",
                            "rejected": []},
        "encoding": {"x": args.x, "y": args.y, "color": args.group, "facet": None},
        "annotation": {"error_bar": error_definition, "significance": None,
                       "caption_path": str(caption_path.resolve())},
        "figures": figures, "caption": caption,
        "readability": readability,
        "evidence": [
            {"item": "executed plotting source", "path": str(script_path.resolve()), "sha256": _sha256(script_path)},
            {"item": "raw input snapshot", "path": str(snapshot_path.resolve()), "sha256": _sha256(snapshot_path)},
            {"item": "actual plotted complete-case data", "path": str(plot_data_path.resolve()), "sha256": _sha256(plot_data_path)},
            {"item": "actual invocation", "path": str(invocation_path.resolve()), "sha256": _sha256(invocation_path)},
        ],
        "uncertainty": ["Units and variable semantics require the input data dictionary; none were inferred."],
        "unreported": [], "conflicts": [], "change_log": [],
    }
    if existing is not None:
        result = _merge_append_result(existing, result)
    _json_dump(draft, result)
    return {"status": "success", "draft": str(draft.resolve()), "figures": figures,
            "script": str(script_path.resolve()), "caption": str(caption_path.resolve())}


def _get_path(value, dotted):
    current = value
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _contract_requirements(contract):
    """Recognize JSON-schema-like and simple field-map contracts."""
    required, properties, recognized = [], {}, False
    if isinstance(contract, list):
        recognized = True
        for item in contract:
            if isinstance(item, str):
                required.append(item)
            elif isinstance(item, dict) and isinstance(item.get("name"), str) and item.get("required", True):
                required.append(item["name"])
                properties[item["name"]] = item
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
            properties.update(fields); recognized = True
            for name, spec in fields.items():
                if spec is True or (isinstance(spec, dict) and spec.get("required", False)):
                    required.append(name)
                elif isinstance(spec, str):
                    required.append(name); properties[name] = {"type": spec}
        if not recognized and contract and all(isinstance(v, (dict, bool, str)) for v in contract.values()):
            recognized = True
            properties.update(contract)
            for name, spec in contract.items():
                if spec is True or (isinstance(spec, dict) and spec.get("required", False)):
                    required.append(name)
                elif isinstance(spec, str):
                    required.append(name); properties[name] = {"type": spec}
    return list(dict.fromkeys(required)), properties, recognized


def _looks_like_path(value):
    if not isinstance(value, str) or not value.strip() or "\n" in value or "{{" in value:
        return False
    return bool(re.search(r"\.(png|pdf|json|csv|md|py|txt|tsv|sqlite3?|db)$", value, re.I)
                or "/" in value or "\\" in value)


def _artifact_references(value, parent_key=""):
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
                        refs.extend(_artifact_references(child, key))
            elif isinstance(item, (dict, list)):
                refs.extend(_artifact_references(item, key))
    elif isinstance(value, list):
        for item in value:
            refs.extend(_artifact_references(item, parent_key))
    return refs


def _declared_dims(entry):
    dims = entry.get("dims")
    if isinstance(dims, (list, tuple)) and len(dims) == 2:
        return list(dims)
    if isinstance(dims, dict) and "width_px" in dims and "height_px" in dims:
        return [dims["width_px"], dims["height_px"]]
    if "width_px" in entry and "height_px" in entry:
        return [entry["width_px"], entry["height_px"]]
    return None


def _resolve_artifact(reference, output_path, draft_path):
    candidate = Path(reference)
    if candidate.is_absolute():
        return candidate
    output_relative = Path(output_path).parent / candidate
    draft_relative = Path(draft_path).parent / candidate
    if output_relative.is_file():
        return output_relative
    if draft_relative.is_file():
        return draft_relative
    return output_relative


def _validate_figures(draft, output_path, draft_path):
    errors, checks = [], []
    figures = draft.get("figures", [])
    if not isinstance(figures, list):
        return ["figures must be a list"], checks
    for index, entry in enumerate(figures):
        if not isinstance(entry, dict):
            errors.append(f"figures[{index}] must be an object"); continue
        path = _resolve_artifact(entry.get("path", ""), output_path, draft_path)
        fmt = str(entry.get("format", "")).upper()
        try:
            if fmt in {"PNG", "PDF"} and path.suffix.lower() != "." + fmt.lower():
                errors.append(f"figures[{index}] declared format {fmt} conflicts with extension {path.suffix}")
                continue
            if fmt == "PNG" or path.suffix.lower() == ".png":
                actual = _inspect_png(path)
                declared_dims = _declared_dims(entry)
                if declared_dims is not None and declared_dims != actual["dims"]:
                    errors.append(f"figures[{index}] declared dims {declared_dims} != measured {actual['dims']}")
                if "width_px" in entry and "height_px" in entry and [entry["width_px"], entry["height_px"]] != actual["dims"]:
                    errors.append(f"figures[{index}] declared width/height differ from measured {actual['dims']}")
                for dpi_key in ("dpi", "dpi_measured"):
                    declared_dpi = entry.get(dpi_key)
                    if declared_dpi is not None and actual["dpi"] is not None and abs(float(declared_dpi) - actual["dpi"]) > 0.1:
                        errors.append(f"figures[{index}] declared {dpi_key} {declared_dpi} != measured {actual['dpi']}")
                    if declared_dpi is not None and actual["dpi"] is None:
                        errors.append(f"figures[{index}] declares {dpi_key} but PNG has no measurable pHYs DPI")
                if entry.get("sha256") and entry["sha256"] != actual["sha256"]:
                    errors.append(f"figures[{index}] declared sha256 differs from file")
                if entry.get("bytes") is not None and entry["bytes"] != actual["bytes"]:
                    errors.append(f"figures[{index}] declared bytes differ from file")
                checks.append({"path": str(path), "format": "PNG", "measured": actual})
            elif fmt == "PDF" or path.suffix.lower() == ".pdf":
                actual = _inspect_pdf(path)
                if entry.get("sha256") and entry["sha256"] != actual["sha256"]:
                    errors.append(f"figures[{index}] declared sha256 differs from file")
                if entry.get("bytes") is not None and entry["bytes"] != actual["bytes"]:
                    errors.append(f"figures[{index}] declared bytes differ from file")
                checks.append({"path": str(path), "format": "PDF", "measured": actual})
            else:
                errors.append(f"figures[{index}] unrecognized figure format: {fmt or path.suffix}")
        except Exception as exc:
            errors.append(f"figures[{index}] validation failed: {exc}")
    return errors, checks


def _grayscale_errors(value, path="result"):
    errors = []
    if isinstance(value, dict):
        gray_failed = False
        gray = value.get("grayscale")
        if isinstance(gray, dict) and gray.get("distinguishable") is False:
            gray_failed = True
        check = str(value.get("grayscale_check", "")).lower()
        if check in {"failed", "fail", "failed_color_only"}:
            gray_failed = True
        if gray_failed:
            overall = str(value.get("overall", "")).lower()
            if overall in {"pass", "passed", "ok", "success"}:
                errors.append(f"{path}: grayscale failure cannot coexist with overall={overall}")
            redundant = value.get("redundant_encoding")
            if not (isinstance(redundant, dict) and redundant.get("required") and redundant.get("applied")):
                errors.append(f"{path}: grayscale collision lacks an applied shape/linestyle/hatch fallback")
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                errors.extend(_grayscale_errors(item, f"{path}.{key}"))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            errors.extend(_grayscale_errors(item, f"{path}[{index}]"))
    return errors


def finalize(case_path, draft_path, output_path):
    errors, warnings = [], []
    case, draft = None, None
    try:
        with Path(case_path).open("r", encoding="utf-8") as handle:
            case = json.load(handle)
        if not isinstance(case, dict):
            raise ValueError("case must be a JSON object")
    except Exception as exc:
        errors.append(f"case read failed: {exc}")
    try:
        with Path(draft_path).open("r", encoding="utf-8") as handle:
            draft = json.load(handle)
        if not isinstance(draft, dict):
            raise ValueError("draft must be a JSON object")
    except Exception as exc:
        errors.append(f"draft read failed: {exc}")
        draft = {}
    case_id = case.get("case_id") if isinstance(case, dict) else None
    if not isinstance(case_id, (str, int)) or isinstance(case_id, bool) or (isinstance(case_id, str) and not case_id.strip()):
        errors.append("case.case_id must be a non-empty string or integer")
    if "case_id" not in draft or type(draft.get("case_id")) is not type(case_id) or draft.get("case_id") != case_id:
        errors.append("draft.case_id must exactly match case.case_id (including JSON type)")
    result = dict(draft)
    result["case_id"] = case_id
    status = result.get("status")
    if status not in VALID_STATUSES:
        errors.append("draft.status must be explicitly set to success, partial, unable_to_judge, or refused")
    if status != "success" and not str(result.get("status_reason", "")).strip():
        errors.append("non-success draft requires a non-empty status_reason")

    contract = case.get("output_contract") if isinstance(case, dict) else None
    required, properties, recognized = _contract_requirements(contract)
    if contract is not None and not recognized:
        warnings.append("output_contract shape was not recognized; no required-field checks inferred")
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
        if expected in types and not isinstance(value, types[expected]):
            errors.append(f"output_contract field {name} expected {expected}, got {type(value).__name__}")
        if expected == "number" and isinstance(value, bool):
            errors.append(f"output_contract field {name} expected number, got boolean")
        if expected == "integer" and isinstance(value, bool):
            errors.append(f"output_contract field {name} expected integer, got boolean")

    artifact_checks = []
    seen = set()
    for key, reference in _artifact_references(result):
        candidate = _resolve_artifact(reference, output_path, draft_path)
        normalized = str(candidate.resolve())
        if (key, normalized) in seen:
            continue
        seen.add((key, normalized))
        exists = candidate.is_file() and candidate.stat().st_size > 0
        artifact_checks.append({"key": key, "declared": reference, "resolved": normalized, "exists_nonempty": exists})
        if not exists:
            errors.append(f"referenced artifact missing or empty ({key}): {reference}")
    figure_errors, figure_checks = _validate_figures(result, output_path, draft_path)
    errors.extend(figure_errors)
    if result.get("status") == "success" and not result.get("figures"):
        errors.append("successful visualization finalization requires at least one real figure")
    errors.extend(_grayscale_errors(result))

    if errors:
        result["status"] = "partial"
        previous = str(result.get("status_reason", "")).strip()
        result["status_reason"] = (previous + "; " if previous else "") + " | ".join(dict.fromkeys(errors))
    elif result.get("status") != "success":
        result.setdefault("status_reason", "draft did not claim success")
    result["finalization"] = {
        "contract_recognized": recognized, "required_fields_checked": required,
        "warnings": warnings, "errors": errors, "artifacts": artifact_checks,
        "figure_measurements": figure_checks, "written_by": "finalize", "reread_verified": False,
    }
    output = Path(output_path)
    _json_dump(output, result)
    with output.open("r", encoding="utf-8") as handle:
        reread = json.load(handle)
    if reread != result or reread.get("case_id") != case_id:
        raise ChartError("result write/reread verification failed")
    reread["finalization"]["reread_verified"] = True
    _json_dump(output, reread)
    with output.open("r", encoding="utf-8") as handle:
        verified = json.load(handle)
    if verified != reread or not verified["finalization"]["reread_verified"]:
        raise ChartError("final result reread verification failed")
    return verified


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="scientific-data-visualization helper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    chart = sub.add_parser("chart", help="recommend a chart or execute a real plot")
    chart.add_argument("--purpose"); chart.add_argument("--structure")
    chart.add_argument("--data"); chart.add_argument("--type", choices=["histogram", "boxplot", "bar", "line", "scatter", "heatmap"])
    chart.add_argument("--out"); chart.add_argument("--x"); chart.add_argument("--y"); chart.add_argument("--group")
    chart.add_argument("--pdf"); chart.add_argument("--draft"); chart.add_argument("--case")
    chart.add_argument("--append", action="store_true",
                       help="append a distinct same-case chart to an existing successful draft; default is overwrite")
    chart.add_argument("--table"); chart.add_argument("--query")
    chart.add_argument("--errorbar", choices=["sd", "sem", "ci95"])
    chart.add_argument("--dpi", type=int, default=300); chart.add_argument("--width", type=float, default=3.5); chart.add_argument("--height", type=float, default=2.8)
    gray = sub.add_parser("grayscale"); gray.add_argument("--colors", nargs="+", default=OKABE_ITO_SEQ)
    palette = sub.add_parser("palette"); palette.add_argument("--n", type=int, default=7)
    errorbar = sub.add_parser("errorbar"); errorbar.add_argument("--type", required=True, choices=["sd", "sem", "ci95"]); errorbar.add_argument("--values", nargs="+", type=float, required=True)
    setup = sub.add_parser("setup"); setup.add_argument("--width", type=float, default=3.5); setup.add_argument("--height", type=float, default=2.8)
    final = sub.add_parser("finalize", help="validate a draft and explicitly write final result.json; run last")
    final.add_argument("--case", required=True); final.add_argument("--draft", required=True); final.add_argument("--output", required=True)
    args = ap.parse_args(argv)

    def emit(value):
        print(json.dumps(value, ensure_ascii=False, indent=2, default=str))

    if args.cmd == "chart":
        try:
            if args.data:
                if not args.type or not args.out:
                    raise ChartError("actual chart mode requires --data, --type, and --out")
                if args.errorbar and args.type != "bar":
                    raise ChartError("--errorbar is implemented only for aggregated bar charts; other charts do not invent errors")
                result = execute_chart(args)
            elif args.purpose and args.structure:
                if any([args.type, args.out, args.x, args.y, args.group, args.append]):
                    raise ChartError("recommendation mode accepts only --purpose and --structure")
                result = recommend_chart(args.purpose, args.structure)
            else:
                raise ChartError("use chart --purpose P --structure S OR chart --data D --type T --out FIG.png ...")
            emit(result)
            return 0
        except Exception as exc:
            # A failed append must never replace the last valid accumulated draft.
            if args.data and args.draft and not (args.append and Path(args.draft).is_file()):
                failure = {"case_id": _case_id_from(args.case) if args.case and Path(args.case).is_file() else None,
                           "status": "partial", "status_reason": f"chart execution failed: {exc}", "figures": []}
                try:
                    _json_dump(args.draft, failure)
                except Exception:
                    pass
            print(f"chart failed: {exc}", file=sys.stderr)
            return 2
    if args.cmd == "grayscale":
        emit(check_grayscale(args.colors)); return 0
    if args.cmd == "palette":
        n = max(0, min(args.n, len(OKABE_ITO_SEQ)))
        emit({"palette": OKABE_ITO_SEQ[:n], "names": list(OKABE_ITO)[:n], "grayscale": check_grayscale(OKABE_ITO_SEQ[:n])}); return 0
    if args.cmd == "errorbar":
        emit(error_bar_definition(args.type, args.values)); return 0 if args.type != "ci95" else (0 if error_bar_definition(args.type, args.values)["status"] == "ok" else 2)
    if args.cmd == "setup":
        emit({"matplotlib_available": _HAVE_MPL, "params": publication_setup(args.width, args.height)}); return 0
    if args.cmd == "finalize":
        try:
            result = finalize(args.case, args.draft, args.output)
            emit(result)
            return 0 if result["status"] == "success" else 1
        except Exception as exc:
            print(f"finalize failed before verified output: {exc}", file=sys.stderr)
            return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
