#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""学术 PPT 模板适配的确定性助手。

只有 ``finalize`` 会写最终 result.json；诊断命令只写 stdout（或显式指定的报告）。
PPTX 读写需要 python-pptx；本脚本不会自动安装依赖，Agent 可按环境安装后重试。
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile
import zlib


STATUSES = {"success", "partial", "unable_to_judge", "refused"}
CONTRACT_PATH_KEYS = {
    "path", "file", "pptx", "pdf", "png", "png_dir", "deck", "export",
    "template_map", "deviations", "report", "verification", "directory",
}
CONTRACT_META_KEYS = {
    "description", "title", "type", "required", "properties", "items",
    "required_files", "required_fields", "required_artifacts", "artifacts",
    "files", "outputs", "fields", "layout", "role", "status", "case_id",
}
# 1 pt = 12700 EMU。只允许舍入/渲染级细小越界，负尺寸从不豁免。
SHAPE_BOUNDS_TOLERANCE_EMU = 12700
PICTURE_ASPECT_REL_TOLERANCE = 0.01
TABLE_GEOMETRY_TOLERANCE_EMU = 2
CONTENT_OVERLAP_TOLERANCE_EMU = SHAPE_BOUNDS_TOLERANCE_EMU


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _emit(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


def _load_json(path):
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temporary, path)
    return str(path)


def _norm_text(value):
    return " ".join(str(value or "").split())


def _as_text(value):
    if value is None:
        return ""
    if isinstance(value, list):
        return "\n".join(_as_text(item) for item in value if _as_text(item) != "")
    if isinstance(value, dict):
        for key in ("text", "content", "paragraphs"):
            if key in value:
                return _as_text(value[key])
    return str(value)


def font_scale(text, width_cm, base_pt=20, min_pt=12, chars_per_cm=2.2):
    """按容器宽度与文本长度计算可读字号，不低于 min_pt。"""
    values = (width_cm, base_pt, min_pt, chars_per_cm)
    if any(not math.isfinite(float(value)) or float(value) <= 0 for value in values):
        raise ValueError("width_cm、base_pt、min_pt、chars_per_cm 必须为正有限数")
    if min_pt > base_pt:
        raise ValueError("min_pt 不能大于 base_pt")
    n = len(text)
    fit_pt = base_pt * (width_cm * chars_per_cm / max(n, 1))
    fit_pt = max(min_pt, min(base_pt, fit_pt))
    overflow = n > width_cm * chars_per_cm
    return {
        "text_len": n, "width_cm": width_cm, "base_pt": base_pt,
        "min_pt": min_pt, "recommended_pt": round(fit_pt, 1),
        "overflow": overflow, "note": "换行/精简建议" if overflow else "单行可容纳",
    }


def fit_figure(img_w, img_h, box_w, box_h, unit="cm", mode="contain"):
    """计算等比 contain/fill；fill 的 crop 为原图四边裁切比例。"""
    if mode not in {"contain", "fill"}:
        raise ValueError("mode 必须是 contain 或 fill")
    values = [float(value) for value in (img_w, img_h, box_w, box_h)]
    if any(not math.isfinite(value) or value <= 0 for value in values):
        raise ValueError("图片与容器宽高必须为正有限数")
    img_w, img_h, box_w, box_h = values
    horizontal = box_w / img_w
    vertical = box_h / img_h
    scale = min(horizontal, vertical) if mode == "contain" else max(horizontal, vertical)
    new_w, new_h = img_w * scale, img_h * scale
    crop = {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}
    padding = {
        "left": max(0.0, (box_w - new_w) / 2),
        "right": max(0.0, (box_w - new_w) / 2),
        "top": max(0.0, (box_h - new_h) / 2),
        "bottom": max(0.0, (box_h - new_h) / 2),
    }
    if mode == "fill":
        padding = {key: 0.0 for key in padding}
        if new_w > box_w:
            each = (img_w - box_w / scale) / img_w / 2
            crop["left"] = crop["right"] = each
        if new_h > box_h:
            each = (img_h - box_h / scale) / img_h / 2
            crop["top"] = crop["bottom"] = each
    offset = {"x": padding["left"], "y": padding["top"]}
    rounded_crop = {key: round(value, 8) for key, value in crop.items()}
    return {
        "mode": mode,
        "unit": unit,
        "scale": round(scale, 8),
        "new_size": (round(new_w, 6), round(new_h, 6)),
        "box": (box_w, box_h),
        "aspect_kept": True,
        "crop_needed": mode == "fill" and any(value > 1e-12 for value in crop.values()),
        "crop": rounded_crop,
        "offset": {key: round(value, 6) for key, value in offset.items()},
        "padding": {key: round(value, 6) for key, value in padding.items()},
        "letterbox": mode == "contain" and any(value > 1e-12 for value in padding.values()),
    }


