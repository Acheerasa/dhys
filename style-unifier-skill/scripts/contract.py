#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Machine checks for G01 delivery contracts. Standard library only.

This module deliberately does not judge scientific correctness or visual quality. It
checks files and explicit evidence, and requires a separate visual_review declaration.
"""
from __future__ import annotations

import copy
import json
import os
import re
import struct
import tempfile
import xml.etree.ElementTree as ET
import zlib
from collections import Counter

HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
VECTOR_TAGS = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "use"}
VISUAL_FLAGS = (
    "reviewed",
    "scientific_content_preserved",
    "layout_preserved",
    "node_count_preserved",
    "specified_objects_and_asset_counts_match",
)


def _local(tag):
    return tag.rsplit("}", 1)[-1]


def _path(ref):
    if isinstance(ref, str):
        return ref
    if isinstance(ref, dict):
        return ref.get("path") or ref.get("file")
    return None


def _resolve(value, base):
    return os.path.abspath(value if os.path.isabs(value) else os.path.join(base, value))


def _inside(path, directory):
    try:
        return os.path.commonpath([os.path.abspath(path), os.path.abspath(directory)]) == os.path.abspath(directory)
    except (ValueError, OSError):
        return False


def _json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def _atomic_json(path, value):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".contract-", suffix=".json", dir=os.path.dirname(os.path.abspath(path)))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _json_pointer(document, pointer):
    if pointer in ("", None):
        return document
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError("JSON Pointer 必须以 / 开头")
    current = document
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(current, list):
            current = current[int(token)]
        elif isinstance(current, dict):
            current = current[token]
        else:
            raise KeyError(token)
    return current


def parse_svg(path):
    """Parse SVG and return auditable vector/node/metadata evidence."""
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError, UnicodeError) as exc:
        raise ValueError("SVG 不可解析: %s" % exc)
    root = tree.getroot()
    if _local(root.tag) != "svg":
        raise ValueError("XML 根元素不是 svg")
    elements = list(root.iter())
    if not any(_local(el.tag) in VECTOR_TAGS for el in elements):
        raise ValueError("SVG 没有可编辑矢量/文本元素（ raster-only 不合格）")
    node_ids = [el.attrib["data-node-id"] for el in elements if "data-node-id" in el.attrib]
    duplicates = sorted(key for key, count in Counter(node_ids).items() if count > 1)
    if duplicates:
        raise ValueError("data-node-id 重复: %s" % duplicates)
    ids = {el.attrib["id"] for el in elements if el.attrib.get("id")}
    hrefs = []
    for el in elements:
        for key, value in el.attrib.items():
            if _local(key) == "href" and value:
                hrefs.append(value)
    return {
        "root": root,
        "figure_id": root.attrib.get("data-figure-id"),
        "style_id": root.attrib.get("data-style-id"),
        "orientation": root.attrib.get("data-orientation"),
        "node_count": len(node_ids),
        "node_ids": node_ids,
        "object_counts": dict(Counter(el.attrib["data-object"] for el in elements if el.attrib.get("data-object"))),
        "object_assets": [(el.attrib.get("data-object"), el.attrib.get("data-asset")) for el in elements if el.attrib.get("data-object")],
        "object_styles": [{
            "object": el.attrib["data-object"],
            "asset": el.attrib.get("data-asset"),
            "palette_role": el.attrib.get("data-palette-role"),
            "font_role": el.attrib.get("data-font-role"),
            "fill": el.attrib.get("fill"),
            "font_family": el.attrib.get("font-family"),
            "font_size": el.attrib.get("font-size"),
        } for el in elements if el.attrib.get("data-object")],
        "ids": ids,
        "hrefs": hrefs,
    }


def _png_row_bytes(width, channels, depth):
    return (width * channels * depth + 7) // 8


def _check_png_filters(raw, width, height, channels, depth, interlace):
    passes = [(0, 0, 1, 1)] if interlace == 0 else [
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2),
    ]
    offset = 0
    for x0, y0, dx, dy in passes:
        pw = 0 if width <= x0 else (width - x0 + dx - 1) // dx
        ph = 0 if height <= y0 else (height - y0 + dy - 1) // dy
        if not pw or not ph:
            continue
        stride = _png_row_bytes(pw, channels, depth)
        for _ in range(ph):
            if offset >= len(raw) or raw[offset] > 4:
                raise ValueError("PNG filter 字节无效或数据截断")
            offset += 1 + stride
    if offset != len(raw):
        raise ValueError("PNG 解压数据长度与 IHDR 不符")


def parse_png(path):
    """Validate PNG signature, chunks, CRC, zlib stream, dimensions and filters."""
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise ValueError("PNG 不可读取: %s" % exc)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("PNG signature 无效")
    pos, chunks, idat = 8, [], []
    header = None
    ended = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError("PNG chunk 截断")
        length = struct.unpack(">I", data[pos:pos + 4])[0]
        kind = data[pos + 4:pos + 8]
        end = pos + 12 + length
        if end > len(data):
            raise ValueError("PNG chunk 数据截断")
        payload = data[pos + 8:pos + 8 + length]
        expected = struct.unpack(">I", data[pos + 8 + length:end])[0]
        if zlib.crc32(kind + payload) & 0xffffffff != expected:
            raise ValueError("PNG %s CRC 无效" % kind.decode("latin1"))
        chunks.append(kind)
        if kind == b"IHDR":
            if header is not None or length != 13 or pos != 8:
                raise ValueError("PNG IHDR 位置或长度无效")
            header = struct.unpack(">IIBBBBB", payload)
        elif kind == b"IDAT":
            idat.append(payload)
        elif kind == b"IEND":
            if length != 0:
                raise ValueError("PNG IEND 长度无效")
            ended = True
            if end != len(data):
                raise ValueError("PNG IEND 后有多余字节")
            pos = end
            break
        pos = end
    if header is None or not ended or not idat or chunks[-1] != b"IEND":
        raise ValueError("PNG 缺少 IHDR、IDAT 或 IEND")
    width, height, depth, color, compression, filtering, interlace = header
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(color)
    if not width or not height or channels is None:
        raise ValueError("PNG 尺寸或 color type 无效")
    if depth not in (1, 2, 4, 8, 16) or (color in (2, 4, 6) and depth < 8) or (color == 3 and depth == 16):
        raise ValueError("PNG bit depth/color type 组合无效")
    if compression != 0 or filtering != 0 or interlace not in (0, 1):
        raise ValueError("PNG compression/filter/interlace 无效")
    try:
        raw = zlib.decompress(b"".join(idat))
    except zlib.error as exc:
        raise ValueError("PNG IDAT zlib 流无效: %s" % exc)
    _check_png_filters(raw, width, height, channels, depth, interlace)
    return {"width": width, "height": height, "bit_depth": depth, "color_type": color, "interlace": interlace}


class Audit:
    def __init__(self, case, result, output_dir):
        self.case = case
        self.result = result
        self.output_dir = os.path.abspath(output_dir)
        self.errors = []
        self.warnings = []
        self.report = {"ok": False, "case_id": case.get("case_id") if isinstance(case, dict) else None,
                       "errors": self.errors, "warnings": self.warnings, "figures": []}

    def error(self, code, message):
        self.errors.append({"code": code, "message": message})

    def warning(self, code, message):
        self.warnings.append({"code": code, "message": message})

    def file(self, ref, base, code, output_only=False):
        value = _path(ref)
        if not value:
            self.error(code, "缺少文件路径: %r" % (ref,))
            return None
        path = _resolve(value, base)
        if output_only and not _inside(path, self.output_dir):
            self.error(code + "_outside_output", "交付文件必须位于 output 目录: %s" % value)
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            self.error(code, "文件不存在或为空: %s" % value)
            return None
        return path

    def asset_ref(self, ref, base, code):
        if not isinstance(ref, str) or not ref.strip():
            self.error(code, "素材引用为空")
            return None
        filename, sep, fragment = ref.partition("#")
        if not filename:
            self.error(code, "素材必须是真实文件路径，可带 #fragment: %s" % ref)
            return None
        path = _resolve(filename, base)
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            self.error(code, "素材文件不存在或为空: %s" % ref)
            return None
        if fragment:
            try:
                root = ET.parse(path).getroot()
                ids = {el.attrib.get("id") for el in root.iter()}
            except (ET.ParseError, OSError) as exc:
                self.error(code, "带 fragment 的素材不是可解析 SVG/XML: %s (%s)" % (ref, exc))
                return None
            if fragment not in ids:
                self.error(code, "素材 fragment 不存在: %s" % ref)
                return None
        return os.path.normcase(path) + (sep + fragment if sep else "")

    def baseline(self, fig):
        baseline = fig.get("baseline")
        if not isinstance(baseline, dict):
            self.error("baseline_missing", "figure %s 缺少 baseline" % fig.get("id"))
            return None, None, None, None
        target, source = None, baseline.get("evidence")
        if baseline.get("case_pointer"):
            pointer = baseline["case_pointer"]
            try:
                target = _json_pointer(self.case, pointer)
                source = "/input/case.json#%s" % pointer
            except (KeyError, IndexError, ValueError, TypeError) as exc:
                self.error("baseline_pointer", "figure %s baseline 指针无效: %s" % (fig.get("id"), exc))
                return None, None, source, target
        elif baseline.get("source_svg"):
            path = self.file(baseline["source_svg"], os.path.dirname(self.output_dir), "baseline_svg")
            if path:
                try:
                    parsed = parse_svg(path)
                    target = {"node_count": parsed["node_count"], "orientation": parsed["orientation"]}
                    source = path
                except ValueError as exc:
                    self.error("baseline_svg", str(exc))
        nodes = baseline.get("nodes", baseline.get("node_count"))
        orientation = baseline.get("orientation")
        if target is not None:
            if not isinstance(target, dict):
                self.error("baseline_target", "figure %s baseline 必须指向对象" % fig.get("id"))
                return None, None, source, target
            case_nodes = _node_count(target)
            case_orientation = _orientation(target)
            if case_nodes is not None:
                if nodes is not None and nodes != case_nodes:
                    self.error("baseline_node_conflict", "figure %s 声明节点数与 case 不一致" % fig.get("id"))
                nodes = case_nodes
            if case_orientation is not None:
                if orientation is not None and orientation != case_orientation:
                    self.error("baseline_orientation_conflict", "figure %s 声明朝向与 case 不一致" % fig.get("id"))
                orientation = case_orientation
        if not isinstance(nodes, int) or isinstance(nodes, bool) or nodes < 0:
            self.error("baseline_nodes", "figure %s 缺少可复核的非负 baseline 节点数" % fig.get("id"))
        if not isinstance(orientation, str) or not orientation.strip():
            self.error("baseline_orientation", "figure %s 缺少 baseline orientation" % fig.get("id"))
        if not source:
            self.error("baseline_evidence", "figure %s baseline 需要 case_pointer、source_svg 或 evidence 定位" % fig.get("id"))
        return nodes, orientation, source, target

    def role_reference(self, style, kind, role, location):
        """Resolve a declared palette/font role; unknown references are hard errors."""
        if not role or not isinstance(style, dict):
            return None
        section = "palette" if kind == "palette" else "font"
        roles = style.get(section, {}).get("roles", {}) if isinstance(style.get(section), dict) else {}
        if not isinstance(roles, dict) or role not in roles:
            self.error("semantic_role_unknown", "%s 引用了不存在的 style.%s.roles.%s" % (location, section, role))
            return None
        return roles[role]

    def style_and_map(self):
        style_path = self.file(self.result.get("style_config"), self.output_dir, "style_config_missing", True)
        map_path = self.file(self.result.get("asset_map"), self.output_dir, "asset_map_missing", True)
        style, mapping, entries = None, None, []
        if style_path:
            try:
                style = _json(style_path)
            except (OSError, ValueError) as exc:
                self.error("style_config_json", "style config 不是有效 JSON: %s" % exc)
            if isinstance(style, dict):
                issues = style_issues(style)
                for issue in issues:
                    self.error("style_config_invalid", issue)
                self.report["style_config"] = {"path": style_path, "style_id": style.get("style_id")}
            else:
                self.error("style_config_invalid", "style config 顶层必须是对象")
        if map_path:
            try:
                mapping = _json(map_path)
                entries = _mapping_entries(mapping)
                if not entries:
                    self.error("asset_map_empty", "asset mapping 为空或结构无法识别")
            except (OSError, ValueError) as exc:
                self.error("asset_map_json", "asset mapping 无效: %s" % exc)
            self.report["asset_map"] = {"path": map_path, "entries": []}
            if isinstance(mapping, dict) and mapping.get("style_config") and style_path:
                linked = _resolve(mapping["style_config"], os.path.dirname(map_path))
                if os.path.normcase(linked) != os.path.normcase(style_path):
                    self.error("asset_map_style_link", "asset mapping 的 style_config 未指向交付的 style config")
        style_roles = _style_roles(style.get("asset_map")) if isinstance(style, dict) else {}
        for obj, roles in style_roles.items():
            for kind, role in roles.items():
                self.role_reference(style, kind, role, "style.asset_map.%s.roles" % obj)
        seen = set()
        for index, entry in enumerate(entries):
            obj, asset = entry.get("object"), entry.get("asset")
            location = "asset_map.mapping[%d]" % index
            if not obj or obj in seen:
                self.error("asset_map_object", "%s object 为空或重复" % location)
                continue
            seen.add(obj)
            canonical = self.asset_ref(asset, os.path.dirname(map_path), "asset_reference") if map_path else None
            stages = _stages(entry.get("stages"))
            if not stages:
                self.error("asset_map_stages", "对象 %s 缺少 asset-to-stage 映射" % obj)
            declared_roles, role_issues = _role_bindings(entry.get("roles"), location + ".roles")
            for issue in role_issues:
                self.error("semantic_role_invalid", issue)
            for kind, role in declared_roles.items():
                self.role_reference(style, kind, role, location + ".roles")
            configured_roles = style_roles.get(obj, {})
            for kind, role in declared_roles.items():
                if kind in configured_roles and configured_roles[kind] != role:
                    self.error("style_role_conflict", "%s.%s=%s 与 style.asset_map.%s.roles.%s=%s 不一致" %
                               (location + ".roles", kind, role, obj, kind, configured_roles[kind]))
            roles = dict(configured_roles)
            roles.update(declared_roles)
            exceptions = {}
            raw_exceptions = entry.get("exceptions")
            if raw_exceptions is not None and not isinstance(raw_exceptions, list):
                self.error("asset_map_exception_invalid", "%s.exceptions 必须是数组" % location)
                raw_exceptions = []
            for exception_index, raw in enumerate(raw_exceptions or []):
                exception_location = "%s.exceptions[%d]" % (location, exception_index)
                if not isinstance(raw, dict):
                    self.error("asset_map_exception_invalid", "%s 必须是对象" % exception_location)
                    continue
                unknown = sorted(set(raw) - {"stage", "asset", "roles", "reason"})
                stage = raw.get("stage")
                if unknown or not isinstance(stage, str) or not stage or not isinstance(raw.get("reason"), str) or not raw.get("reason").strip():
                    self.error("asset_map_exception_invalid",
                               "%s 只允许 stage/asset/roles/reason，且 stage 与非空 reason 必填" % exception_location)
                    continue
                if stage not in stages:
                    self.error("asset_map_exception_invalid", "%s.stage=%s 不在对象 %s 的 stages 中" %
                               (exception_location, stage, obj))
                    continue
                if stage in exceptions:
                    self.error("asset_map_exception_invalid", "%s 与前一 exception 重复定义 stage=%s" %
                               (exception_location, stage))
                    continue
                if "asset" not in raw and "roles" not in raw:
                    self.error("asset_map_exception_invalid", "%s 必须至少覆盖 asset 或 roles" % exception_location)
                    continue
                exception_asset = raw.get("asset")
                exception_canonical = None
                if "asset" in raw:
                    exception_canonical = self.asset_ref(exception_asset, os.path.dirname(map_path), "asset_exception_reference")
                exception_roles, issues = _role_bindings(raw.get("roles"), exception_location + ".roles")
                for issue in issues:
                    self.error("semantic_role_invalid", issue)
                if "asset" not in raw and not exception_roles:
                    self.error("asset_map_exception_invalid", "%s.roles 必须至少覆盖一个有效 role" % exception_location)
                for kind, role in exception_roles.items():
                    self.role_reference(style, kind, role, exception_location + ".roles")
                exceptions[stage] = {"asset": exception_asset, "canonical_asset": exception_canonical,
                                     "roles": exception_roles, "reason": raw["reason"]}
            record = {"object": obj, "asset": asset, "canonical_asset": canonical, "stages": stages,
                      "roles": roles, "exceptions": exceptions}
            if self.report.get("asset_map"):
                self.report["asset_map"]["entries"].append(record)
        if style and map_path:
            style_assets = _style_assets(style.get("asset_map"), os.path.dirname(style_path))
            for record in self.report.get("asset_map", {}).get("entries", []):
                obj = record["object"]
                if obj not in style_assets:
                    self.error("style_asset_missing", "style.asset_map 缺少对象 %s" % obj)
                elif record["canonical_asset"] and style_assets[obj] != record["canonical_asset"]:
                    self.error("style_asset_conflict", "对象 %s 在 style 与 asset mapping 中指向不同素材" % obj)
        return style, self.report.get("asset_map", {}).get("entries", [])

    def figures(self, style, mappings):
        figures = self.result.get("figures")
        if not isinstance(figures, list) or not figures:
            self.error("figures_missing", "figures 必须是非空数组")
            return
        style_id = style.get("style_id") if isinstance(style, dict) else None
        seen = set()
        svg_cache = {}
        for index, fig in enumerate(figures):
            if not isinstance(fig, dict):
                self.error("figure_invalid", "figures[%d] 不是对象" % index)
                continue
            fid = fig.get("id") or fig.get("figure_id")
            if not fid or fid in seen:
                self.error("figure_id", "figures[%d] id 为空或重复" % index)
                continue
            seen.add(fid)
            info = {"id": fid}
            self.report["figures"].append(info)
            svg_path = self.file(fig.get("svg"), self.output_dir, "svg_missing", True)
            png_path = self.file(fig.get("png"), self.output_dir, "png_missing", True)
            svg = None
            if svg_path:
                try:
                    svg = parse_svg(svg_path)
                    info["svg"] = {"path": svg_path, "parseable": True, "editable": True}
                except ValueError as exc:
                    self.error("svg_invalid", "%s: %s" % (fid, exc))
                    info["svg"] = {"path": svg_path, "parseable": False}
            if png_path:
                try:
                    info["png"] = dict(parse_png(png_path), path=png_path, parseable=True)
                except ValueError as exc:
                    self.error("png_invalid", "%s: %s" % (fid, exc))
                    info["png"] = {"path": png_path, "parseable": False}
            baseline_nodes, baseline_orientation, source, target = self.baseline(fig)
            info["baseline"] = {"nodes": baseline_nodes, "orientation": baseline_orientation, "source": source}
            if svg:
                svg_cache[fid] = (svg_path, svg)
                actual = svg["node_count"]
                info["actual"] = {"nodes": actual, "orientation": svg["orientation"], "object_counts": svg["object_counts"]}
                if not svg["node_ids"]:
                    self.error("node_markers_missing", "%s SVG 必须用唯一 data-node-id 标记每个科学节点" % fid)
                if svg["figure_id"] != fid:
                    self.error("figure_binding", "%s SVG data-figure-id 与 result id 不一致" % fid)
                if style_id and svg["style_id"] != style_id:
                    self.error("style_binding", "%s SVG data-style-id 与 style config 不一致" % fid)
                if baseline_nodes is not None and actual != baseline_nodes:
                    self.error("node_count_mismatch", "%s 节点数 baseline=%s actual=%s" % (fid, baseline_nodes, actual))
                if fig.get("nodes") is not None and fig.get("nodes") != actual:
                    self.error("declared_node_mismatch", "%s result nodes 与 SVG data-node-id 数不一致" % fid)
                if not svg["orientation"]:
                    self.error("orientation_marker_missing", "%s SVG 缺少 data-orientation" % fid)
                elif baseline_orientation and svg["orientation"] != baseline_orientation:
                    self.error("orientation_mismatch", "%s 朝向 baseline=%s actual=%s" % (fid, baseline_orientation, svg["orientation"]))
                if fig.get("orientation") is not None and fig.get("orientation") != svg["orientation"]:
                    self.error("declared_orientation_mismatch", "%s result orientation 与 SVG 不一致" % fid)
                self._hrefs(fid, svg_path, svg)
                expected_objects = _object_counts(target) if isinstance(target, dict) else {}
                for obj, expected in expected_objects.items():
                    if svg["object_counts"].get(obj, 0) != expected:
                        self.error("case_object_count", "%s 对象 %s 数量 expected=%s actual=%s" % (fid, obj, expected, svg["object_counts"].get(obj, 0)))
            review = fig.get("visual_review")
            if not isinstance(review, dict):
                self.error("visual_review_missing", "%s 缺少独立 visual_review；机器检查不能替代视觉判断" % fid)
            else:
                for flag in VISUAL_FLAGS:
                    if review.get(flag) is not True:
                        self.error("visual_review_failed", "%s visual_review.%s 必须为 true" % (fid, flag))
                info["visual_review"] = copy.deepcopy(review)
        for entry in mappings:
            obj = entry["object"]
            for fid, expected in entry["stages"].items():
                match = next((item for item in self.report["figures"] if item["id"] == fid), None)
                if match is None:
                    self.error("unknown_stage", "对象 %s 引用了不存在的 stage %s" % (obj, fid))
                    continue
                actual_info = match.get("actual")
                if not actual_info:
                    continue
                actual = actual_info["object_counts"].get(obj, 0)
                if expected is not None and actual != expected:
                    self.error("asset_count_mismatch", "%s/%s 素材数量 expected=%s actual=%s" % (fid, obj, expected, actual))
                elif expected is None and actual < 1:
                    self.error("asset_not_used", "%s/%s 已映射但 SVG 无 data-object 使用证据" % (fid, obj))
                if fid in svg_cache:
                    svg_path, svg = svg_cache[fid]
                    exception = entry.get("exceptions", {}).get(fid, {})
                    expected_asset = exception.get("canonical_asset") or entry["canonical_asset"]
                    expected_roles = dict(entry.get("roles", {}))
                    expected_roles.update(exception.get("roles", {}))
                    usages = [item for item in svg["object_styles"] if item["object"] == obj]
                    actual_assets = set()
                    for occurrence, usage in enumerate(usages):
                        used_asset = usage["asset"]
                        location = "%s/%s[%d]" % (fid, obj, occurrence)
                        if not used_asset:
                            self.error("asset_usage_unbound", "%s 缺少 data-asset" % location)
                        else:
                            used = self.asset_ref(used_asset, os.path.dirname(svg_path), "asset_usage_reference")
                            if used:
                                actual_assets.add(used)
                                if expected_asset and used != expected_asset:
                                    self.error("asset_usage_mismatch",
                                               "%s 实际 data-asset=%s 与该 stage 的 mapping/exception 期望 %s 不一致" %
                                               (location, used_asset, exception.get("asset") or entry["asset"]))
                    if len(actual_assets) > 1:
                        self.error("asset_stage_conflict", "%s/%s 同一 stage 内出现多个 data-asset: %s" %
                                   (fid, obj, sorted(actual_assets)))
                    self._object_style(fid, obj, svg_path, style, usages, expected_roles)
        self._cross_figure_roles(mappings, svg_cache)

    def _cross_figure_roles(self, mappings, svg_cache):
        """If SVGs opt into roles without a default binding, still detect cross-stage drift."""
        for entry in mappings:
            obj = entry["object"]
            for kind in ("palette", "font"):
                if entry.get("roles", {}).get(kind):
                    continue  # the explicit default/exception path already checks every occurrence
                observations = []
                for fid in entry["stages"]:
                    exception_roles = entry.get("exceptions", {}).get(fid, {}).get("roles", {})
                    if kind in exception_roles or fid not in svg_cache:
                        continue
                    svg_path, svg = svg_cache[fid]
                    for occurrence, usage in enumerate(item for item in svg["object_styles"] if item["object"] == obj):
                        role = usage[kind + "_role"]
                        if role:
                            observations.append((fid, occurrence, role, svg_path))
                if len({item[0] for item in observations}) > 1 and len({item[2] for item in observations}) > 1:
                    detail = "; ".join("%s/%s[%d]=%s (%s)" % (fid, obj, occurrence, role, svg_path)
                                       for fid, occurrence, role, svg_path in observations)
                    self.error("cross_figure_role_conflict",
                               "对象 %s 的 data-%s-role 跨 stage 不一致且未声明默认/exception: %s" %
                               (obj, kind, detail))

    def _object_style(self, fid, obj, svg_path, style, usages, expected_roles):
        """Validate opted-in semantic roles and their concrete SVG values."""
        observed = {"palette": set(), "font": set()}
        for occurrence, usage in enumerate(usages):
            location = "%s/%s[%d] (%s)" % (fid, obj, occurrence, svg_path)
            for kind in ("palette", "font"):
                actual_role = usage[kind + "_role"]
                expected_role = expected_roles.get(kind)
                if actual_role:
                    observed[kind].add(actual_role)
                if expected_role and not actual_role:
                    self.error("semantic_role_missing", "%s 缺少 data-%s-role=%s" % (location, kind, expected_role))
                elif expected_role and actual_role != expected_role:
                    self.error("semantic_role_mismatch", "%s data-%s-role=%s，mapping/exception 期望 %s" %
                               (location, kind, actual_role, expected_role))
                role = actual_role or expected_role
                definition = self.role_reference(style, kind, role, location) if role else None
                if definition is None:
                    continue
                if kind == "palette":
                    actual_fill = usage["fill"]
                    if not isinstance(actual_fill, str) or actual_fill.upper() != str(definition).upper():
                        self.error("palette_role_value_mismatch", "%s role=%s 要求 fill=%s，实际 fill=%r" %
                                   (location, role, definition, actual_fill))
                elif isinstance(definition, dict):
                    expected_family = definition.get("family")
                    expected_size = definition.get("size_pt")
                    actual_size = _font_size_pt(usage["font_size"])
                    if usage["font_family"] != expected_family or actual_size != expected_size:
                        self.error("font_role_value_mismatch",
                                   "%s role=%s 要求 font-family=%s/font-size=%spt，实际 %r/%r" %
                                   (location, role, expected_family, expected_size,
                                    usage["font_family"], usage["font_size"]))
        for kind, values in observed.items():
            if len(values) > 1:
                self.error("semantic_role_stage_conflict", "%s/%s 同一 stage 的 data-%s-role 冲突: %s" %
                           (fid, obj, kind, sorted(values)))

    def _hrefs(self, fid, svg_path, svg):
        for href in svg["hrefs"]:
            if href.startswith(("data:", "http://", "https://")):
                continue
            filename, sep, fragment = href.partition("#")
            path = svg_path if not filename else _resolve(filename, os.path.dirname(svg_path))
            if not os.path.isfile(path):
                self.error("svg_href_missing", "%s SVG href 不存在: %s" % (fid, href))
                continue
            if fragment:
                try:
                    root = ET.parse(path).getroot()
                    ids = {el.attrib.get("id") for el in root.iter()}
                    if fragment not in ids:
                        self.error("svg_href_fragment", "%s SVG href fragment 不存在: %s" % (fid, href))
                except (ET.ParseError, OSError) as exc:
                    self.error("svg_href_invalid", "%s SVG href 不可解析: %s (%s)" % (fid, href, exc))

    def contract(self):
        contract = self.case.get("output_contract") if isinstance(self.case, dict) else None
        if not isinstance(contract, (dict, list)) or not contract:
            self.error("output_contract_missing", "case.output_contract 缺失或为空")
            return
        required, types, artifacts, recognized = _contract_spec(contract)
        if not recognized:
            self.error("output_contract_unrecognized", "无法识别 output_contract；支持 required/required_fields/properties/fields/required_artifacts")
        missing = []
        for name in required:
            found, value = _field(self.result, name)
            if not found or value is None or (isinstance(value, str) and not value.strip()):
                missing.append(name)
                self.error("required_field_missing", "output_contract 必填字段缺失: %s" % name)
            elif name in types and not _type_matches(value, types[name]):
                self.error("required_field_type", "字段 %s 应为 %s" % (name, types[name]))
        artifact_info = []
        for item in artifacts:
            name = _path(item) if isinstance(item, dict) else item
            if not isinstance(name, str) or not name:
                self.error("required_artifact_invalid", "required_artifacts 含无效路径")
                continue
            if os.path.isabs(name) or not _inside(_resolve(name, self.output_dir), self.output_dir):
                self.error("required_artifact_outside", "required artifact 必须相对 output: %s" % name)
                continue
            path = _resolve(name, self.output_dir)
            found = os.path.isfile(path) and os.path.getsize(path) > 0
            if not found:
                self.error("required_artifact_missing", "必需 artifact 不存在或为空: %s" % name)
            artifact_info.append({"path": name, "exists": found})
        self.report["output_contract"] = {"required": required, "missing": missing, "required_artifacts": artifact_info}

    def run(self, require_success=True):
        if not isinstance(self.case, dict) or not self.case.get("case_id"):
            self.error("case_id_missing", "case.json 缺少 case_id")
        if not isinstance(self.result, dict):
            self.error("result_invalid", "result 必须是 JSON 对象")
            return self.report
        if self.result.get("case_id") != self.case.get("case_id"):
            self.error("case_id_mismatch", "result.case_id 必须原样等于 case.case_id")
        style, mappings = self.style_and_map()
        self.figures(style, mappings)
        self.contract()
        if require_success and self.result.get("status") != "success":
            self.error("status_not_success", "完整审计通过时 result.status 必须为 success")
        self.report["ok"] = not self.errors
        self.report["scope"] = "文件/结构/显式证据机器审计；不替代科学内容与视觉质量判断"
        return self.report


def _node_count(value):
    for key in ("node_count", "nodes", "expected_nodes"):
        if key in value:
            item = value[key]
            if isinstance(item, int) and not isinstance(item, bool):
                return item
            if isinstance(item, list):
                return len(item)
            if isinstance(item, dict):
                return _node_count(item)
    return None


def _orientation(value):
    for key in ("orientation", "layout_orientation"):
        if isinstance(value.get(key), str):
            return value[key]
    layout = value.get("layout")
    if isinstance(layout, str):
        return layout
    if isinstance(layout, dict):
        return _orientation(layout)
    return None


def _object_counts(value):
    for key in ("object_counts", "asset_counts", "specified_objects"):
        raw = value.get(key)
        if isinstance(raw, dict):
            answer = {}
            for obj, count in raw.items():
                if isinstance(count, dict):
                    count = count.get("count", count.get("expected_count"))
                if isinstance(count, int) and not isinstance(count, bool) and count >= 0:
                    answer[obj] = count
            if len(answer) == len(raw):
                return answer
    return {}


def style_issues(style):
    """Validate the canonical style schema, including optional semantic roles."""
    issues = []
    for key in ("style_id", "source"):
        if not isinstance(style.get(key), str) or not style.get(key).strip():
            issues.append("style.%s 缺失" % key)
    palette = style.get("palette")
    if not isinstance(palette, dict) or not isinstance(palette.get("series"), list) or not palette.get("series"):
        issues.append("style.palette.series 为空或不是数组")
    else:
        for color in list(palette["series"]) + [palette.get("background"), palette.get("text")]:
            if color is not None and not HEX_RE.match(str(color)):
                issues.append("非 6 位 hex 颜色: %s" % color)
        palette_roles = palette.get("roles")
        if palette_roles is not None:
            if not isinstance(palette_roles, dict) or not palette_roles:
                issues.append("style.palette.roles 若提供则必须是非空对象")
            else:
                for role, color in palette_roles.items():
                    if not isinstance(role, str) or not role or not isinstance(color, str) or not HEX_RE.match(color):
                        issues.append("style.palette.roles.%s 必须是非空 role 名对应 6 位 hex，实际 %r" % (role, color))
    font = style.get("font")
    if not isinstance(font, dict) or not font.get("family"):
        issues.append("style.font.family 缺失")
    elif any(not isinstance(font.get(key), (int, float)) or isinstance(font.get(key), bool) or font.get(key) <= 0
             for key in ("title_pt", "label_pt", "tick_pt")):
        issues.append("style.font 字号必须为正数")
    if isinstance(font, dict) and font.get("roles") is not None:
        font_roles = font.get("roles")
        if not isinstance(font_roles, dict) or not font_roles:
            issues.append("style.font.roles 若提供则必须是非空对象")
        else:
            for role, definition in font_roles.items():
                if (not isinstance(role, str) or not role or not isinstance(definition, dict) or
                        set(definition) != {"family", "size_pt"} or
                        not isinstance(definition.get("family"), str) or not definition.get("family").strip() or
                        not isinstance(definition.get("size_pt"), (int, float)) or
                        isinstance(definition.get("size_pt"), bool) or definition.get("size_pt") <= 0):
                    issues.append("style.font.roles.%s 必须只含非空 family 与正数 size_pt" % role)
    if not style.get("rules"):
        issues.append("style.rules 为空")
    if style.get("asset_map") in (None, {}, []):
        issues.append("style.asset_map 为空")
    else:
        raw_asset_map = style.get("asset_map")
        if isinstance(raw_asset_map, dict) and all(isinstance(value, (str, dict)) for value in raw_asset_map.values()):
            style_entries = [dict(value, object=key) if isinstance(value, dict) else {"object": key, "asset": value}
                             for key, value in raw_asset_map.items()]
        else:
            style_entries = _mapping_entries(raw_asset_map)
        for entry in style_entries:
            _, role_issues = _role_bindings(entry.get("roles"), "style.asset_map.%s.roles" % entry.get("object"))
            issues.extend(role_issues)
    return issues


def _role_bindings(raw, location):
    """Return canonical role bindings without inferring aliases or undeclared roles."""
    if raw is None:
        return {}, []
    if not isinstance(raw, dict):
        return {}, ["%s 必须是对象，键仅可为 palette/font" % location]
    issues, roles = [], {}
    for kind, role in raw.items():
        if kind not in ("palette", "font") or not isinstance(role, str) or not role.strip():
            issues.append("%s.%s 必须是 palette/font 下的非空 role 名" % (location, kind))
        else:
            roles[kind] = role
    return roles, issues


def _style_roles(raw):
    if isinstance(raw, dict) and raw and all(isinstance(value, (str, dict)) for value in raw.values()):
        entries = [dict(value, object=key) if isinstance(value, dict) else {"object": key, "asset": value}
                   for key, value in raw.items()]
    else:
        entries = _mapping_entries(raw)
    return {entry["object"]: _role_bindings(entry.get("roles"), "style.asset_map")[0]
            for entry in entries if entry.get("object")}


def _font_size_pt(value):
    if not isinstance(value, str):
        return None
    match = re.match(r"^\s*(\d+(?:\.\d+)?)pt\s*$", value)
    return float(match.group(1)) if match else None


def _mapping_entries(mapping):
    raw = mapping
    if isinstance(mapping, dict):
        raw = mapping.get("mapping", mapping.get("mappings", mapping.get("asset_map")))
    if isinstance(raw, dict):
        raw = [dict(value, object=key) if isinstance(value, dict) else {"object": key, "asset": value}
               for key, value in raw.items()]
    if not isinstance(raw, list):
        return []
    answer = []
    for item in raw:
        if isinstance(item, dict):
            answer.append({"object": item.get("object", item.get("object_id", item.get("name"))),
                           "asset": item.get("asset", item.get("path", item.get("ref"))),
                           "stages": item.get("stages"),
                           "roles": item.get("roles"),
                           "exceptions": item.get("exceptions")})
    return answer


def _stages(raw):
    if isinstance(raw, list):
        return {str(item): None for item in raw} if raw else {}
    if not isinstance(raw, dict) or not raw:
        return {}
    answer = {}
    for stage, count in raw.items():
        if isinstance(count, dict):
            count = count.get("count", count.get("expected_count"))
        if count is None or (isinstance(count, int) and not isinstance(count, bool) and count >= 0):
            answer[str(stage)] = count
    return answer


def _style_assets(raw, base):
    if isinstance(raw, dict) and raw and all(isinstance(value, (str, dict)) for value in raw.values()):
        entries = [{"object": key, "asset": value if isinstance(value, str) else _path(value) or value.get("asset")}
                   for key, value in raw.items()]
    else:
        entries = _mapping_entries(raw)
    answer = {}
    for entry in entries:
        ref = entry.get("asset")
        if entry.get("object") and isinstance(ref, str):
            filename, sep, fragment = ref.partition("#")
            answer[entry["object"]] = os.path.normcase(_resolve(filename, base)) + (sep + fragment if sep else "")
    return answer


def _contract_spec(contract):
    if isinstance(contract, list):
        return [str(x) for x in contract], {}, [], True
    required, types, artifacts, recognized = [], {}, [], False
    for key in ("required", "required_fields", "mandatory_fields", "required_outputs"):
        if isinstance(contract.get(key), list):
            recognized = True
            for item in contract[key]:
                if isinstance(item, str):
                    required.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    required.append(item["name"])
                    if item.get("type"):
                        types[item["name"]] = item["type"]
    properties = contract.get("properties")
    if isinstance(properties, dict):
        recognized = True
        for name, spec in properties.items():
            if isinstance(spec, dict) and spec.get("type"):
                types[name] = spec["type"]
    fields = contract.get("fields")
    if isinstance(fields, list):
        recognized = True
        required.extend(item for item in fields if isinstance(item, str))
    elif isinstance(fields, dict):
        recognized = True
        for name, spec in fields.items():
            if isinstance(spec, str):
                required.append(name)
                types[name] = spec
            elif isinstance(spec, dict):
                if spec.get("required", True):
                    required.append(name)
                if spec.get("type"):
                    types[name] = spec["type"]
    for key in ("required_artifacts", "artifacts"):
        if isinstance(contract.get(key), list):
            recognized = True
            artifacts.extend(contract[key])
    reserved = {"required", "required_fields", "mandatory_fields", "required_outputs", "properties", "fields",
                "required_artifacts", "artifacts", "description", "version", "$schema", "additionalProperties"}
    direct = [(key, value) for key, value in contract.items() if key not in reserved]
    for name, spec in direct:
        if isinstance(spec, str):
            recognized = True
            required.append(name)
            types[name] = spec
        elif isinstance(spec, dict) and ("type" in spec or "required" in spec):
            recognized = True
            if spec.get("required", True):
                required.append(name)
            if spec.get("type"):
                types[name] = spec["type"]
    return list(dict.fromkeys(required)), types, artifacts, recognized


def _field(result, dotted):
    current = result
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return False, None
        current = current[part]
    return True, current


def _type_matches(value, expected):
    expected = str(expected).lower()
    return {
        "string": lambda: isinstance(value, str), "str": lambda: isinstance(value, str),
        "object": lambda: isinstance(value, dict), "dict": lambda: isinstance(value, dict),
        "array": lambda: isinstance(value, list), "list": lambda: isinstance(value, list),
        "boolean": lambda: isinstance(value, bool), "bool": lambda: isinstance(value, bool),
        "integer": lambda: isinstance(value, int) and not isinstance(value, bool),
        "number": lambda: isinstance(value, (int, float)) and not isinstance(value, bool),
    }.get(expected, lambda: True)()


def audit_delivery(case, result, output_dir, require_success=True):
    return Audit(case, result, output_dir).run(require_success=require_success)


def _enrich(result, report):
    by_id = {item["id"]: item for item in report.get("figures", [])}
    for fig in result.get("figures", []):
        if not isinstance(fig, dict):
            continue
        info = by_id.get(fig.get("id") or fig.get("figure_id"))
        if info and info.get("actual"):
            fig["nodes"] = info["actual"]["nodes"]
            fig["orientation"] = info["actual"]["orientation"]
            fig["baseline_nodes"] = info["baseline"]["nodes"]
            fig["baseline_orientation"] = info["baseline"]["orientation"]
            fig["node_count_evidence"] = info["baseline"]["source"]
            fig["orientation_evidence"] = info["baseline"]["source"]
    result["consistency"] = dict(result.get("consistency") or {}, machine_checked=True,
                                 machine_passed=report["ok"], visual_review="see figures[].visual_review")


def execute(case_path, manifest_path, output_dir, result_path=None, audit_path=None):
    """Always finalize result.json and contract_audit.json, including on failure."""
    output_dir = os.path.abspath(output_dir)
    os.makedirs(output_dir, exist_ok=True)
    result_path = result_path or os.path.join(output_dir, "result.json")
    audit_path = audit_path or os.path.join(output_dir, "contract_audit.json")
    case, result, fatal = {}, {}, None
    try:
        case = _json(case_path)
    except (OSError, ValueError) as exc:
        fatal = "case 读取失败: %s" % exc
    try:
        draft = _json(manifest_path)
        if not isinstance(draft, dict):
            raise ValueError("delivery manifest 顶层必须是对象")
        result = copy.deepcopy(draft.get("result", draft))
    except (OSError, ValueError) as exc:
        fatal = (fatal + "; " if fatal else "") + "manifest 读取失败: %s" % exc
    result.setdefault("case_id", case.get("case_id"))
    result["status"] = "partial"
    _atomic_json(result_path, result)  # early finalization guard
    if fatal:
        report = {"ok": False, "case_id": case.get("case_id"), "errors": [{"code": "input_error", "message": fatal}],
                  "warnings": [], "figures": []}
    else:
        try:
            report = audit_delivery(case, result, output_dir, require_success=False)
            _enrich(result, report)
        except Exception as exc:  # finalizer must not leave a success-looking/incomplete result
            report = {"ok": False, "case_id": case.get("case_id"),
                      "errors": [{"code": "audit_exception", "message": "%s: %s" % (type(exc).__name__, exc)}],
                      "warnings": [], "figures": []}
    if report["ok"]:
        result["status"] = "success"
        result.pop("status_reason", None)
    else:
        result["status"] = "partial"
        result["status_reason"] = "; ".join(item["message"] for item in report["errors"])
    result["contract_audit"] = os.path.abspath(audit_path)
    report["result_path"] = os.path.abspath(result_path)
    _atomic_json(audit_path, report)
    _atomic_json(result_path, result)
    return report
