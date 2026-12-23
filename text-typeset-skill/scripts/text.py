#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""figure-text-correction-typeset 的确定性助手。

把「文字修正与中英双语排版」中可固化的部分做成函数：标签核对、单位/科学符号写法
检查、语言版本检测。纯标准库，无第三方依赖。主修图（文字替换与排版）由 Agent 用
scientific-python（matplotlib）或生图模型完成，本脚本负责「文字准确 + 语言版本」的
可复核核对。

子命令：
  verify   labels.json --expected expected.json [--target zh|en|bilingual]
           -> 逐标签核对（拼写/是否与给定正确文字一致/语言版本）
  units    labels.json
           -> 检查常见单位/科学符号写法问题并给修正建议
  language labels.json --target zh|en|bilingual
           -> 检测每标签语言版本是否符合要求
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


# 常见单位/符号不规范写法 -> 规范写法；仅给建议，不替代题目给定文本。
SUPERSCRIPT_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def _scientific_notation(match):
    return "×10⁻" + match.group(1).translate(SUPERSCRIPT_DIGITS)


UNIT_FIXES = [
    (r"\bug\b", "μg", "微克，μ 为希腊字母，勿用 u 代替"),
    (r"\bum\b", "μm", "微米，勿用 u 代替"),
    (r"\bm2\b", "m²", "平方米，用上标 2"),
    (r"\bm3\b", "m³", "立方米，用上标 3"),
    (r"\bcm2\b", "cm²", "平方厘米，用上标"),
    (r"\bcm3\b", "cm³", "立方厘米，用上标"),
    (r"\bm/s2\b", "m/s²", "加速度单位，用上标 2"),
    (r"x10-(\d+)", _scientific_notation, "科学计数法，用 ×10 与上标负指数"),
    (r"(\d+)\s*oC", r"\1 °C", "摄氏度，用 °C 且数字与单位间留空格"),
    (r"\bdeg\s*C\b", "°C", "摄氏度，用 °C"),
    (r"\bdeg\s*F\b", "°F", "华氏度，用 °F"),
]


def fix_units(text):
    """返回文本中发现的单位写法问题与具体修正建议。"""
    issues = []
    for pat, repl, note in UNIT_FIXES:
        match = re.search(pat, text)
        if match:
            suggestion = repl(match) if callable(repl) else match.expand(repl)
            issues.append({"pattern": pat, "found": match.group(0),
                           "suggestion": suggestion, "note": note})
    return issues


def has_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text))


def language_of(text):
    """粗略判定文本语言：zh / en / bilingual / mixed。"""
    cjk = has_cjk(text)
    ascii_letters = bool(re.search(r"[A-Za-z]", text))
    if cjk and ascii_letters:
        return "mixed"
    if cjk:
        return "zh"
    return "en"


def language_ok(text, target):
    """文本语言是否符合目标版本。"""
    if target == "bilingual":
        # 双语既允许纯中文、纯英文，也允许中英混排；只要包含有效文本即可
        return bool(text.strip())
    if target == "zh":
        return language_of(text) in ("zh", "mixed") or not has_cjk(text) and not re.search(r"[A-Za-z]", text)
    if target == "en":
        return not has_cjk(text)
    return True


def verify_labels(labels, expected, target=None):
    """逐标签核对。labels: [{"id","text"}]；expected: {"id":"correct"} 或 [{"id","correct"}]。"""
    exp = {}
    if isinstance(expected, dict):
        exp = expected
    else:
        for e in expected:
            exp[e.get("id")] = e.get("correct", e.get("text", ""))

    results = []
    for lb in labels:
        lid = lb.get("id")
        text = lb.get("text", "")
        correct = exp.get(lid)
        entry = {"id": lid, "text": text}
        if correct is None:
            entry["match"] = None
            entry["problem"] = "无给定正确文字，须标 uncertainty，不擅自翻译"
        elif correct == text:
            entry["match"] = True
        else:
            entry["match"] = False
            entry["expected"] = correct
        if target is not None and text:
            entry["language_ok"] = language_ok(text, target)
            entry["language"] = language_of(text)
        results.append(entry)
    actual_ids = [r.get("id") for r in results]
    complete = len(actual_ids) == len(set(actual_ids)) and set(actual_ids) == set(exp)
    all_match = bool(results) and complete and all(r.get("match") is True for r in results)
    return {"labels": results, "all_match": all_match}


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="figure-text-correction-typeset helper")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("verify")
    p.add_argument("json"); p.add_argument("--expected", required=True); p.add_argument("--target", default=None)

    p = sub.add_parser("units")
    p.add_argument("json")

    p = sub.add_parser("language")
    p.add_argument("json"); p.add_argument("--target", required=True, choices=["zh", "en", "bilingual"])

    args = ap.parse_args(argv)

    def load(pth):
        with open(pth, encoding="utf-8") as fh:
            return json.load(fh)

    def emit(obj):
        print(json.dumps(obj, ensure_ascii=False, indent=2))

    if args.cmd == "verify":
        emit(verify_labels(load(args.json), load(args.expected), args.target))
    elif args.cmd == "units":
        labels = load(args.json)
        out = []
        for lb in labels:
            issues = fix_units(lb.get("text", ""))
            if issues:
                out.append({"id": lb.get("id"), "text": lb.get("text"), "issues": issues})
        emit({"unit_issues": out})
    elif args.cmd == "language":
        labels = load(args.json)
        out = []
        for lb in labels:
            text = lb.get("text", "")
            ok = language_ok(text, args.target)
            out.append({"id": lb.get("id"), "text": text, "language": language_of(text),
                        "target": args.target, "ok": ok})
        emit({"labels": out, "all_ok": all(o["ok"] for o in out)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