def check_consistency(pages):
    """在同一 (layout, role) 组内核对；空页、缺字段和非正字号均失败。"""
    required = ("page", "layout", "role", "footer", "page_number", "title_pos", "title_pt", "body_pt")
    problems = []
    if not isinstance(pages, list) or not pages:
        return {"consistent": False, "problems": ["pages 必须是非空数组"], "groups": {}}
    groups = {}
    seen_pages = set()
    for index, page in enumerate(pages):
        if not isinstance(page, dict):
            problems.append(f"pages[{index}] 不是对象")
            continue
        pid = page.get("page", f"index:{index}")
        missing = [key for key in required if key not in page or page[key] is None or page[key] == ""]
        if missing:
            problems.append(f"page {pid} 缺字段: {', '.join(missing)}")
            continue
        if pid in seen_pages:
            problems.append(f"page {pid} 重复")
        seen_pages.add(pid)
        for key in ("title_pt", "body_pt"):
            value = page[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                problems.append(f"page {pid} 的 {key} 必须为正有限数")
        for key in ("footer", "page_number"):
            if not isinstance(page[key], bool):
                problems.append(f"page {pid} 的 {key} 必须为布尔值")
        groups.setdefault((str(page["layout"]), str(page["role"])), []).append(page)
    compared_fields = ("footer", "page_number", "title_pos", "title_pt", "body_pt")
    group_report = {}
    for (layout, role), members in groups.items():
        baseline = members[0]
        group_key = f"{layout}::{role}"
        group_report[group_key] = {
            "pages": [member["page"] for member in members],
            "baseline": {key: baseline[key] for key in compared_fields},
        }
        for page in members[1:]:
            for key in compared_fields:
                if page[key] != baseline[key]:
                    problems.append(
                        f"page {page['page']} 的 {key}={page[key]!r} 与同组基线 "
                        f"page {baseline['page']}={baseline[key]!r} 不一致"
                    )
    return {"consistent": not problems, "problems": problems, "groups": group_report}


def _require_pptx():
    try:
        from pptx import Presentation
        from pptx.util import Cm
    except Exception as exc:
        raise RuntimeError(
            "python-pptx 不可用；脚本不自动安装，Agent 可按环境执行 "
            "python -m pip install python-pptx 后重试；当前 PPTX 读写/重开验证未执行"
        ) from exc
    return Presentation, Cm


def _partname(part):
    return str(getattr(part, "partname", ""))


def _geometry(shape):
    result = {}
    for key in ("left", "top", "width", "height"):
        value = getattr(shape, key, None)
        result[key] = int(value) if value is not None else None
        result[key + "_cm"] = round(int(value) / 360000, 4) if value is not None else None
    return result


def _placeholder_type(placeholder):
    value = placeholder.placeholder_format.type
    name = getattr(value, "name", None)
    if name:
        return str(name).upper()
    return str(value).split(" ", 1)[0].upper()


def _theme_details(master):
    result = {"partname": None, "fonts": {}, "colors": {}, "limitations": []}
    try:
        theme_part = None
        for rel in master.part.rels.values():
            if str(rel.reltype).endswith("/theme"):
                theme_part = rel.target_part
                break
        if theme_part is None:
            result["limitations"].append("master 没有可读 theme relationship")
            return result
        result["partname"] = _partname(theme_part)
        root = ET.fromstring(theme_part.blob)
        ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
        for scheme in ("majorFont", "minorFont"):
            node = root.find(f".//a:{scheme}", ns)
            if node is None:
                result["limitations"].append(f"theme 缺少 {scheme}")
                continue
            fonts = {}
            for script in ("latin", "ea", "cs"):
                child = node.find(f"a:{script}", ns)
                if child is not None:
                    fonts[script] = child.attrib.get("typeface", "")
            supplemental = {
                child.attrib.get("script", ""): child.attrib.get("typeface", "")
                for child in node.findall("a:font", ns)
            }
            result["fonts"][scheme] = {**fonts, "supplemental": supplemental}
        color_scheme = root.find(".//a:clrScheme", ns)
        if color_scheme is None:
            result["limitations"].append("theme 缺少 clrScheme")
        else:
            for child in list(color_scheme):
                key = child.tag.rsplit("}", 1)[-1]
                color = next(iter(list(child)), None)
                if color is not None:
                    result["colors"][key] = {
                        "kind": color.tag.rsplit("}", 1)[-1],
                        "value": color.attrib.get("val") or color.attrib.get("lastClr") or "",
                    }
    except Exception as exc:
        result["limitations"].append(f"theme 读取受限: {exc}")
    return result


def _layout_record(layout, master):
    placeholders = []
    for placeholder in layout.placeholders:
        placeholders.append({
            "idx": int(placeholder.placeholder_format.idx),
            "type": _placeholder_type(placeholder),
            "name": placeholder.name,
            "geometry": _geometry(placeholder),
        })
    return {
        "layout": layout.name,
        "partname": _partname(layout.part),
        "master_partname": _partname(master.part),
        "placeholders": placeholders,
    }


def _xml_normalized_tuple(element):
    text = " ".join((element.text or "").split())
    return (
        element.tag,
        tuple(sorted(element.attrib.items())),
        text,
        tuple(_xml_normalized_tuple(child) for child in list(element)),
    )


def _part_hashes(blob):
    raw = hashlib.sha256(blob).hexdigest()
    try:
        normalized = hashlib.sha256(repr(_xml_normalized_tuple(ET.fromstring(blob))).encode("utf-8")).hexdigest()
        limitation = None
    except Exception as exc:
        normalized = None
        limitation = f"XML 规范化失败，仅字节 hash 可用: {exc}"
    return raw, normalized, limitation


def _zip_parts(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}


def _compare_template_parts(template_path, deck_path, template_info, deck_info):
    comparison = {"parts_preserved": False, "parts": [], "limitations": []}
    wanted = set()
    for master in template_info.get("masters", []):
        if master.get("partname"):
            wanted.add(master["partname"])
        theme_part = master.get("theme", {}).get("partname")
        if theme_part:
            wanted.add(theme_part)
        for layout in master.get("layouts", []):
            if layout.get("partname"):
                wanted.add(layout["partname"])
    try:
        template_parts = _zip_parts(template_path)
        deck_parts = _zip_parts(deck_path)
    except Exception as exc:
        comparison["limitations"].append(f"part hash 对比失败: {exc}")
        return comparison
    for partname in sorted(wanted):
        zip_name = partname.lstrip("/")
        item = {"partname": partname, "present_in_deck": zip_name in deck_parts}
        if zip_name not in template_parts:
            item["error"] = "模板 zip 中找不到 inspect 报告的 part"
            comparison["limitations"].append(item["error"])
        elif zip_name not in deck_parts:
            item["error"] = "输出 zip 缺少该 part"
        else:
            old_raw, old_norm, old_limit = _part_hashes(template_parts[zip_name])
            new_raw, new_norm, new_limit = _part_hashes(deck_parts[zip_name])
            item.update({
                "template_sha256": old_raw, "deck_sha256": new_raw,
                "template_normalized_sha256": old_norm, "deck_normalized_sha256": new_norm,
                "byte_equal": old_raw == new_raw,
                "normalized_equal": old_norm is not None and old_norm == new_norm,
            })
            item["equal"] = item["byte_equal"] or item["normalized_equal"]
            for limitation in (old_limit, new_limit):
                if limitation:
                    comparison["limitations"].append(f"{partname}: {limitation}")
        comparison["parts"].append(item)
    if not wanted:
        comparison["limitations"].append("没有可对比的 master/layout/theme part")
    comparison["parts_preserved"] = bool(wanted) and all(item.get("equal") for item in comparison["parts"])
    comparison["method"] = "SHA-256 字节对比；XML 可解析时同时比较排序属性/去格式化空白后的规范化 SHA-256"
    return comparison


def inspect_template(path, deck_path=None):
    """读取真实 layout/master/theme，并计算输出 deck 的继承关系与 part 保留情况。"""
    try:
        Presentation, _ = _require_pptx()
        prs = Presentation(str(path))
        masters = []
        for master in prs.slide_masters:
            masters.append({
                "master": getattr(master, "name", ""),
                "partname": _partname(master.part),
                "theme": _theme_details(master),
                "layouts": [_layout_record(layout, master) for layout in master.slide_layouts],
            })
        result = {
            "ok": True, "path": str(path), "slide_width": int(prs.slide_width),
            "slide_height": int(prs.slide_height), "masters": masters,
            "theme_read_scope": "theme1 等 master 关联 theme 的 major/minor 字体与 clrScheme；不推断未写出的字体色",
        }
        if deck_path is None:
            return result
        deck = Presentation(str(deck_path))
        template_layouts = {
            layout["partname"] for master in masters for layout in master["layouts"]
        }
        template_masters = {master["partname"] for master in masters}
        deck_master_parts = {_partname(master.part) for master in deck.slide_masters}
        slides = []
        for number, slide in enumerate(deck.slides, 1):
            layout = slide.slide_layout
            master = layout.slide_master
            layout_part = _partname(layout.part)
            master_part = _partname(master.part)
            layout_in_master = any(item.part == layout.part for item in master.slide_layouts)
            master_in_deck = master_part in deck_master_parts
            from_template = layout_part in template_layouts and master_part in template_masters
            slides.append({
                "page": number, "slide_partname": _partname(slide.part),
                "layout": layout.name, "layout_partname": layout_part,
                "master_partname": master_part,
                "layout_in_master": layout_in_master,
                "master_in_presentation": master_in_deck,
                "from_template": from_template,
                "relation_ok": layout_in_master and master_in_deck and from_template,
            })
        deck_info = {"masters": []}
        comparison = _compare_template_parts(path, deck_path, result, deck_info)
        inheritance_ok = bool(slides) and all(slide["relation_ok"] for slide in slides) and comparison["parts_preserved"]
        result.update({
            "deck": {"path": str(deck_path), "slide_count": len(slides), "slides": slides},
            "template_part_comparison": comparison,
            "inheritance_ok": inheritance_ok,
            "inheritance_basis": "逐页实际 slide→layout→master 关系、layout/master 属于目标模板、master/layout/theme part hash 保留",
        })
        return result
    except Exception as exc:
        return {"ok": False, "path": str(path), "message": str(exc), "inheritance_ok": False}


def _iter_shapes(shapes):
    for shape in shapes:
        if int(getattr(shape, "shape_type", -1)) == 6:  # group
            yield from _iter_shapes(shape.shapes)
        else:
            yield shape


def _shape_text(shape):
    if getattr(shape, "has_text_frame", False):
        return shape.text
    if getattr(shape, "has_table", False):
        return "\n".join(
            "\t".join(cell.text for cell in row.cells)
            for row in shape.table.rows
        )
    return ""


def _is_picture(shape):
    return int(getattr(shape, "shape_type", -1)) == 13


def _table_source_record(shape, slide_width, slide_height):
    """保留真实表格结构；调用者必须提供源页面的真实 EMU 尺寸。"""
    if slide_width is None or slide_height is None:
        raise ValueError("源 slide 尺寸不可读，无法约束表格位置")
    table = shape.table
    rows, columns = len(table.rows), len(table.columns)
    if rows < 1 or columns < 1:
        raise ValueError(f"表格行列数无效: {rows}x{columns}")
    cells = [[table.cell(row, column).text for column in range(columns)] for row in range(rows)]
    return {
        "name": getattr(shape, "name", ""), "rows": rows, "columns": columns,
        "cells": cells, "source_box": _box(shape),
        "source_slide_size": [int(slide_width), int(slide_height)],
    }


def _extract_slide(slide, slide_width=None, slide_height=None):
    title_shape = slide.shapes.title
    title = _shape_text(title_shape) if title_shape is not None else ""
    title_id = getattr(title_shape, "shape_id", None)
    body_parts, images, tables, errors = [], [], [], []
    for shape in _iter_shapes(slide.shapes):
        if getattr(shape, "has_table", False):
            # 表格不再压平进 body；结构和逐单元格文本单独进入 tables。
            try:
                tables.append(_table_source_record(shape, slide_width, slide_height))
            except Exception as exc:
                errors.append(f"表格 {getattr(shape, 'name', '?')} 无法完整读取: {exc}")
        elif getattr(shape, "shape_id", None) != title_id:
            text = _shape_text(shape)
            if text:
                body_parts.append(text)
        if _is_picture(shape):
            try:
                images.append({"name": shape.name, "blob": shape.image.blob, "fit": "contain"})
            except Exception as exc:
                errors.append(f"图片 {getattr(shape, 'name', '?')} 无法读取: {exc}")
    notes = ""
    try:
        frame = slide.notes_slide.notes_text_frame
        if frame is not None:
            notes = frame.text
    except Exception as exc:
        errors.append(f"备注无法读取: {exc}")
    return {
        "title": title, "body": "\n".join(body_parts), "images": images,
        "tables": tables, "notes": notes, "source_layout": slide.slide_layout.name,
        "errors": errors,
    }


def _mapping_pages(mapping):
    pages = mapping.get("pages", []) if isinstance(mapping, dict) else []
    return pages if isinstance(pages, list) else []


def _page_config(mapping, number):
    for item in _mapping_pages(mapping):
        if isinstance(item, dict) and item.get("page") == number:
            return item
    return {}


def _layout_map(mapping):
    if not isinstance(mapping, dict):
        raise ValueError("mapping JSON 必须是对象")
    for key in ("layouts", "role_layouts", "mapping", "roles"):
        value = mapping.get(key)
        if isinstance(value, dict) and value:
            return value
    result = {}
    for key, value in mapping.items():
        if key in {"pages", "outline", "slides"}:
            continue
        if isinstance(value, (str, int)) or (isinstance(value, dict) and "layout" in value):
            result[key] = value
    if not result:
        raise ValueError("mapping 未提供可识别的 role→layout 映射")
    return result


def _role_for_page(page, number, layout_map):
    if page.get("role"):
        return str(page["role"])
    source_layout = str(page.get("source_layout", ""))
    if source_layout in layout_map:
        return source_layout
    lowered = source_layout.lower()
    if "section" in lowered and "section" in layout_map:
        return "section"
    if number == 1 and ("title" in lowered or not lowered):
        for cover_role in ("title", "cover"):
            if cover_role in layout_map:
                return cover_role
    if "title" in lowered:
        for cover_role in ("title", "cover"):
            if cover_role in layout_map:
                return cover_role
    if page.get("images") and not _norm_text(page.get("body")):
        for figure_role in ("figure", "picture"):
            if figure_role in layout_map:
                return figure_role
    return "content"


def _layout_spec(mapping, page, number):
    layout_map = _layout_map(mapping)
    if page.get("layout") is not None:
        return page["layout"], page.get("role") or "explicit"
    for key in (str(number), f"page_{number}"):
        if key in layout_map:
            return layout_map[key], key
    role = _role_for_page(page, number, layout_map)
    for key in (role, page.get("source_layout"), "default", "*"):
        if key is not None and key in layout_map:
            return layout_map[key], role
    raise ValueError(f"第 {number} 页 role={role!r} 没有 layout 映射")


def _select_layout(prs, spec):
    master_filter = None
    if isinstance(spec, dict):
        master_filter = spec.get("master")
        if spec.get("partname"):
            spec = spec["partname"]
        elif spec.get("name") or spec.get("layout"):
            spec = spec.get("name") or spec.get("layout")
        elif spec.get("index") is not None:
            spec = spec["index"]
    layouts = [
        (master, layout) for master in prs.slide_masters for layout in master.slide_layouts
        if master_filter is None or getattr(master, "name", "") == master_filter or _partname(master.part) == master_filter
    ]
    if isinstance(spec, int) and not isinstance(spec, bool):
        ordered = [layout for _, layout in layouts]
        if spec < 0 or spec >= len(ordered):
            raise ValueError(f"显式 layout index 越界: {spec}")
        return ordered[spec]
    text = str(spec)
    exact = [layout for _, layout in layouts if layout.name == text or _partname(layout.part) == text]
    if not exact:
        exact = [layout for _, layout in layouts if layout.name.lower() == text.lower()]
    if not exact:
        available = [layout.name for _, layout in layouts]
        raise ValueError(f"找不到目标 layout {text!r}；可用: {available}")
    if len(exact) > 1 and master_filter is None:
        raise ValueError(f"layout {text!r} 跨 master 重名，请在 mapping 中指定 master")
    return exact[0]


def _remove_template_slides(prs):
    slide_id_list = prs.slides._sldIdLst
    for slide_id in list(slide_id_list):
        prs.part.drop_rel(slide_id.rId)
        slide_id_list.remove(slide_id)


def _placeholders(slide, kinds):
    return [shape for shape in slide.placeholders if _placeholder_type(shape) in kinds]


def _pick_body(slide):
    candidates = _placeholders(slide, {"BODY", "OBJECT", "VERTICAL_BODY"})
    if not candidates:
        candidates = _placeholders(slide, {"SUBTITLE", "TEXT"})
    if not candidates:
        return None
    return max(candidates, key=lambda shape: int(shape.width) * int(shape.height))


def _box(shape):
    return [int(shape.left), int(shape.top), int(shape.width), int(shape.height)]


def _table_picture_overlap_issues(shapes):
    """只检查表格与图片的实质交叠；仅用于本脚本生成页，避免误伤原 deck 的 intentional overlay。"""
    tables = [shape for shape in shapes if getattr(shape, "has_table", False)]
    pictures = [shape for shape in shapes if _is_picture(shape)]
    issues = []
    for table in tables:
        table_left, table_top, table_width, table_height = _box(table)
        for picture in pictures:
            picture_left, picture_top, picture_width, picture_height = _box(picture)
            overlap_width = min(table_left + table_width, picture_left + picture_width) - max(table_left, picture_left)
            overlap_height = min(table_top + table_height, picture_top + picture_height) - max(table_top, picture_top)
            if overlap_width > CONTENT_OVERLAP_TOLERANCE_EMU and overlap_height > CONTENT_OVERLAP_TOLERANCE_EMU:
                issues.append(
                    f"表格 {getattr(table, 'name', '?')} 与图片 {getattr(picture, 'name', '?')} "
                    f"重叠 {overlap_width}x{overlap_height} EMU（容差 {CONTENT_OVERLAP_TOLERANCE_EMU}）"
                )
    return issues


def _safe_content_box(prs, title_shape=None):
    left, top = int(prs.slide_width * 0.05), int(prs.slide_height * 0.05)
    width, height = int(prs.slide_width * 0.9), int(prs.slide_height * 0.9)
    if title_shape is not None:
        left, width = int(title_shape.left), int(title_shape.width)
        content_top = int(title_shape.top + title_shape.height + prs.slide_height * 0.02)
        height = max(1, top + height - content_top)
        top = content_top
    return [left, top, width, height]


def _grid_boxes(box, count):
    columns = 1 if count == 1 else 2
    rows = int(math.ceil(count / columns))
    left, top, width, height = box
    gap_x, gap_y = int(width * 0.03), int(height * 0.03)
    cell_w = int((width - gap_x * (columns - 1)) / columns)
    cell_h = int((height - gap_y * (rows - 1)) / rows)
    result = []
    for index in range(count):
        row, column = divmod(index, columns)
        result.append([
            left + column * (cell_w + gap_x), top + row * (cell_h + gap_y), cell_w, cell_h,
        ])
    return result


def _resolve_image(image, base_dir):
    if not isinstance(image, dict):
        image = {"path": str(image)}
    if "blob" in image:
        return image
    path = Path(str(image.get("path", "")))
    if not path.is_absolute():
        path = Path(base_dir) / path
    with open(path, "rb") as handle:
        resolved = dict(image)
        resolved["blob"] = handle.read()
        resolved["name"] = resolved.get("name") or path.name
        return resolved


def _explicit_image_box(image, prs, Cm):
    raw = image.get("box")
    if raw is None:
        return None
    if isinstance(raw, dict):
        unit = raw.get("unit", "cm")
        values = [raw.get(key) for key in ("left", "top", "width", "height")]
    else:
        unit = image.get("unit", "cm")
        values = list(raw)
    if len(values) != 4 or any(value is None for value in values):
        raise ValueError("图片 box 必须含 left/top/width/height")
    if unit == "emu":
        box = [int(value) for value in values]
    elif unit == "cm":
        box = [int(Cm(float(value))) for value in values]
    else:
        raise ValueError("图片 box unit 仅支持 cm 或 emu")
    if box[2] <= 0 or box[3] <= 0:
        raise ValueError("图片 box 宽高必须为正")
    return box


def _add_picture(slide, image, box, prs, Cm):
    stream = io.BytesIO(image["blob"])
    picture = slide.shapes.add_picture(stream, 0, 0)
    img_w, img_h = picture.image.size
    left, top, width, height = box
    fit = fit_figure(img_w, img_h, width, height, unit="emu", mode=image.get("fit", "contain"))
    if fit["mode"] == "contain":
        picture.left = int(left + fit["offset"]["x"])
        picture.top = int(top + fit["offset"]["y"])
        picture.width = int(round(fit["new_size"][0]))
        picture.height = int(round(fit["new_size"][1]))
    else:
        picture.left, picture.top, picture.width, picture.height = left, top, width, height
        picture.crop_left = fit["crop"]["left"]
        picture.crop_right = fit["crop"]["right"]
        picture.crop_top = fit["crop"]["top"]
        picture.crop_bottom = fit["crop"]["bottom"]
    return picture, fit


def _table_target_box(spec, region, prs, Cm):
    """把源表归一化位置仿射映射到分配区域；无源几何时才接受显式 box/区域。"""
    source_box = spec.get("source_box")
    source_size = spec.get("source_slide_size")
    if source_box is not None or source_size is not None:
        if not isinstance(source_box, (list, tuple)) or len(source_box) != 4 or \
                not isinstance(source_size, (list, tuple)) or len(source_size) != 2:
            raise ValueError("表格 source_box/source_slide_size 必须完整")
        source_width, source_height = float(source_size[0]), float(source_size[1])
        if source_width <= 0 or source_height <= 0:
            raise ValueError("表格源 slide 尺寸必须为正")
        left, top, width, height = [float(value) for value in source_box]
        if width <= 0 or height <= 0:
            raise ValueError("源表格宽高必须为正")
        region_left, region_top, region_width, region_height = region
        box = [
            int(round(region_left + left / source_width * region_width)),
            int(round(region_top + top / source_height * region_height)),
            int(round(width / source_width * region_width)),
            int(round(height / source_height * region_height)),
        ]
        position_model = "源表格 left/top/width/height 分别按源 slide 归一化后映射到目标分配区域"
    elif spec.get("box") is not None:
        try:
            box = _explicit_image_box(spec, prs, Cm)
        except ValueError as exc:
            raise ValueError(f"表格 {exc}") from exc
        position_model = "outline 显式 box"
    else:
        box = list(region)
        position_model = "无源几何，使用目标分配区域"
    if box[2] <= 0 or box[3] <= 0:
        raise ValueError("目标表格宽高必须为正且映射后不能舍入为零")
    left, top, width, height = box
    tolerance = SHAPE_BOUNDS_TOLERANCE_EMU
    if left < -tolerance or top < -tolerance or left + width > int(prs.slide_width) + tolerance or \
            top + height > int(prs.slide_height) + tolerance:
        raise ValueError(f"目标表格严重越界: box={box}, slide={[int(prs.slide_width), int(prs.slide_height)]}")
    return box, position_model


def _rebuild_table(slide, spec, region, prs, Cm):
    rows, columns = spec.get("rows"), spec.get("columns")
    if isinstance(rows, bool) or isinstance(columns, bool) or \
            not isinstance(rows, int) or not isinstance(columns, int) or rows < 1 or columns < 1:
        raise ValueError("表格 rows/columns 必须是正整数")
    cells = spec.get("cells")
    if not isinstance(cells, list) or len(cells) != rows or \
            any(not isinstance(row, list) or len(row) != columns for row in cells):
        raise ValueError("表格 cells 必须与 rows/columns 完全一致")
    box, position_model = _table_target_box(spec, region, prs, Cm)
    graphic_frame = slide.shapes.add_table(rows, columns, *box)
    table = graphic_frame.table
    if len(table.rows) != rows or len(table.columns) != columns:
        raise RuntimeError("新建表格实际行列数与声明不一致")
    for row in range(rows):
        for column in range(columns):
            table.cell(row, column).text = _as_text(cells[row][column])
    return {
        "name": spec.get("name", ""), "rows": rows, "columns": columns,
        "cells": [[_as_text(value) for value in row] for row in cells],
        "source_box": spec.get("source_box"), "source_slide_size": spec.get("source_slide_size"),
        "target_region": list(region), "expected_box": list(box),
        "actual_box": _box(graphic_frame), "position_model": position_model,
        "geometry_tolerance_emu": TABLE_GEOMETRY_TOLERANCE_EMU,
    }


def _outline_pages(mapping, outline_path, mapping_path):
    data = None
    base_dir = Path(mapping_path).resolve().parent
    if outline_path:
        data = _load_json(outline_path)
        base_dir = Path(outline_path).resolve().parent
    elif isinstance(mapping.get("outline"), str):
        path = Path(mapping["outline"])
        if not path.is_absolute():
            path = base_dir / path
        data = _load_json(path)
        base_dir = path.resolve().parent
    elif isinstance(mapping.get("outline"), (list, dict)):
        data = mapping["outline"]
    elif isinstance(mapping.get("slides"), list):
        data = mapping["slides"]
    elif any(any(key in item for key in ("title", "body", "images", "tables", "notes")) for item in _mapping_pages(mapping) if isinstance(item, dict)):
        data = _mapping_pages(mapping)
    if data is None:
        return None, base_dir
    if isinstance(data, dict):
        data = data.get("pages", data.get("slides"))
    if not isinstance(data, list) or not data:
        raise ValueError("outline 必须是非空页数组，或含 pages/slides 非空数组")
    pages = []
    for number, item in enumerate(data, 1):
        if not isinstance(item, dict):
            raise ValueError(f"outline 第 {number} 页不是对象")
        page = dict(item)
        page.update({
            "title": _as_text(item.get("title")), "body": _as_text(item.get("body")),
            "notes": _as_text(item.get("notes")), "images": item.get("images", []),
            "tables": item.get("tables", []), "errors": [],
        })
        pages.append(page)
    return pages, base_dir


def _source_pages(source):
    Presentation, _ = _require_pptx()
    prs = Presentation(str(source))
    pages = []
    for slide in prs.slides:
        pages.append(_extract_slide(slide, prs.slide_width, prs.slide_height))
    if not pages:
        raise ValueError("source PPTX 没有页面")
    return pages


def _expected_page(page):
    tables = page.get("tables", [])
    return {
        "expected_text": [text for text in (page.get("title"), page.get("body")) if _norm_text(text)],
        "expected_notes": page.get("notes", ""),
        "expected_image_count": len(page.get("images", [])),
        "expected_table_count": len(tables),
        "expected_tables": tables,
    }


def adapt_deck(source, template, mapping_path, out, outline_path=None, report_path=None):
    """以目标模板为包基底，选择真实 layout，写入内容并重开验证。"""
    Presentation, Cm = _require_pptx()
    from pptx.enum.text import MSO_AUTO_SIZE
    mapping = _load_json(mapping_path)
    _layout_map(mapping)  # 在修改任何文件前验证映射可识别
    outline, base_dir = _outline_pages(mapping, outline_path, mapping_path)
    pages = outline if outline is not None else _source_pages(source)
    if outline is not None:
        # 页级 mapping 配置可补充 role/layout，outline 自身字段优先。
        for number, page in enumerate(pages, 1):
            config = _page_config(mapping, number)
            for key in ("role", "layout"):
                if key not in page and key in config:
                    page[key] = config[key]
    else:
        for number, page in enumerate(pages, 1):
            config = _page_config(mapping, number)
            for key in ("role", "layout"):
                if key in config:
                    page[key] = config[key]
    prs = Presentation(str(template))
    _remove_template_slides(prs)
    records, deviations, errors = [], [], []
    for number, page in enumerate(pages, 1):
        try:
            spec, role = _layout_spec(mapping, page, number)
            layout = _select_layout(prs, spec)
            slide = prs.slides.add_slide(layout)
            master = layout.slide_master
            title_shape = next(iter(_placeholders(slide, {"TITLE", "CENTER_TITLE", "VERTICAL_TITLE"})), None)
            if page.get("title"):
                if title_shape is None:
                    box = _safe_content_box(prs)
                    box[3] = int(prs.slide_height * 0.14)
                    title_shape = slide.shapes.add_textbox(*box)
                    deviations.append({"page": number, "what": "added_title_textbox", "why": f"layout {layout.name} 无标题槽位"})
                title_shape.text_frame.text = page["title"]
                title_shape.text_frame.word_wrap = True
                title_shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            body_shape = _pick_body(slide)
            content_box = _box(body_shape) if body_shape is not None else _safe_content_box(prs, title_shape)
            if page.get("body"):
                if body_shape is None:
                    body_shape = slide.shapes.add_textbox(*content_box)
                    deviations.append({"page": number, "what": "added_body_textbox", "why": f"layout {layout.name} 无正文槽位"})
                body_shape.text_frame.text = page["body"]
                # 明确启用换行和 OOXML normAutofit，避免长正文沿用源框的 noAutofit 后静默溢出。
                # 可读字号仍须渲染后视觉复核；这里不根据字符数猜测并强制 partial。
                body_shape.text_frame.word_wrap = True
                body_shape.text_frame.auto_size = MSO_AUTO_SIZE.TEXT_TO_FIT_SHAPE
            images = [_resolve_image(image, base_dir) for image in page.get("images", [])]
            tables = page.get("tables", [])
            if not isinstance(tables, list):
                raise ValueError("tables 必须是数组")
            picture_slots = _placeholders(slide, {"PICTURE"})
            auto_images = [image for image in images if _explicit_image_box(image, prs, Cm) is None]
            extras = max(0, len(auto_images) - len(picture_slots))
            # 有表格时，所有自动图片必须与表格一起网格分配；否则表格占满正文区域，
            # 图片又写入可能位于该区域的 PICTURE 槽位，会产生真实重叠。
            grid_picture_count = len(auto_images) if tables else extras
            supplemental_count = len(tables) + grid_picture_count
            if supplemental_count:
                extra_box = list(content_box)
                if page.get("body"):
                    text_height = max(1, int(content_box[3] * 0.42))
                    if body_shape is not None:
                        body_shape.height = text_height
                    gap = int(prs.slide_height * 0.015)
                    extra_box[1] = content_box[1] + text_height + gap
                    extra_box[3] = max(1, content_box[3] - text_height - gap)
                supplemental_boxes = _grid_boxes(extra_box, supplemental_count)
            else:
                supplemental_boxes = []
            table_boxes = supplemental_boxes[:len(tables)]
            picture_extra_boxes = supplemental_boxes[len(tables):]
            table_results = []
            for table_spec, table_region in zip(tables, table_boxes):
                if not isinstance(table_spec, dict):
                    raise ValueError("每个 tables 项必须是对象")
                table_results.append(_rebuild_table(slide, table_spec, table_region, prs, Cm))
            if table_results:
                deviations.append({
                    "page": number, "what": f"rebuilt_{len(table_results)}_table_shapes",
                    "why": "源表格按逐单元格文本、行列数和归一化位置约束真实重建",
                })
            if grid_picture_count:
                reason = "与表格共享正文外的网格，避免图片槽位与表格重叠" if tables else f"layout {layout.name} 图片槽位不足"
                deviations.append({
                    "page": number, "what": f"added_{grid_picture_count}_picture_shapes",
                    "why": reason + "；已在该页版心内补 shape",
                })
            auto_index, extra_index = 0, 0
            image_results = []
            for image_index, image in enumerate(images, 1):
                box = _explicit_image_box(image, prs, Cm)
                if box is None and not tables and auto_index < len(picture_slots):
                    box = _box(picture_slots[auto_index])
                elif box is None:
                    box = picture_extra_boxes[extra_index]
                    extra_index += 1
                if _explicit_image_box(image, prs, Cm) is None:
                    auto_index += 1
                _, fit = _add_picture(slide, image, box, prs, Cm)
                image_results.append({"image": image_index, "name": image.get("name", ""), "fit": fit})
            overlap_issues = _table_picture_overlap_issues(slide.shapes)
            errors.extend(f"第 {number} 页{message}" for message in overlap_issues)
            if page.get("notes"):
                try:
                    frame = slide.notes_slide.notes_text_frame
                    if frame is None:
                        raise RuntimeError("notes_text_frame 不可用")
                    frame.text = page["notes"]
                except Exception as exc:
                    errors.append(f"第 {number} 页备注写入失败: {exc}")
            errors.extend(f"第 {number} 页: {message}" for message in page.get("errors", []))
            expected = dict(page)
            expected["images"] = images
            expected["tables"] = table_results
            record = {
                "page": number, "role": role, "layout": layout.name,
                "layout_partname": _partname(layout.part), "master_partname": _partname(master.part),
                **_expected_page(expected), "images": image_results, "tables": table_results,
            }
            records.append(record)
        except Exception as exc:
            errors.append(f"第 {number} 页适配失败: {exc}")
    if errors:
        raise RuntimeError("; ".join(errors))
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(out))
    verification = verify_pptx(out, records, expected_slide_count=len(records))
    inspection = inspect_template(template, out)
    if not inspection.get("ok"):
        verification["problems"].append("继承检查失败: " + inspection.get("message", "未知错误"))
        verification["ok"] = False
    report = {
        "ok": bool(verification["ok"] and inspection.get("inheritance_ok")),
        "source": str(source), "template": str(template), "deck": str(out),
        "slide_count": len(records), "slides": records, "deviations": deviations,
        "verification": verification, "inheritance_ok": bool(inspection.get("inheritance_ok")),
        "template_inspection": inspection,
        "integration_note": "PPTX 已保存并重开；页数、文本、图片、备注与继承关系来自实际读取",
    }
    report_path = Path(report_path) if report_path else out.with_suffix(".adaptation.json")
    _write_json(report_path, report)
    _write_json(out.parent / "template_map.json", inspection)
    _write_json(out.parent / "deviations.json", deviations)
    report["report_path"] = str(report_path)
    report["template_map_path"] = str(out.parent / "template_map.json")
    report["deviations_path"] = str(out.parent / "deviations.json")
    _write_json(report_path, report)
    return report


