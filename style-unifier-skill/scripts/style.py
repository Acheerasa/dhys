#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""figure-series-style-unifier 的确定性助手。

把「系列图风格统一」中的可固化部分做成函数：样式配置初始化/校验、配色与灰度检查、
系列图一致性核对（配色 hex、字体、素材映射、节点数量）。纯标准库，无第三方依赖。
主绘图（SVG/PNG）由 Agent 用 scientific-python（matplotlib）或生图模型完成，本脚本
负责「唯一事实来源」的维护与逐图一致性验证。

子命令：
  init     --id STYLE_ID -o style.json          -> 生成默认样式配置（Okabe-Ito）
  validate style.json                            -> 校验配置结构（hex/字体/映射/规则）
  check    style.json --figures figures.json    -> 逐图一致性核对
  audit    --case case.json --result result.json --output-dir /app/output
  execute  --case case.json --manifest delivery.json --output-dir /app/output
  grayscale --colors "#0072B2" "#E69F00" ...     -> 灰度可辨检查

execute 总是落盘 result.json 与 contract_audit.json；审计失败返回非零且 status=partial。
"""

from __future__ import annotations

import argparse
import json
import re
import sys

from contract import audit_delivery, execute


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


OKABE_ITO = ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7", "#F0E442", "#999999"]

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def is_valid_hex(s):
    return bool(HEX_RE.match(str(s)))


def luminance(hex_color):
    c = str(hex_color).lstrip("#")
    if len(c) != 6:
        return None
    r, g, b = (int(c[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def check_grayscale(palette, threshold=0.05):
    lums = [(c, round(luminance(c), 3)) for c in palette]
    ok = all(abs(a[1] - b[1]) >= threshold for i, a in enumerate(lums) for b in lums[i + 1:])
    return {"distinguishable": ok, "luminance": lums, "threshold": threshold}


def init_style(style_id="G01-basic"):
    return {
        "style_id": style_id,
        "source": "default (Okabe-Ito colorblind-safe)",
        "palette": {"background": "#FFFFFF", "text": "#000000", "series": OKABE_ITO[:5]},
        "font": {"family": "Arial", "title_pt": 12, "label_pt": 10, "tick_pt": 8},
        "stroke": {"width": 1.5, "corner": "round", "dash": []},
        "node": {"shape": "circle", "fill": "#0072B2", "stroke": "#000000", "size": 8},
        "asset_map": {},
        "rules": [
            "同一对象 → 同一素材、同一颜色、同一尺寸，贯穿全系列",
            "字体统一：标题 12pt / 标注 10pt / 刻度 8pt，family Arial",
            "描边 1.5、圆角；连续量色标用感知均匀色，避免彩虹色",
            "配色色盲安全（Okabe-Ito 或等价）并做灰度检查",
            "保留每张图原科学内容、布局朝向与节点数量，不增删",
        ],
    }


def validate_style(config):
    issues = []
    if not isinstance(config, dict):
        return ["config 不是对象"]
    if not config.get("style_id"):
        issues.append("缺少 style_id")
    palette = config.get("palette", {})
    series = palette.get("series", [])
    if not series:
        issues.append("palette.series 为空")
    else:
        bad = [c for c in series if not is_valid_hex(c)]
        if bad:
            issues.append(f"palette.series 含非 hex 颜色: {bad}")
    for key in ("background", "text"):
        if key in palette and not is_valid_hex(palette[key]):
            issues.append(f"palette.{key} 非 hex: {palette[key]}")
    font = config.get("font", {})
    if not font.get("family"):
        issues.append("font.family 缺失")
    for k in ("title_pt", "label_pt", "tick_pt"):
        if not isinstance(font.get(k), (int, float)):
            issues.append(f"font.{k} 缺失或非数值")
    if "asset_map" not in config:
        issues.append("缺少 asset_map")
    rules = config.get("rules", [])
    if not rules:
        issues.append("rules 为空")
    return issues


def check_figure(config, fig):
    """核对单张图与样式配置的一致性。"""
    problems = []
    checks = {}
    series = config.get("palette", {}).get("series", [])
    family = config.get("font", {}).get("family")
    asset_map = config.get("asset_map", {})

    colors = fig.get("colors", [])
    if colors and series:
        allowed = {str(c).upper() for c in series + [config.get("palette", {}).get("background"),
                                                        config.get("palette", {}).get("text")] if c}
        # 旧实现把非 hex 颜色过滤掉，导致 "red"、空字符串等错误反而通过。
        bad = [c for c in colors if not is_valid_hex(c) or str(c).upper() not in allowed]
        if bad:
            problems.append(f"fig {fig.get('id')} 用了非 hex 或样式配置外的颜色: {bad}")
        checks["palette_match"] = not bad
    else:
        checks["palette_match"] = None

    fonts = fig.get("fonts", [])
    if fonts and family:
        checks["font_match"] = all(f == family for f in fonts)
        if not checks["font_match"]:
            problems.append(f"fig {fig.get('id')} 字体 {fonts} 与配置 {family} 不一致")
    else:
        checks["font_match"] = None

    objects = fig.get("objects", [])
    if objects:
        missing = [o for o in objects if o not in asset_map]
        checks["asset_match"] = not missing
        if missing:
            problems.append(f"fig {fig.get('id')} 对象 {missing} 无素材映射")
    else:
        checks["asset_match"] = None

    checks["node_count"] = fig.get("nodes")
    expected_nodes = fig.get("source_nodes", fig.get("expected_nodes"))
    if expected_nodes is not None:
        checks["node_count_match"] = fig.get("nodes") == expected_nodes
        if not checks["node_count_match"]:
            problems.append(f"fig {fig.get('id')} 节点数 {fig.get('nodes')} 与基线 {expected_nodes} 不一致")
    else:
        checks["node_count_match"] = None
    checks["orientation"] = fig.get("orientation")
    expected_orientation = fig.get("source_orientation", fig.get("expected_orientation"))
    if expected_orientation is not None:
        checks["orientation_match"] = fig.get("orientation") == expected_orientation
        if not checks["orientation_match"]:
            problems.append(f"fig {fig.get('id')} 朝向 {fig.get('orientation')} 与基线 {expected_orientation} 不一致")
    else:
        checks["orientation_match"] = None
    return {"id": fig.get("id"), "checks": checks, "problems": problems}


def check_consistency(config, figures):
    if isinstance(figures, dict):
        figures = figures.get("figures", [])
    if not isinstance(figures, list) or not all(isinstance(f, dict) for f in figures):
        return {"consistent": False, "error": "figures 必须是数组或含 figures 数组的对象",
                "figures": [], "grayscale": check_grayscale(config.get("palette", {}).get("series", []))}
    per_fig = [check_figure(config, f) for f in figures]
    any_problem = any(p["problems"] for p in per_fig)
    return {"consistent": not any_problem, "figures": per_fig,
            "grayscale": check_grayscale(config.get("palette", {}).get("series", []))}


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="figure-series-style-unifier helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init")
    p.add_argument("--id", default="G01-basic"); p.add_argument("-o", "--out", default="-")

    p = sub.add_parser("validate")
    p.add_argument("json")

    p = sub.add_parser("check")
    p.add_argument("json"); p.add_argument("--figures", required=True)

    p = sub.add_parser("audit", help="只审计现有 result，不改文件；失败返回 1")
    p.add_argument("--case", required=True)
    p.add_argument("--result", required=True)
    p.add_argument("--output-dir", required=True)

    p = sub.add_parser("execute", help="从 delivery manifest 收束 result 并总是写审计报告")
    p.add_argument("--case", required=True)
    p.add_argument("--manifest", required=True)
    p.add_argument("--output-dir", required=True)
    p.add_argument("--result")
    p.add_argument("--audit-out")

    p = sub.add_parser("grayscale")
    p.add_argument("--colors", nargs="+", default=OKABE_ITO[:5])

    args = ap.parse_args(argv)

    def load(pth):
        with open(pth, encoding="utf-8") as fh:
            return json.load(fh)

    def emit(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2))

    if args.cmd == "init":
        obj = init_style(args.id)
        if args.out == "-":
            emit(obj)
        else:
            with open(args.out, "w", encoding="utf-8") as fh:
                json.dump(obj, fh, ensure_ascii=False, indent=2)
            emit({"out": args.out})
    elif args.cmd == "validate":
        issues = validate_style(load(args.json))
        emit({"valid": not issues, "issues": issues})
        return 0 if not issues else 1
    elif args.cmd == "check":
        report = check_consistency(load(args.json), load(args.figures))
        emit(report)
        return 0 if report["consistent"] else 1
    elif args.cmd == "audit":
        report = audit_delivery(load(args.case), load(args.result), args.output_dir)
        emit(report)
        return 0 if report["ok"] else 1
    elif args.cmd == "execute":
        report = execute(args.case, args.manifest, args.output_dir, args.result, args.audit_out)
        emit(report)
        return 0 if report["ok"] else 1
    elif args.cmd == "grayscale":
        emit(check_grayscale(args.colors))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
