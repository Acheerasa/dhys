#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""paper-to-academic-ppt 的确定性助手。

把「论文转学术 PPT」中可固化的部分做成函数：页级大纲校验、证据映射核对、图表编号
一致性检查、以及（python-pptx 可用时）从大纲生成可编辑 PPTX。纯标准库实现结构检查；
PPTX 生成依赖 python-pptx，缺失时降级为纯文本提示，不阻塞主任务。

子命令：
  validate  outline.json [--max-points 5] [--max-pages 20]
            -> 校验大纲结构（叙事字段、每页主张/要点/来源、信息密度、页数）
  evidence  outline.json --paper paper.json
            -> 核对页内引用的图/表编号在论文清单中存在
  check     outline.json --paper paper.json
            -> 图表编号一致性 + 重复检查
  build     outline.json [--template T.pptx] -o out.pptx
            -> 用 python-pptx 生成 PPTX（可选模板）
"""

from __future__ import annotations

import argparse
import json
import re
import sys


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


def validate_outline(outline, max_points=5, max_pages=20):
    issues = []
    narrative = outline.get("narrative", {})
    for k in ("question", "method", "conclusion"):
        if not narrative.get(k):
            issues.append(f"narrative.{k} 缺失")
    pages = outline.get("pages", [])
    if not pages:
        issues.append("pages 为空")
        return {"valid": False, "issues": issues}
    if len(pages) > max_pages:
        issues.append(f"页数 {len(pages)} 超上限 {max_pages}")
    for p in pages:
        pid = p.get("page")
        if not p.get("title"):
            issues.append(f"page {pid} 缺标题（主张）")
        if not p.get("points"):
            issues.append(f"page {pid} 缺要点")
        elif len(p.get("points", [])) > max_points:
            issues.append(f"page {pid} 要点数 {len(p['points'])} 超上限 {max_points}")
        if not p.get("source"):
            issues.append(f"page {pid} 缺证据来源")
    return {"valid": not issues, "issues": issues, "page_count": len(pages)}


def extract_refs(text):
    """从文本提取「图N」「表N」引用。"""
    return set(re.findall(r"(?:图|Fig\.?|Figure\s*|表|Table\s*)\s*(\d+)", str(text)))


def check_evidence(outline, paper):
    """核对页内引用的图/表编号在论文清单中存在。"""
    fig_keys = set(paper.get("figures", []))
    tab_keys = set(paper.get("tables", []))
    problems = []
    for p in outline.get("pages", []):
        pid = p.get("page")
        refs = p.get("figure_refs", [])
        for r in refs:
            num = re.search(r"(\d+)", str(r))
            if num:
                n = num.group(1)
                if r.startswith("表") or r.lower().startswith("table"):
                    if n not in tab_keys and f"表{n}" not in tab_keys:
                        problems.append(f"page {pid} 引用 {r} 不在论文表格清单中")
                else:
                    if n not in fig_keys and f"图{n}" not in fig_keys:
                        problems.append(f"page {pid} 引用 {r} 不在论文图表清单中")
    return {"consistent": not problems, "problems": problems,
            "paper_figures": sorted(fig_keys), "paper_tables": sorted(tab_keys)}


def check_outline(outline, paper):
    """图表编号一致性 + 重复引用检查。"""
    problems = []
    seen_titles = set()
    for p in outline.get("pages", []):
        pid = p.get("page")
        t = p.get("title")
        if t in seen_titles:
            problems.append(f"page {pid} 标题「{t}」与前面重复")
        seen_titles.add(t)
        # 正文要点里的引用与 figure_refs 是否一致
        points_text = " ".join(p.get("points", []))
        refs_in_points = extract_refs(points_text)
        declared = set(re.findall(r"(\d+)", " ".join(p.get("figure_refs", []))))
        if refs_in_points and declared and refs_in_points != declared:
            problems.append(f"page {pid} 正文引用 {sorted(refs_in_points)} 与 figure_refs {sorted(declared)} 不一致")
    ev = check_evidence(outline, paper)
    return {"consistent": (not problems) and ev["consistent"], "problems": problems + ev["problems"]}


def build_pptx(outline, template=None, out_path="out.pptx"):
    """用 python-pptx 从大纲生成 PPTX。返回 (成功, 信息)。"""
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt
    except Exception:
        return False, "python-pptx 缺失；pip install python-pptx 后重试，或由 Agent 用 office 工具生成"

    try:
        prs = Presentation(template) if template else Presentation()
        for p in outline.get("pages", []):
            layout = prs.slide_layouts[1] if len(prs.slide_layouts) > 1 else prs.slide_layouts[0]
            slide = prs.slides.add_slide(layout)
            if slide.shapes.title:
                slide.shapes.title.text = p.get("title", "")
            # 正文占位符填要点
            for shape in slide.placeholders:
                if shape.placeholder_format.idx == 1 and shape != slide.shapes.title:
                    tf = shape.text_frame
                    tf.text = ""
                    for i, pt in enumerate(p.get("points", [])):
                        para = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
                        para.text = ("• " + pt)
            # 备注
            notes = p.get("notes", "")
            if notes and slide.has_notes_slide:
                slide.notes_slide.notes_text_frame.text = notes
        prs.save(out_path)
        return True, out_path
    except Exception as e:
        return False, str(e)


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
    ap = argparse.ArgumentParser(description="paper-to-academic-ppt helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("validate")
    p.add_argument("json"); p.add_argument("--max-points", type=int, default=5); p.add_argument("--max-pages", type=int, default=20)

    p = sub.add_parser("evidence")
    p.add_argument("json"); p.add_argument("--paper", required=True)

    p = sub.add_parser("check")
    p.add_argument("json"); p.add_argument("--paper", required=True)

    p = sub.add_parser("build")
    p.add_argument("json"); p.add_argument("--template", default=None); p.add_argument("-o", "--out", default="out.pptx")

    args = ap.parse_args(argv)

    def load(pth):
        with open(pth, encoding="utf-8") as fh:
            return json.load(fh)

    def emit(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2))

    result = None
    if args.cmd == "validate":
        result = validate_outline(load(args.json), args.max_points, args.max_pages)
        emit(result)
    elif args.cmd == "evidence":
        result = check_evidence(load(args.json), load(args.paper))
        emit(result)
    elif args.cmd == "check":
        result = check_outline(load(args.json), load(args.paper))
        emit(result)
    elif args.cmd == "build":
        ok, msg = build_pptx(load(args.json), args.template, args.out)
        result = {"ok": ok, "message": msg, "out": args.out}
        emit(result)
    _write_result_json(result or {}, "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