def _zip_integrity(path):
    try:
        with zipfile.ZipFile(path) as archive:
            bad = archive.testzip()
            names = set(archive.namelist())
        required = {"[Content_Types].xml", "ppt/presentation.xml"}
        missing = sorted(required - names)
        return {"ok": bad is None and not missing, "bad_member": bad, "missing_required_parts": missing}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def _picture_actual(shape, fit_record=None):
    record = {
        "name": getattr(shape, "name", ""), "geometry": _geometry(shape),
        "fit_record": fit_record, "aspect_checked": False, "issues": [],
    }
    fit = fit_record.get("fit", {}) if isinstance(fit_record, dict) else {}
    fit_mode = fit.get("mode") if isinstance(fit, dict) else None
    record["declared_fit"] = fit_mode
    try:
        crop = {key: float(getattr(shape, "crop_" + key, 0.0) or 0.0)
                for key in ("left", "top", "right", "bottom")}
        record["crop"] = crop
        record["intentional_crop"] = fit_mode == "fill" and any(abs(value) > 1e-12 for value in crop.values())
        if isinstance(fit, dict) and isinstance(fit.get("crop"), dict):
            record["recorded_crop"] = fit["crop"]
    except Exception as exc:
        record["issues"].append(f"图片 crop 读取失败: {exc}")
        return record
    try:
        native_width, native_height = shape.image.size
        record["native_size"] = [int(native_width), int(native_height)]
        width, height = int(shape.width), int(shape.height)
        effective_width = float(native_width) * (1.0 - crop["left"] - crop["right"])
        effective_height = float(native_height) * (1.0 - crop["top"] - crop["bottom"])
        if width <= 0 or height <= 0 or effective_width <= 0 or effective_height <= 0:
            raise ValueError("声明尺寸或 crop 后原生尺寸非正")
        native_ratio = effective_width / effective_height
        declared_ratio = width / height
        relative_error = abs(declared_ratio - native_ratio) / native_ratio
        record.update({
            "effective_native_aspect_ratio": native_ratio,
            "declared_aspect_ratio": declared_ratio,
            "aspect_relative_error": relative_error,
            "aspect_relative_tolerance": PICTURE_ASPECT_REL_TOLERANCE,
            "aspect_checked": True,
            "stretch_suspected": relative_error > PICTURE_ASPECT_REL_TOLERANCE,
        })
        if record["stretch_suspected"]:
            record["issues"].append(
                f"疑似拉伸: 声明宽高比 {declared_ratio:.6f}，crop 后原生宽高比 {native_ratio:.6f}，"
                f"相对误差 {relative_error:.4%} > {PICTURE_ASPECT_REL_TOLERANCE:.2%}"
            )
    except Exception as exc:
        record["aspect_unavailable_reason"] = str(exc)
    return record


