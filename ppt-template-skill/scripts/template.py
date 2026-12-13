#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""academic-ppt-template-fit 的确定性助手。

把「模板套用与版式适配」中可固化的部分做成函数：字号阶梯（文本适配）、图表等比
缩放/裁切计算、批量一致性核对、模板结构检查（python-pptx 可用时）。纯标准库；
模板读写依赖 python-pptx（缺失时由 Agent pip 安装）。

子命令：
  font-scale  --text "..." --width-cm 12 --base-pt 20 [--min-pt 12]
              -> 依据文本长度与容器宽度计算可读字号（不压到不可读）
  fit-figure  --img-w 1200 --img-h 800 --box-w 10 --box-h 6 --unit cm
              -> 等比缩放因子 / 是否需要裁切
  consistency pages.json
              -> 批量一致性核对（页脚/页码/标题位置/字号层级）
  inspect     template.pptx
              -> 读母版/版式/占位符结构（python-pptx）
"""

from __future__ import annotations

import argparse
import json
import math
import sys


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


def font_scale(text, width_cm, base_pt=20, min_pt=12, chars_per_cm=2.2):
    """按容器宽度与文本长度计算可读字号，不低于 min_pt（不压到不可读）。"""
    n = len(text)
    # 每厘米可容纳字符数（经验值，可调）
    fit_pt = base_pt * (width_cm * chars_per_cm / max(n, 1))
    fit_pt = max(min_pt, fit_pt)
    fit_pt = min(base_pt, fit_pt)
    overflow = n > width_cm * chars_per_cm
    return {"text_len": n, "width_cm": width_cm, "base_pt": base_pt, "min_pt": min_pt,
            "recommended_pt": round(fit_pt, 1), "overflow": overflow,
            "note": "换行/精简建议" if overflow else "单行可容纳"}


def fit_figure(img_w, img_h, box_w, box_h, unit="cm"):
    """等比缩放：返回缩放因子与是否需要裁切。"""
    scale = min(box_w / img_w, box_h / img_h)
    new_w = img_w * scale
    new_h = img_h * scale
    crop = abs(new_w - box_w) > 1e-6 or abs(new_h - box_h) > 1e-6
    return {"scale": round(scale, 4), "new_size": (round(new_w, 2), round(new_h, 2)),
            "box": (box_w, box_h), "aspect_kept": True, "crop_needed": crop}


def check_consistency(pages):
    """pages: [{"page":1,"footer":true,"page_number":true,"title_pos":"left","title_pt":28}, ...]"""
    problems = []
    if not pages:
        return {"consistent": True, "problems": ["无页面"]}
    first = pages[0]
    for p in pages:
        pid = p.get("page")
        for k in ("footer", "page_number", "title_pos", "title_pt", "body_pt"):
            if k in first and k in p and p[k] != first[k]:
                problems.append(f"page {pid} 的 {k}={p[k]} 与首页 {first[k]} 不一致")
    return {"consistent": not problems, "problems": problems,
            "baseline": {k: first.get(k) for k in ("footer", "page_number", "title_pos", "title_pt", "body_pt")}}


def inspect_template(path):
    try:
        from pptx import Presentation
    except Exception:
        return {"ok": False, "message": "python-pptx 缺失；pip install python-pptx 后重试"}
    try:
        prs = Presentation(path)
        masters = []
        for m in prs.slide_masters:
            layouts = []
            for lay in m.slide_layouts:
                phs = []
                for ph in lay.placeholders:
                    phs.append({"idx": ph.placeholder_format.idx,
                                "type": str(ph.placeholder_format.type),
                                "name": ph.name})
                layouts.append({"layout": lay.name, "placeholders": phs})
            masters.append({"master": m.name, "layouts": layouts})
        return {"ok": True, "slide_width": prs.slide_width, "slide_height": prs.slide_height,
                "masters": masters}
    except Exception as e:
        return {"ok": False, "message": str(e)}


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
    ap = argparse.ArgumentParser(description="academic-ppt-template-fit helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("font-scale")
    p.add_argument("--text", required=True); p.add_argument("--width-cm", type=float, required=True)
    p.add_argument("--base-pt", type=float, default=20); p.add_argument("--min-pt", type=float, default=12)

    p = sub.add_parser("fit-figure")
    p.add_argument("--img-w", type=float, required=True); p.add_argument("--img-h", type=float, required=True)
    p.add_argument("--box-w", type=float, required=True); p.add_argument("--box-h", type=float, required=True)
    p.add_argument("--unit", default="cm")

    p = sub.add_parser("consistency")
    p.add_argument("json")

    p = sub.add_parser("inspect")
    p.add_argument("pptx")

    args = ap.parse_args(argv)

    def emit(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2))

    result = None
    if args.cmd == "font-scale":
        result = font_scale(args.text, args.width_cm, args.base_pt, args.min_pt)
        emit(result)
    elif args.cmd == "fit-figure":
        result = fit_figure(args.img_w, args.img_h, args.box_w, args.box_h, args.unit)
        emit(result)
    elif args.cmd == "consistency":
        with open(args.json, encoding="utf-8") as fh:
            result = check_consistency(json.load(fh))
            emit(result)
    elif args.cmd == "inspect":
        result = inspect_template(args.pptx)
        emit(result)
    _write_result_json(result or {}, "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
