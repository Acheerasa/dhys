#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scientific-data-visualization 的确定性绘图助手。

提供可复用的发表级配置、色盲安全配色、灰度可辨检查、图表选择建议与导出函数。
主绘图仍由 Agent 用 Matplotlib 完成；本脚本把「规范」固化成可直接调用的函数，
保证配色、字号、dpi、矢量导出、灰度检查的一致性。

依赖：matplotlib（运行时 scientific-python 内置）。matplotlib 不可用时降级：
只输出纯文本的图表选择建议与配色/导出规范，不生成图，由 Agent 按规范自行绘图。
"""

from __future__ import annotations

import argparse
import json
import sys

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.colors as mcolors
    from matplotlib import font_manager
    _HAVE_MPL = True
except Exception:
    plt = None
    mcolors = None
    font_manager = None
    _HAVE_MPL = False


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


# 色盲安全配色（Okabe-Ito），按使用顺序排列
OKABE_ITO = {
    "blue": "#0072B2", "orange": "#E69F00", "green": "#009E73",
    "red": "#D55E00", "purple": "#CC79A7", "yellow": "#F0E442",
    "gray": "#999999", "black": "#000000",
}
OKABE_ITO_SEQ = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#F0E442", "#999999"]


def luminance(hex_color):
    """ITU-R BT.709 感知亮度，用于灰度可辨检查。"""
    c = hex_color.lstrip("#")
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def check_grayscale(palette, threshold=0.05):
    """检查调色板在灰度下是否可区分。返回 (可辨, 各色亮度)。"""
    lums = [(c, round(luminance(c), 3)) for c in palette]
    ok = all(abs(a[1] - b[1]) >= threshold for i, a in enumerate(lums) for b in lums[i + 1:])
    return {"distinguishable": ok, "luminance": lums, "threshold": threshold}


# 图表选择建议：目的 × 结构 -> 推荐 + 不推荐
CHART_RULES = {
    ("distribution", "single_continuous"): {"choose": "histogram / density / boxplot",
                                            "reject": ["pie (无连续信息)", "bar (丢分布形状)"]},
    ("compare", "categorical_x_continuous"): {"choose": "boxplot / violin / dot+error bar",
                                              "reject": ["pie (角度比较不可靠)"]},
    ("compare", "few_groups_mean"): {"choose": "bar + error bar (baseline from 0)",
                                     "reject": ["truncated-baseline bar (夸大差异)"]},
    ("trend", "time_series"): {"choose": "line plot",
                               "reject": ["grouped bar (时间看序列走向)"]},
    ("correlation", "two_continuous"): {"choose": "scatter (+fit)",
                                        "reject": ["line (无序)"]},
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
    """按发表级规范设置 rcParams。width_in: 单栏约 3.5in / 双栏约 7in。"""
    params = {
        "figure.figsize": (width_in, height_in),
        "figure.dpi": 100,
        "savefig.dpi": 300,
        "font.size": font_size,
        "axes.labelsize": font_size,
        "axes.titlesize": font_size,
        "xtick.labelsize": font_size - 1,
        "ytick.labelsize": font_size - 1,
        "legend.fontsize": font_size - 1,
        "lines.linewidth": 0.8,
        "axes.linewidth": 0.6,
        "axes.grid": False,
        "pdf.fonttype": 42,          # TrueType 嵌入（可编辑）
        "ps.fonttype": 42,
        "svg.fonttype": "none",
    }
    if _HAVE_MPL:
        plt.rcParams.update(params)
    return params


def save_publication(fig, base_path, dpi=300, close=True):
    """导出矢量 PDF + 300dpi PNG。返回保存的文件列表。"""
    saved = []
    if fig is None or not _HAVE_MPL:
        return saved
    pdf = base_path + ".pdf"
    png = base_path + ".png"
    fig.savefig(pdf, format="pdf", bbox_inches="tight", dpi=dpi)
    fig.savefig(png, format="png", bbox_inches="tight", dpi=dpi)
    saved = [pdf, png]
    if close:
        plt.close(fig)
    return saved


def set_chinese_font(preferred=("SimHei", "Microsoft YaHei", "Noto Sans CJK SC", "Arial Unicode MS")):
    """定位可用中文字体；找不到返回 None。"""
    if not _HAVE_MPL or font_manager is None:
        return None
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in preferred:
        if name in available:
            plt.rcParams["font.sans-serif"] = [name] + list(plt.rcParams.get("font.sans-serif", []))
            plt.rcParams["axes.unicode_minus"] = False
            return name
    return None


def error_bar_definition(etype, values):
    """给定误差线类型，计算数值并返回口径说明。"""
    import statistics
    n = len(values)
    if n < 2:
        return {"type": etype, "n": n, "value": None, "note": "n<2，无法计算误差"}
    mean = sum(values) / n
    sd = statistics.stdev(values)
    if etype == "sd":
        return {"type": "SD", "n": n, "value": round(sd, 6), "note": "标准差，描述离散程度"}
    if etype == "sem":
        return {"type": "SEM", "n": n, "value": round(sd / (n ** 0.5), 6), "note": "均值标准误 = SD/√n"}
    if etype == "ci95":
        import math
        t = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 10: 2.228, 20: 2.086, 30: 2.042, 60: 2.0, 120: 1.98}
        tc = t.get(n - 1, 1.96)
        return {"type": "95% CI", "n": n, "value": round(tc * sd / (n ** 0.5), 6), "note": "均值 95% 置信区间半宽"}
    return {"type": etype, "n": n, "value": None, "note": "未知误差线类型"}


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
    ap = argparse.ArgumentParser(description="scientific-data-visualization helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("chart")
    p.add_argument("--purpose", required=True); p.add_argument("--structure", required=True)

    p = sub.add_parser("grayscale")
    p.add_argument("--colors", nargs="+", default=OKABE_ITO_SEQ)

    p = sub.add_parser("palette")
    p.add_argument("--n", type=int, default=7)

    p = sub.add_parser("errorbar")
    p.add_argument("--type", required=True, choices=["sd", "sem", "ci95"])
    p.add_argument("--values", nargs="+", type=float, required=True)

    p = sub.add_parser("setup")
    p.add_argument("--width", type=float, default=3.5); p.add_argument("--height", type=float, default=2.8)

    args = ap.parse_args(argv)

    def emit(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2))

    result = None
    if args.cmd == "chart":
        result = recommend_chart(args.purpose, args.structure)
        emit(result)
    elif args.cmd == "grayscale":
        result = check_grayscale(args.colors)
        emit(result)
    elif args.cmd == "palette":
        result = {"palette": OKABE_ITO_SEQ[:args.n], "names": ["blue", "orange", "green", "red", "purple", "yellow", "gray"][:args.n],
                  "grayscale": check_grayscale(OKABE_ITO_SEQ[:args.n])}
        emit(result)
    elif args.cmd == "errorbar":
        result = error_bar_definition(args.type, args.values)
        emit(result)
    elif args.cmd == "setup":
        result = {"matplotlib_available": _HAVE_MPL, "params": publication_setup(args.width, args.height)}
        emit(result)
    _write_result_json(result or {}, "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