def _table_actual(shape):
    table = shape.table
    rows, columns = len(table.rows), len(table.columns)
    return {
        "name": getattr(shape, "name", ""), "rows": rows, "columns": columns,
        "cells": [[table.cell(row, column).text for column in range(columns)] for row in range(rows)],
        "geometry": _geometry(shape), "box": _box(shape),
    }


def _slide_actual(slide, number, expected=None):
    title_shape = slide.shapes.title
    title_id = getattr(title_shape, "shape_id", None)
    texts, body, pictures, tables, issues = [], [], [], [], []
    fit_records = expected.get("images", []) if isinstance(expected, dict) else []
    if not isinstance(fit_records, list):
        fit_records = []
    for shape in _iter_shapes(slide.shapes):
        text = _shape_text(shape)
        if text:
            texts.append(text)
            if getattr(shape, "shape_id", None) != title_id:
                body.append(text)
        if getattr(shape, "has_table", False):
            try:
                tables.append(_table_actual(shape))
            except Exception as exc:
                issues.append(f"表格 {getattr(shape, 'name', '?')} 读取失败: {exc}")
        if _is_picture(shape):
            picture_index = len(pictures)
            fit_record = fit_records[picture_index] if picture_index < len(fit_records) else None
            picture = _picture_actual(shape, fit_record)
            pictures.append(picture)
            issues.extend(f"图片 {picture['name'] or picture_index + 1}: {message}" for message in picture["issues"])
    # 仅对本脚本适配报告所描述的生成页启用交叠硬检查；独立盘点原 deck 时不猜测设计意图。
    if isinstance(expected, dict) and isinstance(expected.get("images"), list) and isinstance(expected.get("tables"), list):
        issues.extend(_table_picture_overlap_issues(slide.shapes))
    notes = ""
    notes_error = None
    try:
        frame = slide.notes_slide.notes_text_frame
        if frame is not None:
            notes = frame.text
    except Exception as exc:
        notes_error = str(exc)
    return {
        "page": number, "text": "\n".join(texts), "body": "\n".join(body),
        "text_char_count": len(_norm_text("\n".join(texts))),
        "body_char_count": len(_norm_text("\n".join(body))),
        "notes": notes, "notes_char_count": len(_norm_text(notes)),
        "picture_count": len(pictures), "pictures": pictures,
        "table_count": len(tables), "tables": tables,
        "notes_error": notes_error, "issues": issues,
    }


