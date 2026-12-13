#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""academic-ppt-generate-edit 的确定性助手。

把「学术 PPT 生成与编辑」中可固化的部分做成函数：页级大纲校验、证据映射核对、
图表插入规划（重绘 vs 引用）、逐页 diff、版本记录。纯标准库；PPTX 生成依赖
python-pptx（缺失时由 Agent pip 安装或改用 office 工具）。

子命令：
  validate     outline.json [--max-points 5] [--max-pages 20]
  evidence     outline.json --paper paper.json
  figure-plan  outline.json --figures figures.json
               -> 依据「是否可提取数值」判定每张图 redraw / cite
  diff         v1.json v2.json
               -> 逐页 diff：added / removed / changed
  version-log  versions.json --version v2 --changes changes.json --prev v1 [--rollback v1]
               -> 追加版本记录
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
    roles = set()
    for p in pages:
        pid = p.get("page")
        if not p.get("title"):
            issues.append(f"page {pid} 缺标题")
        if not p.get("points"):
            issues.append(f"page {pid} 缺要点")
        elif len(p.get("points", [])) > max_points:
            issues.append(f"page {pid} 要点数超上限")
        if not p.get("source"):
            issues.append(f"page {pid} 缺证据来源")
        if p.get("role"):
            roles.add(p["role"])
    if roles and "conclusion" not in roles:
        issues.append("缺 conclusion 页（叙事角色）")
    return {"valid": not issues, "issues": issues, "page_count": len(pages), "roles": sorted(roles)}


def check_evidence(outline, paper):
    fig_keys = set(paper.get("figures", []))
    tab_keys = set(paper.get("tables", []))
    problems = []
    for p in outline.get("pages", []):
        for r in p.get("figure_refs", []):
            num = re.search(r"(\d+)", str(r))
            if num:
                n = num.group(1)
                if str(r).startswith("表") or str(r).lower().startswith("table"):
                    if n not in tab_keys and f"表{n}" not in tab_keys:
                        problems.append(f"page {p.get('page')} 引用 {r} 不在表格清单")
                else:
                    if n not in fig_keys and f"图{n}" not in fig_keys:
                        problems.append(f"page {p.get('page')} 引用 {r} 不在图表清单")
    return {"consistent": not problems, "problems": problems}


def figure_plan(outline, figures):
    """figures: {"图1": {"has_data": true/false}, ...} 或 [{"ref":"图1","has_data":true}]。"""
    fig_map = {}
    if isinstance(figures, dict):
        fig_map = figures
    else:
        for f in figures:
            fig_map[f.get("ref", f.get("id"))] = f
    plan = []
    for p in outline.get("pages", []):
        for r in p.get("figure_refs", []):
            info = fig_map.get(r) or {}
            has_data = info.get("has_data", False)
            disposition = "redraw" if has_data else "cite"
            plan.append({"page": p.get("page"), "ref": r, "disposition": disposition,
                         "reason": "可提取数值→重绘" if has_data else "无可用数值/示意→引用原图"})
    return {"figure_plan": plan}


def diff_outline(v1, v2):
    """逐页 diff：以 page 号为键，报告 added/removed/changed。"""
    m1 = {p.get("page"): p for p in v1.get("pages", [])}
    m2 = {p.get("page"): p for p in v2.get("pages", [])}
    added = [k for k in m2 if k not in m1]
    removed = [k for k in m1 if k not in m2]
    changed = []
    for k in m1:
        if k in m2 and m1[k] != m2[k]:
            # 具体改了什么
            deltas = []
            if m1[k].get("title") != m2[k].get("title"):
                deltas.append("title")
            if m1[k].get("points") != m2[k].get("points"):
                deltas.append("points")
            if m1[k].get("figure_refs") != m2[k].get("figure_refs"):
                deltas.append("figure_refs")
            if m1[k].get("role") != m2[k].get("role"):
                deltas.append("role")
            changed.append({"page": k, "changed": deltas})
    return {"added": added, "removed": removed, "changed": changed,
            "summary": f"+{len(added)} -{len(removed)} ~{len(changed)}"}


def append_version(log_path, version, changes, prev, rollback_to=None):
    entry = {"version": version, "prev": prev, "changes": changes}
    if rollback_to:
        entry["rollback_to"] = rollback_to
    data = []
    try:
        with open(log_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        data = []
    if not isinstance(data, list):
        data = [data]
    data.append(entry)
    with open(log_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
    return {"versions": data, "latest": version}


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
    ap = argparse.ArgumentParser(description="academic-ppt-generate-edit helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("validate")
    p.add_argument("json"); p.add_argument("--max-points", type=int, default=5); p.add_argument("--max-pages", type=int, default=20)

    p = sub.add_parser("evidence")
    p.add_argument("json"); p.add_argument("--paper", required=True)

    p = sub.add_parser("figure-plan")
    p.add_argument("json"); p.add_argument("--figures", required=True)

    p = sub.add_parser("diff")
    p.add_argument("v1"); p.add_argument("v2")

    p = sub.add_parser("version-log")
    p.add_argument("log"); p.add_argument("--version", required=True); p.add_argument("--changes", required=True)
    p.add_argument("--prev", required=True); p.add_argument("--rollback", default=None)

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
    elif args.cmd == "figure-plan":
        result = figure_plan(load(args.json), load(args.figures))
        emit(result)
    elif args.cmd == "diff":
        result = diff_outline(load(args.v1), load(args.v2))
        emit(result)
    elif args.cmd == "version-log":
        result = append_version(args.log, args.version, load(args.changes), args.prev, args.rollback)
        emit(result)
    _write_result_json(result or {}, "/app/output")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
