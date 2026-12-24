#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""交付前的确定性审计：JSON 契约、标签原文、语言/非目标证据和图文件。

对能明确关联标签的 SVG text/tspan 另做逐字与原错词残留检查；无映射、
文字转曲和位图标 not_applicable。本脚本不读取像素，不证明实际渲染、
视觉无重叠或无遮挡；这些仍须由 Agent 对照原图与实际输出图检查。仅用标准库。
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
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


def _local_name(tag):
    return tag.rsplit("}", 1)[-1]


def _not_applicable(path, reason):
    return {"figure": path, "status": "not_applicable", "reason": reason,
            "checked_labels": 0, "labels": [], "visual_review_required": True}


def _audit_svg_text(item, path, expected_by_id, actual_by_id, errors):
    """只核验有明确映射的 SVG 源码文字；不能映射时不猜测、不假报通过。"""
    where = item["path"]
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError) as exc:
        errors.append(f"SVG 无法解析，需修复或视觉复核: {where}: {exc}")
        return {"figure": where, "status": "fail", "reason": "svg_parse_error",
                "checked_labels": 0, "labels": [], "visual_review_required": True}
    elements = list(root.iter())
    text_elements = [node for node in elements if _local_name(node.tag) == "text"]
    if not any(_local_name(node.tag) in {"text", "tspan"} for node in elements):
        return _not_applicable(where, "no_extractable_text_maybe_outlined")

    by_id, by_data_id = {}, {}
    for node in elements:
        if node.get("id"):
            by_id.setdefault(node.get("id"), []).append(node)
        if node.get("data-label-id"):
            by_data_id.setdefault(node.get("data-label-id"), []).append(node)

    mappings, ambiguous = {}, []
    has_order = "svg_text_order" in item
    has_map = "svg_text_map" in item
    if has_order and has_map:
        errors.append(f"{where} 不能同时提供 svg_text_order 和 svg_text_map")
        return {"figure": where, "status": "fail", "reason": "conflicting_explicit_mapping",
                "checked_labels": 0, "labels": [], "visual_review_required": True}
    if has_order:
        order = item["svg_text_order"]
        valid = (isinstance(order, list) and len(order) == len(text_elements)
                 and all(isinstance(lid, str) and lid in expected_by_id for lid in order)
                 and len(set(order)) == len(order))
        if not valid:
            errors.append(f"{where} 的 svg_text_order 必须与 text 元素一一对应且 id 唯一、属于 expected")
            return {"figure": where, "status": "fail", "reason": "invalid_explicit_mapping",
                    "checked_labels": 0, "labels": [], "visual_review_required": True}
        mappings = {lid: (node, "document_order") for lid, node in zip(order, text_elements)}
    elif has_map:
        text_map = item["svg_text_map"]
        if not isinstance(text_map, dict):
            errors.append(f"{where} 的 svg_text_map 必须是 label id 到 SVG 元素 id 的对象")
            return {"figure": where, "status": "fail", "reason": "invalid_explicit_mapping",
                    "checked_labels": 0, "labels": [], "visual_review_required": True}
        for lid, node_id in text_map.items():
            candidates = by_id.get(node_id, []) if isinstance(node_id, str) else []
            if lid not in expected_by_id or len(candidates) != 1:
                errors.append(f"{where} 的 svg_text_map 无法唯一映射标签: {lid}")
                return {"figure": where, "status": "fail", "reason": "invalid_explicit_mapping",
                        "checked_labels": 0, "labels": [], "visual_review_required": True}
            mappings[lid] = (candidates[0], "svg_text_map")
    else:
        for lid in expected_by_id:
            candidates = by_data_id.get(lid, [])
            matched_by = "data-label-id"
            if not candidates:
                candidates = [node for node in by_id.get(lid, [])
                              if _local_name(node.tag) in {"text", "tspan"}]
                matched_by = "id"
            if len(candidates) == 1:
                mappings[lid] = (candidates[0], matched_by)
            elif len(candidates) > 1:
                ambiguous.append(lid)
    if not mappings:
        reason = "ambiguous_label_mapping" if ambiguous else "no_unambiguous_label_mapping"
        return _not_applicable(where, reason)

    all_text = "".join(root.itertext())
    labels, failed = [], False
    for lid, (node, matched_by) in mappings.items():
        corrected = expected_by_id[lid]["corrected"]
        extracted = "".join(node.itertext()).strip()
        exact = bool(corrected) and corrected in extracted
        original = actual_by_id.get(lid, {}).get("original")
        can_check_original = (isinstance(original, str) and bool(original)
                              and original != corrected and original not in corrected)
        original_absent = original not in all_text if can_check_original else None
        status = "pass" if exact and original_absent is not False else "fail"
        labels.append({"id": lid, "status": status, "matched_by": matched_by,
                       "corrected_exact": exact, "original_absent": original_absent})
        if not exact:
            errors.append(f"SVG {where} 标签 {lid} 未逐字包含 corrected")
        if original_absent is False:
            errors.append(f"SVG {where} 标签 {lid} 的原错词仍残留: {original}")
        failed = failed or status == "fail"
    for lid in ambiguous:
        labels.append({"id": lid, "status": "not_applicable", "reason": "ambiguous_label_mapping",
                       "corrected_exact": None, "original_absent": None})
    return {"figure": where, "status": "fail" if failed else ("not_applicable" if ambiguous else "pass"),
            "checked_labels": len(mappings), "labels": labels, "visual_review_required": True}


def _audit_figures(result, output_dir, errors, expected_by_id, actual_by_id):
    figures = result.get("figures")
    if not isinstance(figures, list) or not figures:
        errors.append("figures 必须是非空数组")
        return 0, []
    root = output_dir.resolve()
    checked = 0
    text_checks = []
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
        if suffix == ".svg":
            text_checks.append(_audit_svg_text(item, path, expected_by_id, actual_by_id, errors))
        else:
            text_checks.append(_not_applicable(item["path"], "raster_requires_agent_visual_or_ocr"))
    return checked, text_checks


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

    figure_count, svg_text_checks = _audit_figures(
        result, Path(output_dir), errors, expected_by_id, actual_by_id
    )
    return {
        "ok": not errors, "errors": errors, "case_id": result.get("case_id"),
        "language_version": target, "checked_labels": len(expected_by_id),
        "checked_figures": figure_count, "required_fields": required,
        "svg_text_checked_labels": sum(check["checked_labels"] for check in svg_text_checks),
        "svg_text_checks": svg_text_checks, "visual_check_required": True,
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