def _shape_bounds_actual(prs):
    """只枚举 slide.shapes 顶层；不会把 layout/master 装饰当成 slide shape。"""
    slide_width, slide_height = int(prs.slide_width), int(prs.slide_height)
    report = {
        "slide_width": slide_width, "slide_height": slide_height,
        "tolerance_emu": SHAPE_BOUNDS_TOLERANCE_EMU,
        "tolerance_cm": round(SHAPE_BOUNDS_TOLERANCE_EMU / 360000, 6),
        "scope": "仅逐页 slide.shapes 顶层 shape；group 按整体外框检查；不枚举 layout/master 装饰",
        "slides": [], "issues": [],
    }
    for number, slide in enumerate(prs.slides, 1):
        slide_record = {"page": number, "shapes": []}
        for shape in slide.shapes:
            item = {
                "shape_id": getattr(shape, "shape_id", None), "name": getattr(shape, "name", ""),
                "shape_type": str(getattr(shape, "shape_type", "")), "issues": [],
            }
            try:
                left, top = int(shape.left), int(shape.top)
                width, height = int(shape.width), int(shape.height)
                right, bottom = left + width, top + height
                item.update({
                    "left": left, "top": top, "width": width, "height": height,
                    "right": right, "bottom": bottom,
                })
                if width < 0 or height < 0:
                    item["issues"].append(f"负尺寸 width={width}, height={height}")
                severe = left < -SHAPE_BOUNDS_TOLERANCE_EMU or top < -SHAPE_BOUNDS_TOLERANCE_EMU or \
                    right > slide_width + SHAPE_BOUNDS_TOLERANCE_EMU or \
                    bottom > slide_height + SHAPE_BOUNDS_TOLERANCE_EMU
                item["severe_out_of_bounds"] = severe
                if severe:
                    item["issues"].append(
                        f"严重越界: left/top/right/bottom={[left, top, right, bottom]}，"
                        f"slide={[slide_width, slide_height]}，容差={SHAPE_BOUNDS_TOLERANCE_EMU} EMU"
                    )
            except Exception as exc:
                item["issues"].append(f"shape 几何不可读: {exc}")
            for message in item["issues"]:
                report["issues"].append(f"第 {number} 页 shape {item['name'] or item['shape_id']}: {message}")
            slide_record["shapes"].append(item)
        report["slides"].append(slide_record)
    return report


def verify_pptx(path, expected_slides=None, expected_slide_count=None):
    """重开 PPTX，核对 zip、内容、表格、逐页 shape 边界与图片纵横比。"""
    result = {"ok": False, "path": str(path), "zip": _zip_integrity(path), "problems": []}
    if not result["zip"]["ok"]:
        result["problems"].append("PPTX zip 完整性/必要 part 检查失败")
    try:
        Presentation, _ = _require_pptx()
        prs = Presentation(str(path))
        result["reopened"] = True
        result["slide_count"] = len(prs.slides)
        result["slide_width"] = int(prs.slide_width)
        result["slide_height"] = int(prs.slide_height)
        result["slides"] = [
            _slide_actual(
                slide, number,
                expected_slides[number - 1] if expected_slides is not None and number <= len(expected_slides) else None,
            )
            for number, slide in enumerate(prs.slides, 1)
        ]
        result["shape_bounds"] = _shape_bounds_actual(prs)
        result["problems"].extend(result["shape_bounds"]["issues"])
        for slide in result["slides"]:
            result["problems"].extend(f"第 {slide['page']} 页{message}" for message in slide.get("issues", []))
    except Exception as exc:
        result["reopened"] = False
        result["problems"].append(f"PPTX 重开失败: {exc}")
        return result
    # 显式任务页数与 source/expectations 页数是两个独立约束；后者不能覆盖前者。
    expected_counts = []
    if expected_slide_count is not None:
        expected_counts.append(("显式预期", expected_slide_count))
    if expected_slides is not None:
        expected_counts.append(("source/expectations", len(expected_slides)))
    for label, expected_count in expected_counts:
        if result["slide_count"] != expected_count:
            result["problems"].append(f"页数 {result['slide_count']} != {label} {expected_count}")
    if expected_slides is None:
        result["content_verified"] = None
        result["limitations"] = ["未提供 source/expectations，文本、备注与图片只盘点，不能声明无遗漏"]
    else:
        result["content_verified"] = True
        for index, expected in enumerate(expected_slides):
            if index >= len(result["slides"]):
                result["problems"].append(f"第 {index + 1} 页不存在")
                continue
            actual = result["slides"][index]
            actual_text = _norm_text(actual["text"])
            expected_text = expected.get("expected_text")
            if expected_text is None:
                expected_text = [text for text in (expected.get("title"), expected.get("body")) if _norm_text(text)]
            for text in expected_text:
                if _norm_text(text) not in actual_text:
                    result["problems"].append(f"第 {index + 1} 页缺文本: {_norm_text(text)[:100]}")
            if "expected_notes" in expected or "notes" in expected:
                wanted_notes = _norm_text(expected.get("expected_notes", expected.get("notes", "")))
                if _norm_text(actual["notes"]) != wanted_notes:
                    result["problems"].append(f"第 {index + 1} 页备注不一致")
            wanted_images = expected.get("expected_image_count", expected.get("image_count"))
            if wanted_images is not None and actual["picture_count"] != wanted_images:
                result["problems"].append(
                    f"第 {index + 1} 页图片数 {actual['picture_count']} != 预期 {wanted_images}"
                )
            wanted_tables = expected.get("expected_tables")
            if wanted_tables is None and "tables" in expected:
                wanted_tables = expected.get("tables")
            wanted_table_count = expected.get("expected_table_count")
            if wanted_table_count is None and wanted_tables is not None:
                wanted_table_count = len(wanted_tables) if isinstance(wanted_tables, list) else None
            if wanted_table_count is not None and actual["table_count"] != wanted_table_count:
                result["problems"].append(
                    f"第 {index + 1} 页表格数 {actual['table_count']} != 预期 {wanted_table_count}"
                )
            if wanted_tables is not None:
                if not isinstance(wanted_tables, list):
                    result["problems"].append(f"第 {index + 1} 页 expected_tables 不是数组")
                    wanted_tables = []
                for table_index, wanted_table in enumerate(wanted_tables):
                    label = f"第 {index + 1} 页表格 {table_index + 1}"
                    if table_index >= len(actual["tables"]):
                        result["problems"].append(f"{label} 不存在")
                        continue
                    if not isinstance(wanted_table, dict):
                        result["problems"].append(f"{label} 预期不是对象")
                        continue
                    actual_table = actual["tables"][table_index]
                    for key in ("rows", "columns"):
                        if wanted_table.get(key) != actual_table[key]:
                            result["problems"].append(
                                f"{label} {key}={actual_table[key]} != 预期 {wanted_table.get(key)}"
                            )
                    wanted_cells = wanted_table.get("cells")
                    if wanted_cells != actual_table["cells"]:
                        # 继续逐格定位，不把表格压平成整页文本后误判为一致。
                        if not isinstance(wanted_cells, list):
                            result["problems"].append(f"{label} cells 预期无效")
                        else:
                            for row_index, wanted_row in enumerate(wanted_cells):
                                if not isinstance(wanted_row, list):
                                    result["problems"].append(f"{label} 第 {row_index + 1} 行预期无效")
                                    continue
                                for column_index, wanted_cell in enumerate(wanted_row):
                                    try:
                                        actual_cell = actual_table["cells"][row_index][column_index]
                                    except IndexError:
                                        result["problems"].append(f"{label} 单元格 ({row_index + 1},{column_index + 1}) 不存在")
                                        continue
                                    if actual_cell != wanted_cell:
                                        result["problems"].append(
                                            f"{label} 单元格 ({row_index + 1},{column_index + 1}) 文本不一致"
                                        )
                    expected_box = wanted_table.get("expected_box")
                    if expected_box is not None:
                        tolerance = wanted_table.get("geometry_tolerance_emu", TABLE_GEOMETRY_TOLERANCE_EMU)
                        if not isinstance(expected_box, (list, tuple)) or len(expected_box) != 4:
                            result["problems"].append(f"{label} expected_box 无效")
                        elif any(abs(actual - wanted) > tolerance for actual, wanted in zip(actual_table["box"], expected_box)):
                            result["problems"].append(
                                f"{label} 位置/尺寸 {actual_table['box']} != 预期 {expected_box}（容差 {tolerance} EMU）"
                            )
        result["content_verified"] = not result["problems"]
    for slide in result["slides"]:
        if slide.get("notes_error"):
            result["problems"].append(f"第 {slide['page']} 页备注读取失败: {slide['notes_error']}")
    if expected_slides is not None and result["problems"]:
        result["content_verified"] = False
    result["ok"] = not result["problems"]
    return result


