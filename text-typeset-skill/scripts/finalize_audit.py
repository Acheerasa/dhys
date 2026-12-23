#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付前的确定性审计：JSON 契约、标签原文、语言/非目标证据和图文件。

本脚本不读取图中像素，不证明文字已正确渲染，也不证明视觉无重叠或无遮挡；
这些仍须由 Agent 对照原图与实际输出图检查。仅使用 Python 标准库。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


IMAGE_FORMATS = {
    ".png": {"png"}, ".jpg": {"jpg", "jpeg"}, ".jpeg": {"jpg", "jpeg"},
    ".svg": {"svg"}, ".webp": {"webp"},
}


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _required_fields(contract):
    """读取常见 output_contract 写法；无法识别时宁可报错，不假装通过。"""
    if isinstance(contract, list):
        fields = contract
    elif isinstance(contract, dict):
        if "required" in contract:
            fields = contract["required"]
        elif "required_fields" in contract:
            fields = contract["required_fields"]
        elif "fields" in contract:
            fields = contract["fields"]
            if isinstance(fields, dict):
                fields = list(fields)
        elif "properties" in contract:
            fields = []  # JSON Schema 未声明 required，不擅自把可选字段变成必填。
        else:
            raise ValueError("output_contract 缺少 required/required_fields/fields/properties")
    else:
        raise ValueError("output_contract 必须是对象或数组")
    if not isinstance(fields, list) or not all(isinstance(x, str) and x for x in fields):
        raise ValueError("output_contract 的必填字段必须是非空字符串数组")
    return list(dict.fromkeys(fields))


def _expected_labels(expected):
    if isinstance(expected, dict) and "labels" in expected:
        expected = expected["labels"]
    if isinstance(expected, dict):
        expected = [{"id": key, "corrected": value} for key, value in expected.items()]
    if not isinstance(expected, list) or not expected:
        raise ValueError("expected 必须是非空标签数组，或包含 labels 数组")
    labels = {}
    for item in expected:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]:
            raise ValueError("每条 expected 标签必须有非空字符串 id")
        if not isinstance(item.get("corrected"), str):
            raise ValueError(f"expected 标签 {item['id']} 缺少字符串 corrected")
        if item["id"] in labels:
            raise ValueError(f"expected 标签 id 重复: {item['id']}")
        labels[item["id"]] = item
    return labels


def _has_evidence(result, kind):
    evidence = result.get("evidence")
    if not isinstance(evidence, list):
        return False
    return any(
        isinstance(item, dict) and item.get("type") == kind
        and str(item.get("claim", "")).strip() and str(item.get("source", "")).strip()
        for item in evidence
    )


def _audit_figures(result, output_dir, errors):
    figures = result.get("figures")
    if not isinstance(figures, list) or not figures:
        errors.append("figures 必须是非空数组")
        return 0
    root = output_dir.resolve()
    checked = 0
    for index, item in enumerate(figures):
        where = f"figures[{index}]"
        if not isinstance(item, dict) or not isinstance(item.get("path"), str) or not item["path"]:
            errors.append(f"{where} 缺少有效 path")
            continue
        path = Path(item["path"])
        path = (root / path).resolve() if not path.is_absolute() else path.resolve()
        try:
            path.relative_to(root)
        except ValueError:
            errors.append(f"{where} 不在输出目录内: {item['path']}")
            continue
        if not path.is_file():
            errors.append(f"{where} 文件不存在: {item['path']}")
            continue
        if path.stat().st_size == 0:
            errors.append(f"{where} 是空文件: {item['path']}")
            continue
        suffix = path.suffix.lower()
        declared = str(item.get("format", "")).lower().lstrip(".")
        if suffix not in IMAGE_FORMATS or declared not in IMAGE_FORMATS.get(suffix, set()):
            errors.append(f"{where} 的 format 与实际图文件扩展名不一致: {item['path']}")
            continue
        checked += 1
    return checked


def audit_delivery(case, expected, result, output_dir, target):
    errors = []
    if not isinstance(case, dict) or not isinstance(result, dict):
        return {"ok": False, "errors": ["case 和 result 必须是 JSON 对象"]}
    try:
        required = _required_fields(case.get("output_contract"))
    except ValueError as exc:
        required = []
        errors.append(str(exc))
    for field in dict.fromkeys(["case_id", *required]):
        if field not in result:
            errors.append(f"result 缺少 output_contract 必填字段: {field}")
    if result.get("case_id") != case.get("case_id"):
        errors.append("case_id 与 case.json 不一致")
    if target not in {"zh", "en", "bilingual"}:
        errors.append("target 必须是 zh/en/bilingual")
    if result.get("language_version") != target:
        errors.append(f"language_version 应为 {target}")

    try:
        expected_by_id = _expected_labels(expected)
    except ValueError as exc:
        expected_by_id = {}
        errors.append(str(exc))
    actual = result.get("label_map")
    actual_by_id = {}
    if not isinstance(actual, list):
        errors.append("label_map 必须是数组")
        actual = []
    for index, item in enumerate(actual):
        if not isinstance(item, dict) or not isinstance(item.get("id"), str):
            errors.append(f"label_map[{index}] 缺少有效 id")
            continue
        lid = item["id"]
        if lid in actual_by_id:
            errors.append(f"label_map id 重复: {lid}")
        actual_by_id[lid] = item
    for lid in sorted(set(expected_by_id) - set(actual_by_id)):
        errors.append(f"label_map 缺少标签: {lid}")
    for lid in sorted(set(actual_by_id) - set(expected_by_id)):
        errors.append(f"label_map 含非目标标签: {lid}")
    for lid, wanted in expected_by_id.items():
        got = actual_by_id.get(lid)
        if got is None:
            continue
        if got.get("corrected") != wanted["corrected"]:
            errors.append(f"标签 {lid} 的 corrected 未与给定文本逐字一致")
        if "lang" in wanted and got.get("lang") != wanted["lang"]:
            errors.append(f"标签 {lid} 的 lang 与给定语言不符")

    verification = result.get("verification")
    if not isinstance(verification, dict):
        verification = {}
        errors.append("verification 必须是对象")
    if verification.get("language_match") is not True or not _has_evidence(result, "language"):
        errors.append("缺少语言版本通过标记或带来源的 language 证据")
    if verification.get("non_target_unchanged") is not True or not _has_evidence(result, "non_target"):
        errors.append("缺少非目标未变标记或带来源的 non_target 证据")

    figure_count = _audit_figures(result, Path(output_dir), errors)
    return {
        "ok": not errors, "errors": errors, "case_id": result.get("case_id"),
        "language_version": target, "checked_labels": len(expected_by_id),
        "checked_figures": figure_count, "required_fields": required,
        "visual_check_required": True,
    }


def main(argv=None):
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="审计文字修图最终交付，不替代视觉检查")
    parser.add_argument("--case", required=True)
    parser.add_argument("--expected", required=True)
    parser.add_argument("--result", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--target", required=True, choices=["zh", "en", "bilingual"])
    parser.add_argument("--report", help="可选：把同一审计报告写入此 JSON 文件")
    args = parser.parse_args(argv)
    try:
        report = audit_delivery(
            _load(args.case), _load(args.expected), _load(args.result),
            Path(args.output_dir), args.target,
        )
    except (OSError, json.JSONDecodeError) as exc:
        report = {"ok": False, "errors": [f"读取审计输入失败: {exc}"],
                  "visual_check_required": True}
    if args.report:
        try:
            Path(args.report).write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
        except OSError as exc:
            report["ok"] = False
            report["errors"].append(f"写入审计报告失败: {exc}")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