def source_expectations(path):
    pages = _source_pages(path)
    expected = []
    errors = []
    for number, page in enumerate(pages, 1):
        expected.append(_expected_page(page))
        errors.extend(f"第 {number} 页: {message}" for message in page["errors"])
    return expected, errors


def _pdf_page_count(path):
    try:
        from pypdf import PdfReader
        return {"ok": True, "page_count": len(PdfReader(str(path)).pages), "method": "pypdf"}
    except ImportError:
        pass
    except Exception as exc:
        return {"ok": False, "error": f"pypdf 读取失败: {exc}"}
    try:
        import fitz
        with fitz.open(str(path)) as document:
            return {"ok": True, "page_count": document.page_count, "method": "PyMuPDF"}
    except ImportError:
        pass
    except Exception as exc:
        return {"ok": False, "error": f"PyMuPDF 读取失败: {exc}"}
    executable = shutil.which("pdfinfo")
    if executable:
        completed = subprocess.run([executable, str(path)], capture_output=True, text=True, timeout=60)
        if completed.returncode == 0:
            match = re.search(r"^Pages:\s+(\d+)\s*$", completed.stdout, re.MULTILINE)
            if match:
                return {"ok": True, "page_count": int(match.group(1)), "method": "pdfinfo"}
        return {"ok": False, "error": completed.stderr.strip() or "pdfinfo 未返回页数"}
    try:
        data = Path(path).read_bytes()
        if not data.startswith(b"%PDF-"):
            raise ValueError("缺少 PDF 文件头")
        # 只扫描对象字典，排除 stream 内碰巧出现的 /Type /Page；相同对象号按最后版本计数。
        objects = {}
        for match in re.finditer(rb"(\d+)\s+(\d+)\s+obj\b(.*?)endobj", data, re.DOTALL):
            body = re.sub(rb"stream\r?\n.*?endstream", b"", match.group(3), flags=re.DOTALL)
            objects[(int(match.group(1)), int(match.group(2)))] = body
        count = sum(bool(re.search(rb"/Type\s*/Page(?!s)\b", body)) for body in objects.values())
        if count < 1:
            raise ValueError("未找到未压缩的页对象")
        return {
            "ok": True, "page_count": count, "method": "binary-page-object-scan",
            "limitation": "无 PDF 解析器；仅扫描未压缩页对象字典并排除 stream，对象流压缩 PDF 可能不可用",
        }
    except Exception as exc:
        return {"ok": False, "error": f"无可用 PDF 解析器且二进制回退失败: {exc}"}


def _png_files(path):
    path = Path(path)
    if path.is_dir():
        return sorted(list(path.glob("*.png")) + list(path.glob("*.PNG")))
    return [path]


def _validate_png(path):
    try:
        data = Path(path).read_bytes()
        if len(data) < 45 or not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("PNG signature 无效或文件过短")
        offset = 8
        width = height = None
        seen_idat = False
        seen_iend = False
        chunk_count = 0
        while offset < len(data):
            if offset + 12 > len(data):
                raise ValueError("PNG chunk 头/尾被截断")
            length = int.from_bytes(data[offset:offset + 4], "big")
            chunk_type = data[offset + 4:offset + 8]
            end = offset + 12 + length
            if end > len(data):
                raise ValueError(f"PNG {chunk_type!r} chunk 被截断")
            payload = data[offset + 8:offset + 8 + length]
            declared_crc = int.from_bytes(data[offset + 8 + length:end], "big")
            actual_crc = zlib.crc32(payload, zlib.crc32(chunk_type)) & 0xFFFFFFFF
            if declared_crc != actual_crc:
                raise ValueError(f"PNG {chunk_type!r} chunk CRC 不匹配")
            if chunk_count == 0 and chunk_type != b"IHDR":
                raise ValueError("PNG 首个 chunk 不是 IHDR")
            if chunk_type == b"IHDR":
                if chunk_count != 0 or length != 13:
                    raise ValueError("PNG IHDR 位置或长度无效")
                width = int.from_bytes(payload[0:4], "big")
                height = int.from_bytes(payload[4:8], "big")
                if width <= 0 or height <= 0:
                    raise ValueError("PNG 尺寸无效")
            elif chunk_type == b"IDAT":
                seen_idat = True
            elif chunk_type == b"IEND":
                if length != 0 or end != len(data):
                    raise ValueError("PNG IEND 长度或文件结尾无效")
                seen_iend = True
            offset = end
            chunk_count += 1
            if seen_iend:
                break
        if width is None or not seen_idat or not seen_iend:
            raise ValueError("PNG 缺少有效 IHDR/IDAT/IEND")
        return {
            "path": str(path), "ok": True, "width": width, "height": height,
            "method": "chunk-structure-and-crc",
        }
    except Exception as exc:
        return {"path": str(path), "ok": False, "error": str(exc)}


def verify_artifacts(pptx, pdf=None, png_dir=None, source=None, expectations=None,
                     expected_slides=None, template=None, _allow_implicit_expectations=True):
    expected = None
    problems = []
    expectations_declared = expectations is not None
    source_declared = source is not None
    missing_declared = set()
    for label, value in (("expectations", expectations), ("source", source)):
        if value is not None and not Path(value).is_file():
            missing_declared.add(label)
            problems.append(f"声明的 {label} 文件不存在或不是文件: {value}")
    if expectations_declared:
        if "expectations" not in missing_declared:
            data = _load_json(expectations)
            expected = data.get("slides", data) if isinstance(data, dict) else data
            if not isinstance(expected, list):
                raise ValueError("expectations 报告没有 slides 数组")
    elif source_declared:
        if "source" not in missing_declared:
            expected, source_errors = source_expectations(source)
            problems.extend(source_errors)
    elif _allow_implicit_expectations:
        automatic = Path(pptx).with_suffix(".adaptation.json")
        if automatic.exists():
            data = _load_json(automatic)
            expected = data.get("slides")
    deck = verify_pptx(pptx, expected, expected_slides)
    problems.extend(deck["problems"])
    exports_requested = pdf is not None or png_dir is not None
    export_results = {}
    count_checks = []
    if pdf is not None:
        pdf_result = _pdf_page_count(pdf)
        pdf_result["path"] = str(pdf)
        if pdf_result.get("ok") and deck.get("slide_count") is not None:
            pdf_result["page_count_matches"] = pdf_result["page_count"] == deck["slide_count"]
            count_checks.append(pdf_result["page_count_matches"])
            if not pdf_result["page_count_matches"]:
                problems.append("PDF 页数与 PPTX 不一致")
        else:
            count_checks.append(False)
            problems.append("PDF 不可读或无法取得页数: " + pdf_result.get("error", "未知错误"))
        export_results["pdf"] = pdf_result
    if png_dir is not None:
        files = [_validate_png(path) for path in _png_files(png_dir)]
        valid_count = sum(1 for item in files if item["ok"])
        png_result = {
            "path": str(png_dir), "file_count": len(files), "valid_count": valid_count,
            "files": files, "ok": bool(files) and valid_count == len(files),
        }
        if deck.get("slide_count") is not None:
            png_result["page_count_matches"] = valid_count == deck["slide_count"]
            count_checks.append(bool(files) and png_result["ok"] and png_result["page_count_matches"])
            if not count_checks[-1]:
                problems.append("PNG 数量/有效性与 PPTX 页数不一致")
        export_results["png"] = png_result
    render_ok = bool(count_checks) and all(count_checks) if exports_requested else None
    matches_pptx = render_ok
    inheritance = None
    if template:
        inheritance = inspect_template(template, pptx)
        if not inheritance.get("inheritance_ok"):
            problems.append("模板继承/part 保留检查失败")
    ok = deck.get("ok", False) and not problems and (render_ok is not False)
    return {
        "ok": ok, "status": "success" if ok else "partial", "pptx": deck,
        "export": export_results, "render_ok": render_ok,
        "matches_pptx": matches_pptx,
        "matches_scope": "实际 PDF/PNG 可读性与页数/数量一致；不等于逐像素视觉一致" if exports_requested else None,
        "visual_qc": None,
        "visual_qc_reason": "程序未执行逐页视觉审查，不能把计划或页数一致写成 visual_qc=true",
        "inheritance": inheritance, "problems": problems,
        "evidence_scope": {
            "pptx": "ZIP 完整性、python-pptx 重开、真实 slide 尺寸、逐页 slide.shapes 越界/负尺寸、可读图片 crop 后纵横比",
            "content": "source/expectations（或独立命令同名 adaptation）提供且可读时核对文本、备注、图片数及表格逐格/行列/位置；声明文件缺失会 partial，否则仅盘点",
            "pdf": "已声明时核对可读性与实际页数" if pdf is not None else "未声明，未核验",
            "png": "已声明时核对 PNG 结构、尺寸、有效数量" if png_dir is not None else "未声明，未核验",
            "excluded": "不把 layout/master 装饰计为 slide shape；不做逐像素或人工视觉一致性声明",
        },
        "limitations": ([] if expected is not None else [
            "声明的 source/expectations 不可用，内容完整性未被证明"
            if expectations_declared or source_declared
            else "未提供源 deck/适配报告，内容完整性未被证明"
        ]),
    }


def _contract_items(contract):
    """返回 (required_artifacts, required_fields, recognizable)。"""
    artifacts, fields = [], []
    recognized = False

    def add_artifact(value):
        nonlocal recognized
        if isinstance(value, str) and value.strip():
            artifacts.append(value)
            recognized = True
        elif isinstance(value, dict):
            if value.get("required") is False:
                return
            for key in ("path", "file", "directory", "png_dir"):
                if isinstance(value.get(key), str) and value[key]:
                    artifacts.append(value[key])
                    recognized = True
                    return

    def visit(node, key=None, inside_required=False):
        nonlocal recognized
        if isinstance(node, list):
            for item in node:
                if key in {"required", "required_fields", "fields"}:
                    if isinstance(item, str):
                        fields.append(item)
                        recognized = True
                    else:
                        visit(item, key, inside_required)
                elif key in {"required_files", "required_artifacts", "artifacts", "files", "outputs"}:
                    if isinstance(item, str):
                        add_artifact(item)
                    else:
                        visit(item, key, True)
                else:
                    visit(item, key, inside_required)
            return
        if isinstance(node, dict):
            if key in {"required_files", "required_artifacts", "artifacts", "files", "outputs"} or key in CONTRACT_PATH_KEYS:
                before = len(artifacts)
                add_artifact(node)
                if len(artifacts) > before:
                    return
            for child_key, child in node.items():
                if child_key in {"required_files", "required_artifacts"}:
                    recognized_local = child if isinstance(child, list) else [child]
                    for item in recognized_local:
                        if isinstance(item, str):
                            add_artifact(item)
                        else:
                            visit(item, child_key, True)
                elif child_key in {"required_fields", "fields"}:
                    values = child if isinstance(child, list) else [child]
                    for item in values:
                        if isinstance(item, str):
                            fields.append(item)
                            recognized = True
                elif child_key == "required" and isinstance(child, list):
                    for item in child:
                        if isinstance(item, str):
                            fields.append(item)
                            recognized = True
                elif child_key in {"artifacts", "files", "outputs"}:
                    recognized = True
                    if isinstance(child, dict):
                        for artifact_key, artifact_value in child.items():
                            if isinstance(artifact_value, str):
                                add_artifact(artifact_value)
                            else:
                                visit(artifact_value, artifact_key, True)
                    else:
                        visit(child, child_key, True)
                elif child_key in CONTRACT_PATH_KEYS and isinstance(child, str):
                    # deck/export/pptx/pdf 等契约字段的文件名字符串。
                    if child_key not in {"path", "file", "directory", "png_dir"} or key is not None:
                        add_artifact(child)
                elif child_key not in CONTRACT_META_KEYS:
                    visit(child, child_key, inside_required)
            return
        if isinstance(node, str) and inside_required:
            add_artifact(node)

    if isinstance(contract, str) and re.search(r"\.(?:pptx|pdf|png|json)$", contract, re.I):
        add_artifact(contract)
    elif isinstance(contract, list) and contract:
        visit(contract, "required_files", True)
    elif isinstance(contract, dict) and contract:
        visit(contract)
    # 去重但保持契约顺序。
    artifacts = list(dict.fromkeys(artifacts))
    fields = list(dict.fromkeys(fields))
    return artifacts, fields, recognized


def _field_present(result, dotted):
    current = result
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current or current[part] in (None, ""):
            return False
        current = current[part]
    return True


def _artifact_path(value, base_dir):
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = Path(base_dir) / path
    return path


def _declared_result_artifacts(draft):
    result = []
    for key in ("deck", "export", "template_map", "deviations", "report", "verification", "pptx", "pdf", "png", "png_dir"):
        value = draft.get(key)
        if isinstance(value, str):
            result.append(value)
        elif isinstance(value, dict) and isinstance(value.get("path"), str):
            result.append(value["path"])
    return result


def _declared_path(value):
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict):
        for key in ("path", "file", "directory", "png_dir"):
            if isinstance(value.get(key), str) and value[key]:
                return value[key]
    return None


def _finalize_verification_inputs(draft, base_dir):
    """只解析 draft 明确声明的验证输入，不猜路径或复用 verification.path。"""
    pptx = _declared_path(draft.get("deck")) or _declared_path(draft.get("pptx"))
    pdf = _declared_path(draft.get("pdf"))
    png_dir = _declared_path(draft.get("png_dir")) or _declared_path(draft.get("png"))
    export = draft.get("export")
    export_path = _declared_path(export)
    if export_path:
        suffix = Path(export_path).suffix.lower()
        if suffix == ".pdf" and pdf is None:
            pdf = export_path
        elif suffix == ".pptx" and pptx is None:
            pptx = export_path
        elif suffix == ".png" and png_dir is None:
            png_dir = export_path
    if isinstance(export, dict):
        pdf = pdf or _declared_path(export.get("pdf"))
        png_dir = png_dir or _declared_path(export.get("png_dir")) or _declared_path(export.get("png"))
        pptx = pptx or _declared_path(export.get("pptx")) or _declared_path(export.get("deck"))
    report = draft.get("report")
    nested_expectations = report.get("adaptation_report") if isinstance(report, dict) else None
    expectations = _declared_path(draft.get("adaptation_report")) or _declared_path(nested_expectations)
    source = _declared_path(draft.get("source"))
    template = _declared_path(draft.get("template"))
    expected_slides = draft.get("expected_slides")
    deck = draft.get("deck")
    if expected_slides is None and isinstance(deck, dict):
        expected_slides = deck.get("slide_count")
    resolve = lambda value: str(_artifact_path(value, base_dir)) if value is not None else None
    return {
        "pptx": resolve(pptx), "pdf": resolve(pdf), "png_dir": resolve(png_dir),
        "source": resolve(source), "expectations": resolve(expectations),
        "template": resolve(template), "expected_slides": expected_slides,
    }


def finalize_result(case_path, draft_path, output_path):
    """严格核对 case_id、可识别契约和产物；任何缺项均写 partial+原因。"""
    problems = []
    case = _load_json(case_path)
    draft = _load_json(draft_path)
    if not isinstance(case, dict):
        raise ValueError("case.json 顶层必须是对象")
    if not isinstance(draft, dict):
        raise ValueError("result_draft.json 顶层必须是对象")
    case_id = case.get("case_id")
    if case_id is None or case_id == "" or isinstance(case_id, (dict, list)):
        problems.append("case.json 缺有效 case_id")
    draft_case_id = draft.get("case_id")
    if draft_case_id != case_id:
        problems.append(f"case_id 不一致: case={case_id!r}, draft={draft_case_id!r}")
    status = draft.get("status")
    if status not in STATUSES:
        problems.append("draft 缺有效 status（不会默认 success）")
    artifacts, fields, recognized = _contract_items(case.get("output_contract"))
    if not recognized:
        problems.append("output_contract 缺失或格式不可识别；支持 required_files/artifacts/files/outputs/required_fields")
    for value in _declared_result_artifacts(draft):
        if value not in artifacts:
            artifacts.append(value)
    if not artifacts:
        problems.append("未从 output_contract/draft 识别出任何应存在的产物")
    base_dir = Path(output_path).resolve().parent
    artifact_report = []
    for value in artifacts:
        path = _artifact_path(value, base_dir)
        exists = path.exists()
        nonempty = exists and (path.is_dir() or path.stat().st_size > 0)
        artifact_report.append({"path": str(path), "exists": exists, "nonempty_or_directory": nonempty})
        if not nonempty:
            problems.append(f"必需产物不存在或为空: {path}")
    verification_inputs = _finalize_verification_inputs(draft, base_dir)
    prior_verification = draft.get("verification")
    if verification_inputs["pptx"] is None:
        problems.append("draft 未声明 PPTX（deck.path/pptx）；真实 PPTX 始终必需")
        verification = {
            "ok": False, "status": "partial",
            "problems": ["没有可独立复验的 PPTX 路径"], "visual_qc": None,
        }
    else:
        try:
            # 不信任 draft.verification：finalize 每次直接调用同一独立验证实现。
            verification = verify_artifacts(**verification_inputs, _allow_implicit_expectations=False)
        except Exception as exc:
            verification = {
                "ok": False, "status": "partial",
                "problems": [f"verify-artifacts 独立复验异常: {exc}"], "visual_qc": None,
            }
    verification["finalize_evidence"] = {
        "method": "finalize 内部直接调用 verify_artifacts，覆盖 draft 自报 verification",
        "declared_inputs": verification_inputs,
        "required_pptx": True,
        "scope": "实际 PPTX 必需；draft 显式声明的 source/expectations/template/expected_slides 与 PDF/PNG 同步核验；不猜测未声明路径，证据范围详见 verification.evidence_scope",
    }
    # 保留 draft 的外部报告路径以满足既有契约，但明确本次证据在内联结果中。
    prior_path = _declared_path(prior_verification)
    if prior_path:
        verification["path"] = prior_path
        verification["path_scope"] = "draft 声明的外部报告路径；本次 finalize 独立复验证据以当前内联 verification 为准"
    if not verification.get("ok", False):
        detail = "；".join(str(item) for item in verification.get("problems", [])[:5])
        problems.append("独立 verify-artifacts 核验失败" + (f": {detail}" if detail else ""))
    result = dict(draft)
    result["case_id"] = case_id
    result["verification"] = verification
    for field in fields:
        if not _field_present(result, field):
            problems.append(f"result draft 缺 output_contract 必需字段: {field}")
    if status == "success":
        for container, key in ((draft.get("deck"), "inheritance_ok"), (draft.get("export"), "render_ok"),
                               (draft.get("export"), "matches_pptx"), (draft, "render_ok")):
            if isinstance(container, dict) and container.get(key) is False:
                problems.append(f"draft 声明 success 但 {key}=false")
    if problems:
        result["status"] = "partial"
    elif status == "success":
        result["status"] = "success"
    else:
        result["status"] = status
    existing_reason = _as_text(draft.get("status_reason")).strip()
    if result["status"] != "success":
        reasons = ([existing_reason] if existing_reason else []) + problems
        if not reasons:
            reasons = [f"draft 状态为 {result['status']}"]
        result["status_reason"] = "；".join(dict.fromkeys(reasons))
    else:
        result.pop("status_reason", None)
    result["finalization"] = {
        "contract_recognized": recognized, "required_fields": fields,
        "artifacts": artifact_report, "problems": problems,
        "checks": "case_id 原样一致、status 显式、契约可识别、字段齐全、产物实际存在且非空、真实 PPTX 及 draft 显式声明的验证输入经 verify-artifacts 独立复验",
        "reread_verified": False,
    }
    _write_json(output_path, result)
    if _load_json(output_path) != result:
        raise RuntimeError("result.json 首次写后重读与完整结果不一致")
    result["finalization"]["reread_verified"] = True
    _write_json(output_path, result)
    if _load_json(output_path) != result:
        raise RuntimeError("result.json 最终写后重读与完整结果不一致")
    return result


def execute_pipeline(source, template, mapping, case, pdf, png_dir,
                     out="/app/output/deck.pptx", report="/app/work/deck.adaptation.json",
                     result="/app/output/result.json", draft="/app/work/result_draft.json",
                     verification="/app/work/verification.json", outline=None, expected_slides=None):
    """串接 adapt→verify→finalize；不替代渲染器，也不会把缺失导出件写成 success。"""
    resolve = lambda value: str(Path(value).expanduser().resolve()) if value is not None else None
    source, template, mapping, case = map(resolve, (source, template, mapping, case))
    out, report, result, draft, verification = map(resolve, (out, report, result, draft, verification))
    pdf, png_dir, outline = map(resolve, (pdf, png_dir, outline))
    adaptation = None
    try:
        adaptation = adapt_deck(source, template, mapping, out, outline, report)
    except Exception as exc:
        adaptation = {
            "ok": False, "source": source, "template": template, "deck": out,
            "slide_count": 0, "slides": [], "deviations": [],
            "error": f"adapt 失败: {exc}",
        }
        _write_json(report, adaptation)
    actual_slide_count = adaptation.get("slide_count", 0)
    wanted_slide_count = expected_slides if expected_slides is not None else actual_slide_count
    try:
        checked = verify_artifacts(
            pptx=out, pdf=pdf, png_dir=png_dir, source=source, expectations=report,
            expected_slides=wanted_slide_count, template=template,
            _allow_implicit_expectations=False,
        )
    except Exception as exc:
        checked = {
            "ok": False, "status": "partial", "render_ok": False, "matches_pptx": False,
            "visual_qc": None, "problems": [f"verify-artifacts 异常: {exc}"],
        }
    _write_json(verification, checked)
    try:
        case_id = _load_json(case).get("case_id")
    except Exception:
        case_id = None
    ready = bool(adaptation.get("ok") and checked.get("ok"))
    reasons = []
    if adaptation.get("error"):
        reasons.append(str(adaptation["error"]))
    reasons.extend(str(item) for item in checked.get("problems", []))
    template_map_path = str(Path(out).parent / "template_map.json")
    result_draft = {
        "case_id": case_id,
        "status": "success" if ready else "partial",
        "source": {"path": source},
        "template": {"path": template},
        "mapping": {"path": mapping},
        "adaptation_report": {"path": report},
        "expected_slides": wanted_slide_count,
        "template_map": {"path": template_map_path},
        "deck": {
            "path": out, "slide_count": actual_slide_count,
            "editable": bool(checked.get("pptx", {}).get("reopened")),
            "inheritance_ok": bool(adaptation.get("inheritance_ok")),
        },
        "export": {
            "path": pdf, "render_ok": checked.get("render_ok"),
            "matches_pptx": checked.get("matches_pptx"),
            "matches_scope": "page_count_and_png_count",
        },
        "png_dir": png_dir,
        "verification": {"path": verification, "visual_qc": None},
        "deviations": adaptation.get("deviations", []),
        "uncertainty": ["程序未执行逐页人工视觉审查；需在渲染件中复核正文可读字号、字体替换与细节"],
        "unreported": [], "conflicts": [],
        "change_log": [
            {"action": "adapt", "report": report},
            {"action": "verify-artifacts", "report": verification},
        ],
    }
    if not ready:
        result_draft["status_reason"] = "；".join(dict.fromkeys(reasons)) or "adapt/verify 未完成"
    _write_json(draft, result_draft)
    # result.json 仍只由既有 finalize 写入，execute 不绕过契约与独立复验。
    return finalize_result(case, draft, result)


def main(argv=None):
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="academic-ppt-template-fit helper")
    sub = parser.add_subparsers(dest="cmd", required=True)

    command = sub.add_parser("font-scale")
    command.add_argument("--text", required=True)
    command.add_argument("--width-cm", type=float, required=True)
    command.add_argument("--base-pt", type=float, default=20)
    command.add_argument("--min-pt", type=float, default=12)

    command = sub.add_parser("fit-figure")
    command.add_argument("--img-w", type=float, required=True)
    command.add_argument("--img-h", type=float, required=True)
    command.add_argument("--box-w", type=float, required=True)
    command.add_argument("--box-h", type=float, required=True)
    command.add_argument("--unit", default="cm")
    command.add_argument("--mode", choices=("contain", "fill"), default="contain")

    command = sub.add_parser("consistency")
    command.add_argument("json")

    command = sub.add_parser("inspect")
    command.add_argument("pptx")
    command.add_argument("--deck", help="输出 deck；计算逐页实际继承与模板 part hash")
    command.add_argument("--output", help="可选检查报告路径；不是 result.json")

    command = sub.add_parser("adapt")
    command.add_argument("--source", required=True, help="源/起始 PPTX；有 outline 时仍可作内容来源凭证")
    command.add_argument("--template", required=True)
    command.add_argument("--mapping", required=True, help="role→目标 layout 名称/partname 的 JSON")
    command.add_argument("--outline", help="可选输入大纲 JSON；否则读取 source 每页内容")
    command.add_argument("--out", required=True)
    command.add_argument("--report", help="默认 <out>.adaptation.json")

    command = sub.add_parser("execute", help="adapt→verify→finalize；渲染后重复同一命令完成最终核验")
    command.add_argument("--source", required=True)
    command.add_argument("--template", required=True)
    command.add_argument("--mapping", required=True)
    command.add_argument("--case", default="/input/case.json")
    command.add_argument("--outline", help="可选大纲；缺省读取 source")
    command.add_argument("--pdf", required=True, help="真实渲染 PDF 的目标路径；暂缺时会 honest partial")
    command.add_argument("--png-dir", required=True, help="真实逐页 PNG 目录；暂缺时会 honest partial")
    command.add_argument("--out", default="/app/output/deck.pptx")
    command.add_argument("--report", default="/app/work/deck.adaptation.json")
    command.add_argument("--draft", default="/app/work/result_draft.json")
    command.add_argument("--verification", default="/app/work/verification.json")
    command.add_argument("--result", default="/app/output/result.json")
    command.add_argument("--expected-slides", type=int, help="任务固定页数；缺省用 source/outline 页数")

    command = sub.add_parser("verify-artifacts")
    command.add_argument("--pptx", required=True)
    command.add_argument("--pdf")
    command.add_argument("--png-dir")
    command.add_argument("--source", help="可选源 PPTX，用于文本/图片/备注逐项核对")
    command.add_argument("--expectations", help="适配报告 JSON；缺省自动找同名 .adaptation.json")
    command.add_argument("--expected-slides", type=int)
    command.add_argument("--template")
    command.add_argument("--output", help="可选验证报告路径；不是 result.json")

    command = sub.add_parser("finalize")
    command.add_argument("--case", required=True)
    command.add_argument("--draft", required=True)
    command.add_argument("--output", required=True)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "font-scale":
            result = font_scale(args.text, args.width_cm, args.base_pt, args.min_pt)
            _emit(result)
            return 0
        if args.cmd == "fit-figure":
            result = fit_figure(args.img_w, args.img_h, args.box_w, args.box_h, args.unit, args.mode)
            _emit(result)
            return 0
        if args.cmd == "consistency":
            result = check_consistency(_load_json(args.json))
            _emit(result)
            return 0 if result["consistent"] else 2
        if args.cmd == "inspect":
            result = inspect_template(args.pptx, args.deck)
            if args.output:
                _write_json(args.output, result)
            _emit(result)
            return 0 if result.get("ok") else 2
        if args.cmd == "adapt":
            result = adapt_deck(args.source, args.template, args.mapping, args.out, args.outline, args.report)
            _emit(result)
            return 0 if result.get("ok") else 2
        if args.cmd == "execute":
            result = execute_pipeline(
                source=args.source, template=args.template, mapping=args.mapping,
                case=args.case, outline=args.outline, pdf=args.pdf, png_dir=args.png_dir,
                out=args.out, report=args.report, draft=args.draft,
                verification=args.verification, result=args.result,
                expected_slides=args.expected_slides,
            )
            _emit(result)
            return 0  # 与 finalize 一致：结果已落盘，完成度由 status 表达
        if args.cmd == "verify-artifacts":
            result = verify_artifacts(
                args.pptx, args.pdf, args.png_dir, args.source,
                args.expectations, args.expected_slides, args.template,
            )
            if args.output:
                _write_json(args.output, result)
            _emit(result)
            return 0 if result.get("ok") else 2
        if args.cmd == "finalize":
            try:
                result = finalize_result(args.case, args.draft, args.output)
            except Exception as exc:
                try:
                    failed_case_id = _load_json(args.case).get("case_id")
                except Exception:
                    failed_case_id = None
                result = {
                    "case_id": failed_case_id, "status": "partial",
                    "status_reason": f"finalize 输入读取/核对失败: {exc}",
                    "finalization": {"problems": [str(exc)]},
                }
                _write_json(args.output, result)
            _emit(result)
            return 0  # result.json 已成功落盘；完成度由 status 表达
    except Exception as exc:
        _emit({"ok": False, "status": "partial", "error": str(exc), "command": args.cmd})
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
