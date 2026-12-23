#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""学术 PPT 生成/编辑的确定性闭环助手。

普通诊断命令只向 stdout（或显式 --out）写自己的报告，绝不隐式写 result.json。
只有 finalize 能写最终 result.json。PPTX 的 inspect/build/apply/diff 使用可选的
python-pptx；本脚本不会安装依赖。verify-artifacts 另有标准库 ZIP/XML 后端，
即使缺少 python-pptx 也能检查包完整性、页面文字和备注。
"""

from __future__ import annotations

import argparse
import copy
import datetime as _datetime
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib


class PptxDependencyError(RuntimeError):
    """python-pptx 不可用。"""


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _load_json(path):
    with open(path, encoding="utf-8-sig") as fh:
        return json.load(fh)


def _write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex)
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _strict_bool(value):
    """只接受 JSON 布尔值及明确的字符串；其他值表示未知，不作真值猜测。"""
    if value is True or value is False:
        return value
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    return None


def _pptx_presentation(path=None):
    try:
        from pptx import Presentation
    except (ImportError, ModuleNotFoundError) as exc:
        raise PptxDependencyError(
            "此命令需要 python-pptx；当前环境不可用。未安装依赖，也未生成伪造产物。"
        ) from exc
    return Presentation(str(path)) if path is not None else Presentation


# ---------------------------------------------------------------------------
# 大纲、证据、图表规划（保留原有诊断能力）
# ---------------------------------------------------------------------------


def validate_outline(outline, max_points=5, max_pages=20):
    issues = []
    narrative = outline.get("narrative", {})
    for key in ("question", "method", "conclusion"):
        if not narrative.get(key):
            issues.append(f"narrative.{key} 缺失")
    pages = outline.get("pages", [])
    if not pages:
        issues.append("pages 为空")
        return {"valid": False, "issues": issues}
    if len(pages) > max_pages:
        issues.append(f"页数 {len(pages)} 超上限 {max_pages}")
    roles = set()
    for page in pages:
        pid = page.get("page")
        if not page.get("title"):
            issues.append(f"page {pid} 缺标题")
        if not page.get("points"):
            issues.append(f"page {pid} 缺要点")
        elif len(page.get("points", [])) > max_points:
            issues.append(f"page {pid} 要点数超上限")
        if not page.get("source"):
            issues.append(f"page {pid} 缺证据来源")
        if page.get("role"):
            roles.add(page["role"])
    if roles and "conclusion" not in roles:
        issues.append("缺 conclusion 页（叙事角色）")
    return {
        "valid": not issues,
        "issues": issues,
        "page_count": len(pages),
        "roles": sorted(roles),
    }


def check_evidence(outline, paper):
    fig_keys = set(paper.get("figures", []))
    tab_keys = set(paper.get("tables", []))
    problems = []
    for page in outline.get("pages", []):
        for ref in page.get("figure_refs", []):
            number = re.search(r"(\d+)", str(ref))
            if not number:
                continue
            n = number.group(1)
            if str(ref).startswith("表") or str(ref).lower().startswith("table"):
                if n not in tab_keys and f"表{n}" not in tab_keys:
                    problems.append(f"page {page.get('page')} 引用 {ref} 不在表格清单")
            elif n not in fig_keys and f"图{n}" not in fig_keys:
                problems.append(f"page {page.get('page')} 引用 {ref} 不在图表清单")
    return {"consistent": not problems, "problems": problems}


def _original_asset_state(info):
    """返回 (是否可用, 原因)；路径必须真实存在，不能因非空字符串就引用。"""
    for key in ("original_available", "asset_available", "has_original", "has_asset"):
        if key in info:
            state = _strict_bool(info.get(key))
            if state is True:
                return True, f"{key}=true"
            if state is False:
                return False, f"{key}=false"
            return None, f"{key} 不是可识别布尔值"
    for key in (
        "original_asset",
        "source_asset",
        "asset",
        "image_path",
        "source_path",
        "path",
    ):
        value = info.get(key)
        if isinstance(value, dict):
            nested_path = value.get("path")
            if nested_path:
                value = nested_path
            elif _strict_bool(value.get("available")) is True:
                return True, f"{key}.available=true"
        if isinstance(value, str) and value.strip():
            candidate = Path(value).expanduser()
            if candidate.is_file():
                return True, f"原图资产存在：{value}"
            return False, f"原图资产不存在或不是文件：{value}"
    return False, "未提供可核验的原图资产"


def figure_plan(outline, figures):
    """将重绘、引用、缺源和不确定分开；字符串 "false" 不会被视为真。"""
    if isinstance(figures, dict):
        fig_map = figures
    else:
        fig_map = {f.get("ref", f.get("id")): f for f in figures}
    plan = []
    for page in outline.get("pages", []):
        for ref in page.get("figure_refs", []):
            info = fig_map.get(ref)
            if not isinstance(info, dict):
                disposition = "missing_source"
                reason = "图件记录缺失，不能默认引用原图"
            else:
                has_data = _strict_bool(info.get("has_data"))
                if has_data is True:
                    disposition = "redraw_ready"
                    reason = "has_data 明确为 true，可按可核验数值重绘"
                elif has_data is None:
                    disposition = "uncertain"
                    reason = "has_data 缺失或不是明确布尔值，无法决定重绘/引用"
                else:
                    asset_ok, asset_reason = _original_asset_state(info)
                    if asset_ok is True:
                        disposition = "cite_original"
                        reason = "无可提取数值且原图资产可核验；" + asset_reason
                    elif asset_ok is False:
                        disposition = "missing_source"
                        reason = "无可提取数值且缺少原图资产；" + asset_reason
                    else:
                        disposition = "uncertain"
                        reason = "原图资产状态不确定；" + asset_reason
            plan.append(
                {
                    "page": page.get("page"),
                    "ref": ref,
                    "disposition": disposition,
                    "reason": reason,
                }
            )
    return {"figure_plan": plan}


def diff_outline(v1, v2):
    m1 = {p.get("page"): p for p in v1.get("pages", [])}
    m2 = {p.get("page"): p for p in v2.get("pages", [])}
    added = [k for k in m2 if k not in m1]
    removed = [k for k in m1 if k not in m2]
    changed = []
    for key in m1:
        if key in m2 and m1[key] != m2[key]:
            deltas = []
            for field in ("title", "points", "figure_refs", "role"):
                if m1[key].get(field) != m2[key].get(field):
                    deltas.append(field)
            changed.append({"page": key, "changed": deltas})
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "summary": f"+{len(added)} -{len(removed)} ~{len(changed)}",
    }


def append_version(log_path, version, changes, prev, rollback_to=None, delivery=False):
    entry = {"version": version, "prev": prev, "changes": changes, "delivery": delivery}
    if rollback_to:
        entry["rollback_to"] = rollback_to
    try:
        data = _load_json(log_path)
    except (FileNotFoundError, json.JSONDecodeError):
        data = []
    if not isinstance(data, list):
        data = [data]
    data.append(entry)
    _write_json(log_path, data)
    return {"versions": data, "latest": version, "delivery": delivery}


# ---------------------------------------------------------------------------
# PPTX 语义检查、应用操作和真实 diff
# ---------------------------------------------------------------------------


def _geometry(shape):
    result = {}
    for name in ("left", "top", "width", "height", "rotation"):
        try:
            value = getattr(shape, name)
            result[name] = int(value) if value is not None else None
        except (AttributeError, TypeError, ValueError):
            result[name] = None
    return result


def _shape_record(shape):
    text = None
    try:
        if shape.has_text_frame:
            text = shape.text
    except (AttributeError, ValueError):
        pass
    images = []
    try:
        # MSO_SHAPE_TYPE.PICTURE == 13；用 image 属性再确认，避免依赖枚举导入。
        if int(shape.shape_type) == 13:
            image = shape.image
            images.append(
                {
                    "sha256": hashlib.sha256(image.blob).hexdigest(),
                    "filename": image.filename,
                    "content_type": image.content_type,
                    "size": len(image.blob),
                }
            )
    except (AttributeError, TypeError, ValueError):
        pass
    record = {
        "shape_id": int(shape.shape_id),
        "name": shape.name,
        "shape_type": str(shape.shape_type),
        "text": text,
        "geometry": _geometry(shape),
        "images": images,
    }
    children = []
    try:
        children = [_shape_record(child) for child in shape.shapes]
    except (AttributeError, TypeError):
        pass
    if children:
        record["children"] = children
    return record


def _flatten_shapes(shapes):
    result = {}
    for shape in shapes:
        result[int(shape["shape_id"])] = shape
        result.update(_flatten_shapes(shape.get("children", [])))
    return result


def _slide_notes(slide):
    try:
        # 纯 inspect 不应为了读空备注而给所有页面创建 notesSlide。
        if not getattr(slide, "has_notes_slide", False):
            return ""
        frame = slide.notes_slide.notes_text_frame
        return frame.text if frame is not None else ""
    except (AttributeError, ValueError):
        return ""


def inspect_presentation(prs, source_path=None):
    slides = []
    for index, slide in enumerate(prs.slides, 1):
        layout = slide.slide_layout
        master = layout.slide_master
        slides.append(
            {
                "index": index,
                "slide_id": int(slide.slide_id),
                "partname": str(slide.part.partname),
                "layout": {"name": layout.name, "partname": str(layout.part.partname)},
                "master": {
                    "name": getattr(master, "name", "") or "",
                    "partname": str(master.part.partname),
                },
                "notes": _slide_notes(slide),
                "shapes": [_shape_record(shape) for shape in slide.shapes],
            }
        )
    result = {
        "slide_count": len(slides),
        "slide_width": int(prs.slide_width),
        "slide_height": int(prs.slide_height),
        "slides": slides,
    }
    if source_path is not None:
        result["path"] = str(Path(source_path).resolve())
        result["sha256"] = _sha256(source_path)
    return result


def inspect_pptx(path):
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"PPTX 不存在：{path}")
    prs = _pptx_presentation(path)
    return inspect_presentation(prs, path)


def _field_delta(old, new, fields):
    return {
        field: {"old": old.get(field), "new": new.get(field)}
        for field in fields
        if old.get(field) != new.get(field)
    }


def diff_inspections(old, new):
    """比较 inspect_pptx 的语义结构；独立出来以便标准库单元测试。"""
    old_slides = {slide["slide_id"]: slide for slide in old.get("slides", [])}
    new_slides = {slide["slide_id"]: slide for slide in new.get("slides", [])}
    added = [dict(slide_id=sid, partname=new_slides[sid]["partname"]) for sid in new_slides if sid not in old_slides]
    removed = [dict(slide_id=sid, partname=old_slides[sid]["partname"]) for sid in old_slides if sid not in new_slides]
    changed = []
    for sid in old_slides:
        if sid not in new_slides:
            continue
        before, after = old_slides[sid], new_slides[sid]
        fields = _field_delta(before, after, ("partname", "layout", "master", "notes"))
        before_shapes = _flatten_shapes(before.get("shapes", []))
        after_shapes = _flatten_shapes(after.get("shapes", []))
        shape_added = [
            {"shape_id": shape_id, "name": after_shapes[shape_id].get("name")}
            for shape_id in after_shapes
            if shape_id not in before_shapes
        ]
        shape_removed = [
            {"shape_id": shape_id, "name": before_shapes[shape_id].get("name")}
            for shape_id in before_shapes
            if shape_id not in after_shapes
        ]
        shape_changed = []
        for shape_id in before_shapes:
            if shape_id not in after_shapes:
                continue
            deltas = _field_delta(
                before_shapes[shape_id],
                after_shapes[shape_id],
                ("name", "shape_type", "text", "geometry", "images"),
            )
            if deltas:
                shape_changed.append({"shape_id": shape_id, "fields": deltas})
        if fields or shape_added or shape_removed or shape_changed:
            changed.append(
                {
                    "slide_id": sid,
                    "old_index": before.get("index"),
                    "new_index": after.get("index"),
                    "fields": fields,
                    "shapes": {
                        "added": shape_added,
                        "removed": shape_removed,
                        "changed": shape_changed,
                    },
                }
            )
    old_order = [sid for sid in old_slides if sid in new_slides]
    new_order = [sid for sid in new_slides if sid in old_slides]
    reordered = old_order != new_order
    dimensions = _field_delta(old, new, ("slide_width", "slide_height"))
    return {
        "old": {"path": old.get("path"), "sha256": old.get("sha256"), "slide_count": old.get("slide_count")},
        "new": {"path": new.get("path"), "sha256": new.get("sha256"), "slide_count": new.get("slide_count")},
        "slides": {"added": added, "removed": removed, "changed": changed, "reordered": reordered},
        "dimensions": dimensions,
        "summary": {
            "slides_added": len(added),
            "slides_removed": len(removed),
            "slides_changed": len(changed),
            "reordered": reordered,
            "identical_semantics": not (added or removed or changed or reordered or dimensions),
        },
    }


def diff_pptx(old_path, new_path):
    return diff_inspections(inspect_pptx(old_path), inspect_pptx(new_path))


def diff_pptx_markdown(diff):
    lines = ["# PPTX 语义 diff", ""]
    summary = diff["summary"]
    lines.append(
        f"- 页面：+{summary['slides_added']} / -{summary['slides_removed']} / ~{summary['slides_changed']}；重排：{str(summary['reordered']).lower()}"
    )
    lines.append(f"- 旧 SHA256：`{diff['old'].get('sha256')}`")
    lines.append(f"- 新 SHA256：`{diff['new'].get('sha256')}`")
    lines.append("")
    for item in diff["slides"]["added"]:
        lines.append(f"## 新增页 slide_id={item['slide_id']} ({item['partname']})")
    for item in diff["slides"]["removed"]:
        lines.append(f"## 删除页 slide_id={item['slide_id']} ({item['partname']})")
    for slide in diff["slides"]["changed"]:
        lines.append(f"## 修改页 slide_id={slide['slide_id']}")
        for field, delta in slide["fields"].items():
            lines.append(f"- `{field}`：`{delta['old']}` → `{delta['new']}`")
        for shape in slide["shapes"]["added"]:
            lines.append(f"- 新增 shape_id={shape['shape_id']} ({shape.get('name')})")
        for shape in slide["shapes"]["removed"]:
            lines.append(f"- 删除 shape_id={shape['shape_id']} ({shape.get('name')})")
        for shape in slide["shapes"]["changed"]:
            lines.append(f"- shape_id={shape['shape_id']}")
            for field, delta in shape["fields"].items():
                lines.append(f"  - `{field}`：`{delta['old']}` → `{delta['new']}`")
    if summary["identical_semantics"]:
        lines.append("语义一致（SHA256 仍可能因包序列化而不同）。")
    return "\n".join(lines) + "\n"


def _operation_list(data):
    operations = data.get("operations") if isinstance(data, dict) else data
    if not isinstance(operations, list) or not operations:
        raise ValueError("operations 必须是非空 JSON 数组，或含非空 operations 数组的对象")
    return operations


def _required_int(mapping, key):
    value = mapping.get(key)
    if isinstance(value, bool):
        raise ValueError(f"{key} 必须是整数")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{key} 必须是整数") from exc


def _shape_map(slide):
    # 定位时保留真实 shape 对象，递归遍历 group。
    result = {}

    def visit(shapes):
        for shape in shapes:
            result[int(shape.shape_id)] = shape
            try:
                visit(shape.shapes)
            except (AttributeError, TypeError):
                pass

    visit(slide.shapes)
    return result


def _validate_apply_diff(diff, operations, image_replacements=None):
    """只允许声明的文本/备注变化，以及 replace_image 明确的一对一 shape 替换。"""
    targets = {}
    for op in operations:
        sid = _required_int(op, "slide_id")
        target = targets.setdefault(sid, {"notes": False, "shape_ids": set()})
        if op["op"] == "set_text":
            target["shape_ids"].add(_required_int(op, "shape_id"))
        elif op["op"] == "set_notes":
            target["notes"] = True
    replacements_by_slide = {}
    for item in image_replacements or []:
        replacements_by_slide.setdefault(item["slide_id"], []).append(item)
        targets.setdefault(item["slide_id"], {"notes": False, "shape_ids": set()})
    if diff["slides"]["added"] or diff["slides"]["removed"] or diff["slides"]["reordered"] or diff["dimensions"]:
        raise ValueError("保存后重开发现非目标页面结构变化，已拒绝交付")
    for slide in diff["slides"]["changed"]:
        sid = slide["slide_id"]
        if sid not in targets:
            raise ValueError(f"保存后重开发现非目标页 slide_id={sid} 被修改，已拒绝交付")
        allowed_slide_fields = {"notes"} if targets[sid]["notes"] else set()
        if set(slide["fields"]) - allowed_slide_fields:
            raise ValueError(f"slide_id={sid} 出现未授权 layout/master/identity/notes 变化")
        replacements = replacements_by_slide.get(sid, [])
        expected_added = {item["new_shape_id"] for item in replacements}
        expected_removed = {item["old_shape_id"] for item in replacements}
        shapes = slide["shapes"]
        actual_added = {item["shape_id"] for item in shapes["added"]}
        actual_removed = {item["shape_id"] for item in shapes["removed"]}
        if actual_added != expected_added or actual_removed != expected_removed:
            raise ValueError(
                f"slide_id={sid} 出现未授权 shape 增删："
                f"新增 {sorted(actual_added)}，删除 {sorted(actual_removed)}"
            )
        for shape in shapes["changed"]:
            if shape["shape_id"] not in targets[sid]["shape_ids"] or set(shape["fields"]) - {"text"}:
                raise ValueError(f"slide_id={sid} 出现未授权 shape 变化")


def _replacement_image(raw_path, base_dir):
    """读取并解析新图，返回固定字节，避免前置校验后文件被替换的 TOCTOU。"""
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise ValueError("replace_image.new_image 必须是非空图片路径字符串")
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = Path(base_dir) / path
    if not path.is_file():
        raise ValueError(f"replace_image 新图片不存在或不是文件：{path}")
    try:
        blob = path.read_bytes()
        if not blob:
            raise ValueError("图片文件为空")
        # 用 python-pptx 自己的图片解析器做前置校验；不安装其他依赖。
        from pptx.parts.image import Image

        parsed = Image.from_file(io.BytesIO(blob))
        native_width, native_height = parsed.size
        if native_width <= 0 or native_height <= 0:
            raise ValueError("图片像素尺寸无效")
    except Exception as exc:
        raise ValueError(f"replace_image 新图片不可读或格式不受支持：{path}: {exc}") from exc
    return {
        "path": raw_path,
        "resolved_path": str(path.resolve()),
        "blob": blob,
        "sha256": hashlib.sha256(blob).hexdigest(),
        "native_width": int(native_width),
        "native_height": int(native_height),
    }


def _picture_sha256(shape):
    if int(getattr(shape, "shape_type", -1)) != 13:
        raise ValueError("replace_image 目标必须是现有图片 shape")
    try:
        return hashlib.sha256(shape.image.blob).hexdigest()
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("replace_image 目标图片不可读（可能是链接图片）") from exc


def _contain_picture(picture, box):
    left, top, width, height = box
    native_width, native_height = int(picture.width), int(picture.height)
    if native_width <= 0 or native_height <= 0 or width <= 0 or height <= 0:
        raise ValueError("图片或目标框尺寸无效")
    scale = min(width / native_width, height / native_height)
    picture.width = max(1, int(native_width * scale))
    picture.height = max(1, int(native_height * scale))
    picture.left = int(left + (width - picture.width) / 2)
    picture.top = int(top + (height - picture.height) / 2)
    return picture


def _replace_picture(slide, old_shape, image):
    """先新增并 contain，再把新 XML 移到旧图层级位置，最后删除旧 shape。"""
    old_geometry = _geometry(old_shape)
    old_sha256 = _picture_sha256(old_shape)
    names = ("left", "top", "width", "height")
    if any(old_geometry.get(name) is None for name in names):
        raise ValueError("replace_image 旧图片缺少完整几何，无法安全替换")
    box = tuple(int(old_geometry[name]) for name in names)
    if box[2] <= 0 or box[3] <= 0:
        raise ValueError("replace_image 旧图片位置/尺寸无效")
    picture = slide.shapes.add_picture(io.BytesIO(image["blob"]), 0, 0)
    try:
        _contain_picture(picture, box)
        if old_geometry.get("rotation") is not None:
            picture.rotation = old_geometry["rotation"]
        picture.name = old_shape.name
        old_element = old_shape._element
        parent = old_element.getparent()
        old_index = parent.index(old_element)
        new_element = picture._element
        new_element.getparent().remove(new_element)
        parent.insert(old_index, new_element)
        parent.remove(old_element)
    except Exception:
        # 任一替换失败都不会保存本批；同时尽量恢复内存中的旧图。
        new_element = picture._element
        if new_element.getparent() is not None:
            new_element.getparent().remove(new_element)
        raise
    return {
        "old_shape_id": int(old_shape.shape_id),
        "new_shape_id": int(picture.shape_id),
        "old_sha256": old_sha256,
        "new_sha256": image["sha256"],
        "original_box": dict(old_geometry),
        "new_geometry": _geometry(picture),
        "fit": "contain",
        "new_image": image["path"],
        "resolved_new_image": image["resolved_path"],
    }


def apply_operations(deck_path, operations_path, out_path):
    deck_path, operations_path, out_path = Path(deck_path), Path(operations_path), Path(out_path)
    if not deck_path.is_file():
        raise FileNotFoundError(f"起始 PPTX 不存在：{deck_path}")
    if deck_path.resolve() == out_path.resolve():
        raise ValueError("apply 不允许原地覆盖起始 deck；请使用不同 --out")
    operations = _operation_list(_load_json(operations_path))
    prs = _pptx_presentation(deck_path)
    before = inspect_presentation(prs, deck_path)
    slides = {int(slide.slide_id): slide for slide in prs.slides}
    resolved = []
    seen_targets = set()

    # 包括新图片读取/解析在内的全部前置校验完成后才修改内存对象。
    for index, op in enumerate(operations):
        if not isinstance(op, dict) or op.get("op") not in ("set_text", "set_notes", "replace_image"):
            raise ValueError(f"operations[{index}] 仅支持 set_text / set_notes / replace_image")
        sid = _required_int(op, "slide_id")
        if sid not in slides:
            raise ValueError(f"operations[{index}] 找不到 slide_id={sid}")
        slide = slides[sid]
        details = None
        if op["op"] in ("set_text", "replace_image"):
            shape_id = _required_int(op, "shape_id")
            target_key = (sid, "shape", shape_id)
            shapes = _shape_map(slide)
            if shape_id not in shapes:
                raise ValueError(f"operations[{index}] 找不到 slide_id={sid} shape_id={shape_id}")
            shape = shapes[shape_id]
            if op["op"] == "set_text":
                if not getattr(shape, "has_text_frame", False):
                    raise ValueError(f"operations[{index}] 目标 shape 不支持文本")
                old_value = shape.text
                expected_key, new_key = "expected_old_text", "new_text"
            else:
                # 组合形状的坐标和组 extents 会联动，当前明确拒绝以避免牵连其他 shape。
                top_level = {int(item.shape_id) for item in slide.shapes}
                if shape_id not in top_level:
                    raise ValueError(f"operations[{index}] replace_image 暂不支持 group 内图片")
                old_value = _picture_sha256(shape)
                expected_key, new_key = "expected_old_sha256", "new_image"
        else:
            target_key = (sid, "notes")
            shape = None
            old_value = _slide_notes(slide)
            expected_key, new_key = "expected_old_notes", "new_notes"
        if target_key in seen_targets:
            raise ValueError(f"operations[{index}] 重复定位同一目标；请合并为一次操作")
        seen_targets.add(target_key)
        if expected_key not in op or new_key not in op:
            raise ValueError(f"operations[{index}] 必须提供 {expected_key} 和 {new_key}")
        if op["op"] == "replace_image":
            if not isinstance(op[expected_key], str) or not re.fullmatch(
                r"[0-9a-fA-F]{64}", op[expected_key]
            ):
                raise ValueError(f"operations[{index}].expected_old_sha256 必须是 64 位 SHA256 字符串")
            if old_value != op[expected_key].lower():
                raise ValueError(
                    f"operations[{index}] 前置校验失败：expected_old_sha256 与当前图片不一致"
                )
            details = _replacement_image(op[new_key], operations_path.parent)
        else:
            if not isinstance(op[expected_key], str) or not isinstance(op[new_key], str):
                raise ValueError(f"operations[{index}] 的文本字段必须是字符串")
            if old_value != op[expected_key]:
                raise ValueError(
                    f"operations[{index}] 前置校验失败：{expected_key} 与当前内容不完全一致"
                )
        resolved.append((op, slide, shape, details))

    image_replacements = []
    replacement_by_target = {}
    for op, slide, shape, details in resolved:
        if op["op"] == "set_text":
            shape.text = op["new_text"]
        elif op["op"] == "set_notes":
            frame = slide.notes_slide.notes_text_frame
            if frame is None:
                raise ValueError("目标 notes slide 没有可写 notes_text_frame")
            frame.text = op["new_notes"]
        else:
            record = _replace_picture(slide, shape, details)
            record["slide_id"] = _required_int(op, "slide_id")
            image_replacements.append(record)
            replacement_by_target[(record["slide_id"], record["old_shape_id"])] = record

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp = out_path.with_name(out_path.stem + ".tmp-" + uuid.uuid4().hex + ".pptx")
    try:
        prs.save(str(temp))
        reopened = _pptx_presentation(temp)
        reopened_slides = {int(slide.slide_id): slide for slide in reopened.slides}
        for op, _, _, _ in resolved:
            sid = _required_int(op, "slide_id")
            if op["op"] == "set_text":
                shape_id = _required_int(op, "shape_id")
                actual = _shape_map(reopened_slides[sid])[shape_id].text
                expected = op["new_text"]
                if actual != expected:
                    raise ValueError(f"保存后重开校验失败：slide_id={sid} 目标文本不一致")
            elif op["op"] == "set_notes":
                actual = _slide_notes(reopened_slides[sid])
                expected = op["new_notes"]
                if actual != expected:
                    raise ValueError(f"保存后重开校验失败：slide_id={sid} 目标备注不一致")
            else:
                old_shape_id = _required_int(op, "shape_id")
                record = replacement_by_target[(sid, old_shape_id)]
                shapes = _shape_map(reopened_slides[sid])
                new_shape = shapes.get(record["new_shape_id"])
                if new_shape is None or old_shape_id in shapes:
                    raise ValueError(f"保存后重开校验失败：slide_id={sid} 图片 shape 替换不完整")
                actual_hash = _picture_sha256(new_shape)
                if actual_hash != record["new_sha256"]:
                    raise ValueError(f"保存后重开校验失败：slide_id={sid} 新图片 SHA256 不一致")
                if _geometry(new_shape) != record["new_geometry"]:
                    raise ValueError(f"保存后重开校验失败：slide_id={sid} 新图片几何不一致")
                record["reopened_sha256"] = actual_hash
                record["reopened_geometry"] = _geometry(new_shape)
        after = inspect_presentation(reopened, temp)
        semantic_diff = diff_inspections(before, after)
        _validate_apply_diff(semantic_diff, operations, image_replacements)
        os.replace(temp, out_path)
        after["path"] = str(out_path.resolve())
        after["sha256"] = _sha256(out_path)
    finally:
        if temp.exists():
            temp.unlink()
    return {
        "ok": True,
        "deck": str(out_path.resolve()),
        "sha256": _sha256(out_path),
        "operations_applied": len(operations),
        "reopened_verified": True,
        "non_target_slides_unchanged": True,
        "image_replacements": image_replacements,
        "diff": semantic_diff,
    }


# ---------------------------------------------------------------------------
# 无起始 deck 的真实生成
# ---------------------------------------------------------------------------


_TITLE_PLACEHOLDER_TYPES = {1, 13}  # CENTER_TITLE, TITLE
_BODY_PLACEHOLDER_TYPES = {2, 7}  # BODY, OBJECT


def _placeholder_type(shape):
    try:
        return int(shape.placeholder_format.type)
    except (AttributeError, TypeError, ValueError):
        return None


def _layout_capabilities(layout):
    types = [_placeholder_type(shape) for shape in layout.placeholders]
    return {
        "title": any(kind in _TITLE_PLACEHOLDER_TYPES for kind in types),
        "body": any(kind in _BODY_PLACEHOLDER_TYPES for kind in types),
    }


def _select_build_layout(prs, page):
    """按显式名称/索引选择；否则扫描真实占位符，不假定 layout[1]。"""
    layouts = list(prs.slide_layouts)
    if not layouts:
        raise ValueError("PPTX 没有可用 slide layout")
    has_name = "layout" in page
    has_index = "layout_index" in page
    if has_name and has_index:
        raise ValueError("每页只能指定 layout 或 layout_index 之一")

    if has_name:
        name = page["layout"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError("layout 必须是非空布局名称")
        matches = [(index, layout) for index, layout in enumerate(layouts) if layout.name == name]
        if not matches:
            raise ValueError(f"找不到名为 {name!r} 的真实 slide layout")
        if len(matches) > 1:
            raise ValueError(f"layout 名称 {name!r} 不唯一；请改用明确的 layout_index")
        index, layout = matches[0]
        reason = f"按显式 layout 名称精确匹配：{name}"
        source = "explicit_name"
    elif has_index:
        index = page["layout_index"]
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError("layout_index 必须是明确的零基整数索引")
        if index < 0 or index >= len(layouts):
            raise ValueError(f"layout_index={index} 超出真实布局范围 0..{len(layouts) - 1}")
        layout = layouts[index]
        reason = f"按显式零基 layout_index={index} 选择"
        source = "explicit_index"
    else:
        capabilities = [_layout_capabilities(layout) for layout in layouts]
        both = [i for i, item in enumerate(capabilities) if item["title"] and item["body"]]
        title_only = [i for i, item in enumerate(capabilities) if item["title"]]
        body_only = [i for i, item in enumerate(capabilities) if item["body"]]
        if both:
            index = both[0]
            reason = "默认扫描真实布局，选择首个同时含标题和正文占位符的布局"
        elif title_only:
            index = title_only[0]
            reason = "没有标题+正文布局；默认选择首个含标题占位符的布局，正文缺槽位时补文本框"
        elif body_only:
            index = body_only[0]
            reason = "没有标题布局；默认选择首个含正文占位符的布局，标题缺槽位时补文本框"
        else:
            index = 0
            reason = "真实布局均无标题/正文占位符；默认选择首个布局并在页内补文本框"
        layout = layouts[index]
        source = "default_placeholder_scan"

    record = {
        "index": index,
        "name": layout.name,
        "source": source,
        "reason": reason,
        "has_title_placeholder": _layout_capabilities(layout)["title"],
        "has_body_placeholder": _layout_capabilities(layout)["body"],
    }
    return layout, record


def _normalize_build_pages(outline):
    if not isinstance(outline, dict) or not isinstance(outline.get("pages"), list) or not outline["pages"]:
        raise ValueError("outline 必须是含非空 pages 数组的 JSON 对象")
    normalized = []
    for index, page in enumerate(outline["pages"], 1):
        if not isinstance(page, dict):
            raise ValueError(f"pages[{index - 1}] 必须是对象")
        title = page.get("title", "")
        notes = page.get("notes", "")
        if not isinstance(title, str) or not isinstance(notes, str):
            raise ValueError(f"第 {index} 页 title/notes 必须是字符串")
        if "points" in page and "body" in page:
            raise ValueError(f"第 {index} 页只能使用 points 或 body 之一，避免内容被静默忽略")
        body = page.get("points", page.get("body", ""))
        if isinstance(body, list):
            if not all(isinstance(point, str) for point in body):
                raise ValueError(f"第 {index} 页 points/body 数组只能含字符串")
            body = "\n".join(body)
        elif not isinstance(body, str):
            raise ValueError(f"第 {index} 页 body 必须是字符串或字符串数组")
        images = page.get("images", [])
        if not isinstance(images, list):
            raise ValueError(f"第 {index} 页 images 必须是数组")
        image_paths = []
        for image in images:
            raw_path = image.get("path") if isinstance(image, dict) else image
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError(f"第 {index} 页每个 image 必须是路径字符串或含 path 的对象")
            image_paths.append(raw_path)
        normalized.append(
            {
                "source_page": page.get("page", index),
                "title": title,
                "body": body,
                "notes": notes,
                "images": image_paths,
                "layout": page.get("layout"),
                "layout_index": page.get("layout_index"),
                "has_layout": "layout" in page,
                "has_layout_index": "layout_index" in page,
            }
        )
    return normalized


def _page_layout(page):
    """只把输入中实际出现的布局字段传给选择器。"""
    selection = {}
    if page["has_layout"]:
        selection["layout"] = page["layout"]
    if page["has_layout_index"]:
        selection["layout_index"] = page["layout_index"]
    return selection


def _remove_template_slides(prs):
    """删除模板示例页及其 presentation relationship，保留 layouts/masters。"""
    count = len(prs.slides)
    for slide_id in list(prs.slides._sldIdLst):
        prs.part.drop_rel(slide_id.rId)
        prs.slides._sldIdLst.remove(slide_id)
    return count


def _build_body_area(prs, has_images):
    """有图时正文始终使用左侧内容框；无图时保留原有宽正文布局。"""
    width, height = int(prs.slide_width), int(prs.slide_height)
    body_width = 0.52 if has_images else 0.86
    return (
        int(width * 0.07),
        int(height * 0.22),
        int(width * body_width),
        int(height * 0.66),
    )


def _build_image_area(prs):
    width, height = int(prs.slide_width), int(prs.slide_height)
    return (int(width * 0.63), int(height * 0.22), int(width * 0.30), int(height * 0.66))


def _set_shape_area(shape, area):
    shape.left, shape.top, shape.width, shape.height = (int(value) for value in area)


def _fix_build_body_geometry(body, prs, has_images, body_fallback):
    if not has_images:
        return None
    # 无论正文来自 placeholder 还是 fallback，都显式设置实际几何，不能只缩窄 fallback。
    before_geometry = _geometry(body)
    expected_area = _build_body_area(prs, True)
    _set_shape_area(body, expected_area)
    body.rotation = 0
    after_geometry = _geometry(body)
    return {
        "reason": "有图片时将正文限制在左侧内容区，图片使用右侧网格",
        "placeholder": not body_fallback,
        "fallback_textbox": body_fallback,
        "before": before_geometry,
        "expected_area": {
            "left": expected_area[0], "top": expected_area[1],
            "width": expected_area[2], "height": expected_area[3],
        },
        "after": after_geometry,
        "changed": before_geometry != after_geometry,
        "verification_method": "保存后重开，比较正文与图片的轴对齐 EMU 包围盒；正文/新图旋转为 0",
    }


def _add_build_text(slide, prs, page):
    width, height = int(prs.slide_width), int(prs.slide_height)
    title = slide.shapes.title
    title_fallback = title is None
    if title_fallback:
        title = slide.shapes.add_textbox(
            int(width * 0.06), int(height * 0.04), int(width * 0.88), int(height * 0.13)
        )
    title.name = "Build Title"
    title.text = page["title"]

    body = next(
        (shape for shape in slide.placeholders if _placeholder_type(shape) in _BODY_PLACEHOLDER_TYPES),
        None,
    )
    body_fallback = body is None
    if body_fallback:
        body = slide.shapes.add_textbox(*_build_body_area(prs, bool(page["images"])))
    body.name = "Build Body"
    body.text = page["body"]
    return title, body, title_fallback, body_fallback


def _add_contained_picture(slide, image_path, box):
    """先读真实图片的原始尺寸，再用同一比例缩放并居中到目标框。"""
    picture = slide.shapes.add_picture(str(image_path), 0, 0)
    try:
        return _contain_picture(picture, box)
    except ValueError as exc:
        raise ValueError(f"图片或目标框尺寸无效：{image_path}") from exc


def _add_build_images(slide, prs, images):
    if not images:
        return
    area = _build_image_area(prs)
    columns = 1 if len(images) == 1 else 2
    rows = (len(images) + columns - 1) // columns
    gap = int(min(area[2], area[3]) * 0.04)
    cell_width = int((area[2] - gap * (columns - 1)) / columns)
    cell_height = int((area[3] - gap * (rows - 1)) / rows)
    for index, image in enumerate(images):
        column, row = index % columns, index // columns
        left = area[0] + column * (cell_width + gap)
        top = area[1] + row * (cell_height + gap)
        image["shape_id"] = int(
            _add_contained_picture(slide, image["resolved_path"], (left, top, cell_width, cell_height)).shape_id
        )


def _inspection_image_count(slide):
    return sum(len(shape.get("images", [])) for shape in _flatten_shapes(slide.get("shapes", [])).values())


def _axis_aligned_box(shape):
    geometry = shape.get("geometry", {})
    names = ("left", "top", "width", "height")
    if any(not isinstance(geometry.get(name), int) for name in names):
        return None
    left, top, width, height = (geometry[name] for name in names)
    if width <= 0 or height <= 0:
        return None
    return left, top, left + width, top + height


def _boxes_overlap(first, second):
    """轴对齐包围盒相交；仅边缘相接不算覆盖。build 新图旋转固定为 0。"""
    if first is None or second is None:
        return False
    return first[0] < second[2] and first[2] > second[0] and first[1] < second[3] and first[3] > second[1]


def _verify_built_geometry(page, shapes, deviations):
    body_check = page["body"]
    fix = body_check.get("geometry_fix")
    if not fix:
        return
    body_shape = shapes.get(body_check["shape_id"], {})
    body_geometry = body_shape.get("geometry")
    body_check["actual_geometry"] = body_geometry
    expected = fix["expected_area"]
    geometry_matches = all(body_geometry and body_geometry.get(name) == expected[name] for name in expected)
    geometry_matches = geometry_matches and body_geometry.get("rotation", 0) in (0, None)
    body_check["geometry_matches_left_area"] = geometry_matches
    if not geometry_matches:
        deviations.append({
            "page": page["page"], "kind": "body_geometry",
            "expected": expected, "actual": body_geometry, "fix": fix,
        })
    body_box = _axis_aligned_box(body_shape)
    checks = []
    for item in page["images"].get("items", []):
        if not item.get("inserted"):
            continue
        picture = shapes.get(item.get("shape_id"), {})
        picture_box = _axis_aligned_box(picture)
        check = {
            "shape_id": item.get("shape_id"),
            "picture_geometry": picture.get("geometry"),
            "body_geometry": body_geometry,
            "overlap": _boxes_overlap(body_box, picture_box),
            "geometry_available": body_box is not None and picture_box is not None,
            "rotation_zero": picture.get("geometry", {}).get("rotation", 0) in (0, None),
        }
        checks.append(check)
        if not check["rotation_zero"]:
            deviations.append({
                "page": page["page"], "kind": "body_image_rotation",
                "shape_id": item.get("shape_id"), "actual": check,
            })
        if not check["geometry_available"]:
            deviations.append({
                "page": page["page"], "kind": "body_image_geometry_missing",
                "shape_id": item.get("shape_id"), "actual": check,
            })
        elif check["overlap"]:
            deviations.append({
                "page": page["page"], "kind": "body_image_overlap",
                "shape_id": item.get("shape_id"), "actual": check, "fix": fix,
            })
    page["images"]["geometry_checks"] = checks
    page["images"]["geometry_ok"] = all(
        item["geometry_available"] and item["rotation_zero"] and not item["overlap"] for item in checks
    )
    body_check["geometry_ok"] = geometry_matches and page["images"]["geometry_ok"]


def _verify_built_content(inspection, generated, deviations):
    actual_count = inspection.get("slide_count", 0)
    if actual_count != len(generated):
        deviations.append({"page": None, "kind": "slide_count", "expected": len(generated), "actual": actual_count})
    for index, page in enumerate(generated):
        if index >= actual_count:
            continue
        slide = inspection["slides"][index]
        shapes = _flatten_shapes(slide.get("shapes", []))
        for field in ("title", "body"):
            check = page[field]
            actual = shapes.get(check["shape_id"], {}).get("text")
            check["actual"] = actual
            check["ok"] = actual == check["expected"]
            if not check["ok"]:
                deviations.append(
                    {
                        "page": page["page"],
                        "kind": field,
                        "expected": check["expected"],
                        "actual": actual,
                    }
                )
        page["notes"]["actual"] = slide.get("notes", "")
        page["notes"]["ok"] = page["notes"]["actual"] == page["notes"]["expected"]
        if not page["notes"]["ok"]:
            deviations.append(
                {
                    "page": page["page"],
                    "kind": "notes",
                    "expected": page["notes"]["expected"],
                    "actual": page["notes"]["actual"],
                }
            )
        page["images"]["actual_count"] = _inspection_image_count(slide)
        page["images"]["ok"] = page["images"]["actual_count"] == page["images"]["inserted_count"]
        if not page["images"]["ok"]:
            deviations.append(
                {
                    "page": page["page"],
                    "kind": "image_count",
                    "expected": page["images"]["inserted_count"],
                    "actual": page["images"]["actual_count"],
                }
            )
        _verify_built_geometry(page, shapes, deviations)


def build_deck(outline_path, out_path, template_path=None, report_path=None):
    outline_path, out_path = Path(outline_path), Path(out_path)
    template_path = Path(template_path) if template_path else None
    report_path = Path(report_path) if report_path else None
    if report_path and report_path.resolve() == out_path.resolve():
        raise ValueError("build 的 --report 与 --out 必须是不同文件")
    if template_path and template_path.resolve() == out_path.resolve():
        raise ValueError("build 不允许原地覆盖模板")
    pages = _normalize_build_pages(_load_json(outline_path))
    if template_path and not template_path.is_file():
        raise FileNotFoundError(f"模板 PPTX 不存在：{template_path}")

    # 缺失依赖在这里明确失败；脚本不会 pip install，也不写伪造 deck/report。
    prs = _pptx_presentation(template_path) if template_path else _pptx_presentation()()
    removed_template_slides = _remove_template_slides(prs) if template_path else 0
    generated = []
    deviations = []

    for index, page in enumerate(pages, 1):
        layout, layout_record = _select_build_layout(prs, _page_layout(page))
        slide = prs.slides.add_slide(layout)
        title, body, title_fallback, body_fallback = _add_build_text(slide, prs, page)
        body_geometry_fix = _fix_build_body_geometry(
            body, prs, bool(page["images"]), body_fallback
        )
        if page["notes"]:
            frame = slide.notes_slide.notes_text_frame
            if frame is None:
                raise ValueError(f"第 {index} 页 notes slide 没有可写 notes_text_frame")
            frame.text = page["notes"]

        images = []
        for raw_path in page["images"]:
            resolved = Path(raw_path).expanduser()
            if not resolved.is_absolute():
                resolved = outline_path.parent / resolved
            item = {"path": raw_path, "resolved_path": resolved, "inserted": resolved.is_file()}
            if not item["inserted"]:
                deviations.append(
                    {"page": page["source_page"], "kind": "missing_image", "path": raw_path, "actual": None}
                )
            images.append(item)
        _add_build_images(slide, prs, [item for item in images if item["inserted"]])
        for item in images:
            item["resolved_path"] = str(item["resolved_path"].resolve())
            if not item["inserted"]:
                item.pop("shape_id", None)

        generated.append(
            {
                "page": page["source_page"],
                "layout": layout_record,
                "title": {
                    "expected": page["title"],
                    "shape_id": int(title.shape_id),
                    "fallback_textbox": title_fallback,
                },
                "body": {
                    "expected": page["body"],
                    "shape_id": int(body.shape_id),
                    "fallback_textbox": body_fallback,
                    "geometry_fix": body_geometry_fix,
                },
                "notes": {"expected": page["notes"]},
                "images": {
                    "requested_count": len(images),
                    "inserted_count": sum(item["inserted"] for item in images),
                    "items": images,
                },
            }
        )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp = out_path.with_name(out_path.stem + ".tmp-" + uuid.uuid4().hex + ".pptx")
    try:
        prs.save(str(temp))
        reopened = _pptx_presentation(temp)
        inspection = inspect_presentation(reopened, temp)
        _verify_built_content(inspection, generated, deviations)
        os.replace(temp, out_path)
    finally:
        if temp.exists():
            temp.unlink()

    report = {
        "ok": not deviations,
        "deck": str(out_path.resolve()),
        "sha256": _sha256(out_path),
        "outline": str(outline_path.resolve()),
        "template": str(template_path.resolve()) if template_path else None,
        "removed_template_slides": removed_template_slides,
        "expected_slide_count": len(pages),
        "actual_slide_count": inspection.get("slide_count", 0),
        "reopened": True,
        "deviations": deviations,
        "geometry_fixes": [
            {"page": page["page"], **page["body"]["geometry_fix"]}
            for page in generated if page["body"].get("geometry_fix")
        ],
        "pages": generated,
    }
    if report_path:
        _write_json(report_path, report)
    return report


# ---------------------------------------------------------------------------
# 快照、回退
# ---------------------------------------------------------------------------


def snapshot(deck_path, version_dir, delivery=False):
    deck_path, version_dir = Path(deck_path), Path(version_dir)
    if not deck_path.is_file():
        raise FileNotFoundError(f"PPTX 不存在：{deck_path}")
    if version_dir.exists() and any(version_dir.iterdir()):
        raise FileExistsError(f"版本目录非空，拒绝覆盖：{version_dir}")
    version_dir.mkdir(parents=True, exist_ok=True)
    copied = version_dir / "deck.pptx"
    shutil.copy2(deck_path, copied)
    source_hash = _sha256(deck_path)
    copied_hash = _sha256(copied)
    if source_hash != copied_hash:
        raise IOError("快照复制后 SHA256 不一致")
    manifest = {
        "manifest_version": 1,
        "version": version_dir.name,
        "created_utc": _datetime.datetime.now(_datetime.timezone.utc).isoformat(),
        "delivery": bool(delivery),
        "delivery_version": version_dir.name if delivery else None,
        "source_path": str(deck_path.resolve()),
        "deck": {
            "path": copied.name,
            "sha256": copied_hash,
            "size": copied.stat().st_size,
        },
    }
    manifest_path = version_dir / "manifest.json"
    _write_json(manifest_path, manifest)
    if _load_json(manifest_path) != manifest:
        raise IOError("manifest 写后重读不一致")
    return {"version_dir": str(version_dir.resolve()), "manifest": manifest, "verified": True}


def _manifest_deck_path(version_dir, manifest):
    deck = manifest.get("deck")
    if not isinstance(deck, dict) or not deck.get("path") or not deck.get("sha256"):
        raise ValueError("版本 manifest 缺 deck.path 或 deck.sha256")
    relative = PurePosixPath(deck["path"])
    if relative.is_absolute() or ".." in relative.parts:
        raise ValueError("manifest 中 deck.path 必须是版本目录内的安全相对路径")
    candidate = version_dir.joinpath(*relative.parts).resolve()
    try:
        candidate.relative_to(version_dir.resolve())
    except ValueError as exc:
        raise ValueError("manifest deck.path 越出版本目录") from exc
    return candidate


def rollback(version_dir, out_path):
    version_dir, out_path = Path(version_dir), Path(out_path)
    manifest = _load_json(version_dir / "manifest.json")
    source = _manifest_deck_path(version_dir, manifest)
    if not source.is_file():
        raise FileNotFoundError(f"快照 PPTX 不存在：{source}")
    if source.resolve() == out_path.resolve():
        raise ValueError("rollback 不允许覆盖快照自身")
    expected = manifest["deck"]["sha256"]
    actual = _sha256(source)
    if actual != expected:
        raise ValueError(f"快照 SHA256 校验失败：期望 {expected}，实际 {actual}")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp = out_path.with_name(out_path.name + ".tmp-" + uuid.uuid4().hex)
    try:
        shutil.copy2(source, temp)
        if _sha256(temp) != expected:
            raise IOError("回退副本 SHA256 校验失败")
        os.replace(temp, out_path)
    finally:
        if temp.exists():
            temp.unlink()
    return {
        "restored": str(out_path.resolve()),
        "from_version": manifest.get("version", version_dir.name),
        "delivery": manifest.get("delivery") is True,
        "sha256": _sha256(out_path),
        "verified": True,
    }


# ---------------------------------------------------------------------------
# 标准库 PPTX/PDF/PNG 核验
# ---------------------------------------------------------------------------


def _xml(data):
    return ET.fromstring(data)


def _stdlib_notes_texts(notes_root, ns):
    """只取 notes 正文/普通文本，排除 sldNum、sldImg、页眉页脚等占位符。"""
    texts = []
    for shape in notes_root.findall(".//p:sp", ns):
        placeholder = shape.find("p:nvSpPr/p:nvPr/p:ph", ns)
        kind = placeholder.attrib.get("type", "body") if placeholder is not None else None
        if kind not in (None, "body"):
            continue
        texts.extend(node.text or "" for node in shape.findall(".//a:t", ns))
    return texts


def _zip_slide_report(archive):
    """从真实 PPTX ZIP 重新解析页面顺序、文本与 notes，不依赖大纲。"""
    names = set(archive.namelist())
    required = {"[Content_Types].xml", "ppt/presentation.xml", "ppt/_rels/presentation.xml.rels"}
    missing = sorted(required - names)
    if missing:
        raise ValueError("PPTX 缺关键部件：" + ", ".join(missing))
    ns = {
        "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
        "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
        "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
        "pr": "http://schemas.openxmlformats.org/package/2006/relationships",
    }
    presentation = _xml(archive.read("ppt/presentation.xml"))
    relationships = _xml(archive.read("ppt/_rels/presentation.xml.rels"))
    rel_targets = {
        rel.attrib["Id"]: rel.attrib["Target"]
        for rel in relationships.findall("pr:Relationship", ns)
        if rel.attrib.get("Type", "").endswith("/slide")
    }
    slides = []
    for index, node in enumerate(presentation.findall("p:sldIdLst/p:sldId", ns), 1):
        rid = node.attrib.get("{%s}id" % ns["r"])
        if rid not in rel_targets:
            raise ValueError(f"页面 {index} 的 relationship {rid} 无 slide target")
        part = posixpath.normpath(posixpath.join("ppt", rel_targets[rid]))
        if part not in names:
            raise ValueError(f"页面部件不存在：{part}")
        root = _xml(archive.read(part))
        texts = [node.text or "" for node in root.findall(".//a:t", ns)]
        notes_texts = []
        rel_name = posixpath.join(
            posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels"
        )
        if rel_name in names:
            slide_rels = _xml(archive.read(rel_name))
            for rel in slide_rels.findall("pr:Relationship", ns):
                if rel.attrib.get("Type", "").endswith("/notesSlide"):
                    notes_part = posixpath.normpath(
                        posixpath.join(posixpath.dirname(part), rel.attrib["Target"])
                    )
                    if notes_part not in names:
                        raise ValueError(f"页面 {index} 的 notesSlide 部件不存在：{notes_part}")
                    notes_root = _xml(archive.read(notes_part))
                    notes_texts = _stdlib_notes_texts(notes_root, ns)
        slides.append(
            {
                "index": index,
                "slide_id": int(node.attrib.get("id", index)),
                "partname": "/" + part,
                "text": "\n".join(texts),
                "text_chars": sum(len(text) for text in texts),
                "notes": "\n".join(notes_texts),
                "notes_chars": sum(len(text) for text in notes_texts),
            }
        )
    return slides


def _pdf_page_count(path):
    """依次尝试真实 PDF 后端；全部不可用时才做有限制的未压缩对象扫描。"""
    attempts = []

    def unavailable(name, reason):
        attempts.append({"backend": name, "ok": False, "reason": reason})

    try:
        from pypdf import PdfReader
    except ImportError as exc:
        unavailable("pypdf", f"不可用：{exc}")
    else:
        try:
            count = len(PdfReader(str(path)).pages)
            return {"ok": True, "page_count": count, "method": "pypdf", "attempts": attempts}
        except Exception as exc:
            unavailable("pypdf", f"读取失败：{exc}")

    try:
        import fitz
    except ImportError as exc:
        unavailable("PyMuPDF", f"不可用：{exc}")
    else:
        try:
            with fitz.open(str(path)) as document:
                count = int(document.page_count)
            return {"ok": True, "page_count": count, "method": "PyMuPDF", "attempts": attempts}
        except Exception as exc:
            unavailable("PyMuPDF", f"读取失败：{exc}")

    executable = shutil.which("pdfinfo")
    if executable:
        try:
            completed = subprocess.run(
                [executable, str(path)], capture_output=True, text=True, timeout=60, check=False
            )
            match = re.search(r"^Pages:\s+(\d+)\s*$", completed.stdout, re.MULTILINE)
            if completed.returncode == 0 and match:
                return {
                    "ok": True, "page_count": int(match.group(1)),
                    "method": "pdfinfo", "attempts": attempts,
                }
            unavailable("pdfinfo", completed.stderr.strip() or "退出失败或未返回 Pages 字段")
        except (OSError, subprocess.SubprocessError) as exc:
            unavailable("pdfinfo", f"执行失败：{exc}")
    else:
        unavailable("pdfinfo", "可执行文件不可用")

    limitation = "无可用 PDF 解析后端；仅扫描未压缩 /Type /Page 对象，压缩对象流可能漏计"
    try:
        data = Path(path).read_bytes()
        if not data.startswith(b"%PDF-"):
            raise ValueError("缺少 PDF 文件头")
        count = len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", data))
        if count < 1:
            raise ValueError("未找到未压缩的页对象")
        return {
            "ok": True, "page_count": count, "method": "stdlib-regex-uncompressed-page-objects",
            "attempts": attempts, "limitation": limitation,
        }
    except Exception as exc:
        unavailable("stdlib-regex", str(exc))
        return {
            "ok": False, "page_count": None, "method": "stdlib-regex-uncompressed-page-objects",
            "attempts": attempts, "limitation": limitation, "error": str(exc),
        }


def _pdf_report(path):
    data = Path(path).read_bytes()
    count = _pdf_page_count(path)
    return {
        "path": str(Path(path).resolve()),
        "exists": True,
        "header_ok": data.startswith(b"%PDF-"),
        "eof_ok": b"%%EOF" in data[-2048:],
        "encrypted": bool(re.search(rb"/Encrypt\b", data)),
        "page_count": count.get("page_count"),
        "page_count_ok": count.get("ok") is True,
        "page_count_method": count.get("method"),
        "page_count_attempts": count.get("attempts", []),
        "page_count_limitation": count.get("limitation"),
        "page_count_error": count.get("error"),
    }


def _png_file_report(path):
    """完整走过 PNG chunk 边界并核对 CRC；24 字节头不能冒充可渲染图片。"""
    item = {"path": str(path.resolve()), "exists": path.is_file(), "valid": False}
    if not path.is_file():
        item["error"] = "文件不存在"
        return item
    try:
        file_size = path.stat().st_size
        with open(path, "rb") as fh:
            if fh.read(8) != b"\x89PNG\r\n\x1a\n":
                raise ValueError("PNG 签名无效")
            index = 0
            seen_idat = False
            seen_iend = False
            while True:
                length_bytes = fh.read(4)
                if len(length_bytes) != 4:
                    raise ValueError("PNG 截断：缺 chunk 长度或 IEND")
                length = struct.unpack(">I", length_bytes)[0]
                kind = fh.read(4)
                if len(kind) != 4 or length > file_size:
                    raise ValueError("PNG chunk 头或长度无效")
                payload = fh.read(length)
                crc_bytes = fh.read(4)
                if len(payload) != length or len(crc_bytes) != 4:
                    raise ValueError(f"PNG chunk {kind!r} 截断")
                expected_crc = struct.unpack(">I", crc_bytes)[0]
                actual_crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
                if actual_crc != expected_crc:
                    raise ValueError(f"PNG chunk {kind!r} CRC 失败")
                if index == 0:
                    if kind != b"IHDR" or length != 13:
                        raise ValueError("PNG 首 chunk 必须是 13 字节 IHDR")
                    width, height = struct.unpack(">II", payload[:8])
                    if width <= 0 or height <= 0:
                        raise ValueError("PNG 像素尺寸无效")
                    item.update(width=width, height=height)
                if kind == b"IDAT":
                    seen_idat = True
                if kind == b"IEND":
                    if length != 0 or not seen_idat:
                        raise ValueError("PNG IEND 无效或缺少 IDAT")
                    seen_iend = True
                    if fh.read(1):
                        raise ValueError("PNG IEND 后有多余数据")
                    break
                index += 1
        item["valid"] = seen_iend and item.get("width", 0) > 0 and item.get("height", 0) > 0
    except (OSError, struct.error, ValueError) as exc:
        item["error"] = str(exc)
    return item


def _png_report(paths):
    files = [_png_file_report(Path(path)) for path in paths]
    return {"count": len(files), "valid_count": sum(item["valid"] for item in files), "files": files}


def verify_artifacts(
    deck,
    pdf=None,
    png_paths=None,
    png_dir=None,
    expected_slides=None,
    max_pages=None,
    require_pdf=False,
    require_png=False,
    require_notes=False,
):
    deck = Path(deck)
    issues = []
    report = {
        "deck": {"path": str(deck.resolve()), "exists": deck.is_file()},
        "python_pptx_available": False,
        "reopen_backend": None,
        "reopened": False,
        "slides": [],
        "slide_count": 0,
        "issues": issues,
        "visual_qc": False,
        "visual_qc_reason": "未执行逐页视觉检查；结构核验不能替代 visual_qc",
    }
    if not deck.is_file():
        issues.append(f"PPTX 不存在：{deck}")
    else:
        report["deck"]["sha256"] = _sha256(deck)
        try:
            with zipfile.ZipFile(deck, "r") as archive:
                bad_member = archive.testzip()
                report["deck"]["zip_test_ok"] = bad_member is None
                if bad_member:
                    issues.append(f"PPTX ZIP CRC 失败：{bad_member}")
                slides = _zip_slide_report(archive)
                report.update(slides=slides, slide_count=len(slides), reopened=True, reopen_backend="stdlib-zip-xml")
        except Exception as exc:
            # 损坏/加密/异常 ZIP 都是产物核验失败，不应让 finalize 失去落盘机会。
            report["deck"]["zip_test_ok"] = False
            issues.append(f"PPTX 重开/ZIP/XML 核验失败：{exc}")
        try:
            inspected = inspect_pptx(deck)
            report["python_pptx_available"] = True
            report["reopened"] = True
            report["reopen_backend"] = "python-pptx+stdlib-zip-xml"
            # python-pptx 的 notes_text_frame 比原始 notes XML 更准确地排除页码等占位符。
            by_id = {slide["slide_id"]: slide for slide in inspected["slides"]}
            for slide in report["slides"]:
                semantic = by_id.get(slide["slide_id"])
                if semantic:
                    slide["notes"] = semantic["notes"]
                    slide["notes_chars"] = len(semantic["notes"])
        except PptxDependencyError:
            pass
        except Exception as exc:
            issues.append(f"python-pptx 重开失败：{exc}")
    count = report["slide_count"]
    if report["reopened"] and count < 1:
        issues.append("PPTX 不含任何页面，不能作为演示稿交付")
    if expected_slides is not None and count != expected_slides:
        issues.append(f"页数不符：期望 {expected_slides}，实际 {count}")
    if max_pages is not None and count > max_pages:
        issues.append(f"页数 {count} 超上限 {max_pages}")
    if require_notes:
        missing_notes = [slide["index"] for slide in report["slides"] if not slide.get("notes", "").strip()]
        if missing_notes:
            issues.append(f"以下页面缺备注：{missing_notes}")

    pdf_report = None
    if pdf:
        if not Path(pdf).is_file():
            issues.append(f"PDF 不存在：{pdf}")
            pdf_report = {"path": str(pdf), "exists": False, "page_count": None}
        else:
            pdf_report = _pdf_report(pdf)
            if not pdf_report["header_ok"] or not pdf_report["eof_ok"]:
                issues.append("PDF 头或 EOF 无效")
            if pdf_report["encrypted"]:
                issues.append("PDF 加密，无法可靠核对页数")
            if not pdf_report.get("page_count_ok"):
                issues.append(f"PDF 无法取得页数：{pdf_report.get('page_count_error') or '解析后端失败'}")
            elif report["reopened"] and pdf_report["page_count"] != count:
                issues.append(f"PDF 页数 {pdf_report['page_count']} 与 PPTX 页数 {count} 不符")
    elif require_pdf:
        issues.append("契约要求 PDF，但未提供 PDF 路径")
    report["pdf"] = pdf_report

    paths = list(png_paths or [])
    if png_dir:
        directory = Path(png_dir)
        if directory.is_dir():
            paths.extend(sorted(str(path) for path in directory.glob("*.png")))
        else:
            issues.append(f"PNG 目录不存在：{directory}")
    # 显式路径和目录合并去重。
    paths = list(dict.fromkeys(str(path) for path in paths))
    png_report = _png_report(paths) if paths else {"count": 0, "valid_count": 0, "files": []}
    if require_png and not paths:
        issues.append("契约要求 PNG，但未提供 PNG 文件或目录")
    if paths:
        if png_report["valid_count"] != png_report["count"]:
            issues.append("存在无效 PNG（签名/chunk 边界/CRC/IHDR/IDAT/IEND 检查失败）")
        if report["reopened"] and png_report["count"] != count:
            issues.append(f"PNG 数量 {png_report['count']} 与 PPTX 页数 {count} 不符")
    report["png"] = png_report

    pdf_ok = bool(
        pdf_report
        and pdf_report.get("exists")
        and pdf_report.get("header_ok")
        and pdf_report.get("eof_ok")
        and not pdf_report.get("encrypted")
        and pdf_report.get("page_count_ok") is True
        and count
        and pdf_report.get("page_count") == count
    )
    png_ok = bool(count and paths and png_report["count"] == count and png_report["valid_count"] == count)
    report["pdf_ok"] = pdf_ok
    report["png_ok"] = png_ok
    if require_pdf and not pdf_ok and not any("PDF" in issue for issue in issues):
        issues.append("契约要求 PDF，但 PDF 结构或页数核验未通过")
    if require_png and not png_ok and not any("PNG" in issue for issue in issues):
        issues.append("契约要求 PNG，但 PNG 结构或逐页数量核验未通过")
    report["render_ok"] = bool(
        report["reopened"] and report["deck"].get("zip_test_ok") is True and pdf_ok and png_ok
    )
    report["matches_pptx"] = report["render_ok"]
    report["match_level"] = "仅结构、PDF 页数和 PNG 数量匹配；不等于逐页视觉一致"
    if not report["render_ok"]:
        report["render_reason"] = "需要有效 PDF、匹配页数、每页一个有效 PNG，并成功重开 PPTX"
    report["ok"] = not issues
    return report


# ---------------------------------------------------------------------------
# finalize：唯一写 result.json 的入口
# ---------------------------------------------------------------------------


_CONTRACT_KEYS = {
    "required_fields",
    "fields",
    "required",
    "artifacts",
    "required_artifacts",
    "required_files",
    "required_outputs",
    "deliverables",
    "outputs",
    "files",
    "require_pptx",
    "require_pdf",
    "require_png",
    "require_notes",
    "pptx",
    "pdf",
    "png",
    "deck",
    "export",
    "diff",
    "versions",
    "evidence_map",
    "format",
    "requires",
    "slide_count",
    "max_pages",
    "page_limit",
    "audience",
    "duration",
    "language",
}


def _items(value):
    if isinstance(value, list):
        result = []
        for item in value:
            if isinstance(item, str):
                result.append((item, True))
            elif isinstance(item, dict) and item.get("required") is not False:
                name = next(
                    (item.get(key) for key in ("name", "field", "type", "artifact", "path") if item.get(key)),
                    None,
                )
                if isinstance(name, str):
                    result.append((name, item))
        return result
    if isinstance(value, dict):
        result = []
        for key, spec in value.items():
            if spec is False or (isinstance(spec, dict) and spec.get("required") is False):
                continue
            result.append((str(key), spec))
        return result
    if isinstance(value, str):
        return [(value, True)]
    return []


def _get_path(data, dotted):
    current = data
    for part in dotted.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _missing(value):
    return value is None or value == "" or value == [] or value == {}


def _artifact_paths(result, kind):
    candidates = {
        "pptx": ["deck.path", "artifacts.pptx", "artifacts.deck", "pptx"],
        "pdf": ["export.path", "artifacts.pdf", "pdf"],
        "png": ["export.pngs", "export.png_dir", "render.pngs", "render.png_dir", "artifacts.png"],
        "diff": ["diff.path", "diff_path", "artifacts.diff", "diff"],
        "versions": ["versions", "artifacts.versions"],
        "evidence_map": ["evidence_map", "artifacts.evidence_map"],
    }
    return [_get_path(result, key) for key in candidates.get(kind, [kind])]


def _contract_requirements(contract):
    if not isinstance(contract, dict) or not contract or not (_CONTRACT_KEYS & set(contract)):
        raise ValueError("output_contract 缺失或无可识别字段")
    fields, artifacts = set(), set()
    for key in ("required_fields", "fields"):
        fields.update(name for name, _ in _items(contract.get(key)))
    for name, _ in _items(contract.get("required", contract.get("requires"))):
        normalized = name.lower().lstrip(".")
        if normalized in ("pptx", "deck", "pdf", "png", "pngs", "diff", "versions", "evidence_map"):
            artifacts.add(normalized)
        else:
            fields.add(name)
    for key in (
        "artifacts",
        "required_artifacts",
        "required_files",
        "required_outputs",
        "deliverables",
        "outputs",
        "files",
    ):
        artifacts.update(name for name, _ in _items(contract.get(key)))
    for key in ("pptx", "pdf", "png", "deck", "export", "diff", "versions", "evidence_map"):
        if key in contract and contract[key] is not False:
            artifacts.add(key)
    for key, artifact in (("require_pptx", "pptx"), ("require_pdf", "pdf"), ("require_png", "png")):
        if _strict_bool(contract.get(key)) is True:
            artifacts.add(artifact)
    return fields, artifacts


def _normalize_artifact(name):
    lowered = name.lower().strip()
    if lowered in ("deck", "pptx") or lowered.endswith(".pptx"):
        return "pptx"
    if lowered in ("pdf", "export") or lowered.endswith(".pdf"):
        return "pdf"
    if lowered in ("png", "pngs", "images") or lowered.endswith(".png"):
        return "png"
    if "diff" in lowered:
        return "diff"
    if "version" in lowered:
        return "versions"
    if "evidence" in lowered:
        return "evidence_map"
    if lowered in ("result", "result.json"):
        return "result"
    return lowered


def _page_evidence_issues(value, slide_count):
    """证据映射必须逐页覆盖且有来源；文件映射也按真实 JSON 内容检查。"""
    if _missing(value):
        return []
    if isinstance(value, str):
        path = Path(value)
        if not path.is_file():
            return [f"evidence_map 文件不存在：{value}"]
        try:
            value = _load_json(path)
        except Exception as exc:
            return [f"evidence_map 文件不可解析：{value}: {exc}"]
    if isinstance(value, dict):
        value = value.get("evidence_map", value.get("pages", value))
    if isinstance(value, dict):
        value = [{"page": page, "source": source} for page, source in value.items()]
    if not isinstance(value, list):
        return ["evidence_map 必须是逐页对象数组、页码到来源的对象，或上述内容的 JSON 文件"]
    issues = []
    covered = set()
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            issues.append(f"evidence_map[{index}] 必须是对象")
            continue
        page = item.get("page")
        if isinstance(page, bool) or not isinstance(page, (int, str)):
            page = None
        elif isinstance(page, str):
            page = int(page) if re.fullmatch(r"[1-9]\d*", page.strip()) else None
        if page is None or page < 1:
            issues.append(f"evidence_map[{index}].page 必须是正整数页码")
        else:
            covered.add(page)
        source = item.get("source", item.get("sources"))
        source_missing = _missing(source) or not isinstance(source, (str, list, dict))
        if isinstance(source, str) and not source.strip():
            source_missing = True
        if source_missing:
            issues.append(f"evidence_map[{index}] 缺非空 source/sources")
    if slide_count:
        missing = sorted(set(range(1, slide_count + 1)) - covered)
        extra = sorted(page for page in covered if page > slide_count)
        if missing:
            issues.append(f"evidence_map 未覆盖页面：{missing}")
        if extra:
            issues.append(f"evidence_map 含超出 PPTX 的页码：{extra}")
    return issues


def finalize_result(case_path, draft_path, output_path):
    case = _load_json(case_path)
    draft = _load_json(draft_path)
    if not isinstance(case, dict) or not isinstance(draft, dict):
        raise ValueError("case 和 draft 都必须是 JSON 对象")
    result = copy.deepcopy(draft)
    issues = []
    case_id = case.get("case_id")
    if case_id is None or (isinstance(case_id, str) and not case_id.strip()):
        issues.append("case.json 缺非空 case_id")
    if result.get("case_id") != case_id:
        issues.append(f"case_id 严格不匹配：case={case_id!r} draft={result.get('case_id')!r}")
    try:
        required_fields, raw_artifacts = _contract_requirements(case.get("output_contract"))
    except ValueError as exc:
        issues.append(str(exc))
        required_fields, raw_artifacts = set(), set()
    artifacts = {_normalize_artifact(name) for name in raw_artifacts}
    # 官方任务的核心交付物始终包括真实 PPTX 和逐页证据；契约可再加 PDF/PNG/diff 等。
    artifacts.update(("pptx", "evidence_map"))
    required_fields.update(["case_id", "status"])

    for field in sorted(required_fields):
        if _missing(_get_path(result, field)):
            issues.append(f"缺 output_contract 必填字段或字段为空：{field}")
    for artifact in sorted(artifacts):
        if artifact == "result":
            continue
        values = _artifact_paths(result, artifact)
        if not any(not _missing(value) for value in values):
            issues.append(f"缺 {artifact} 产物字段/路径")

    deck_value = next((v for v in _artifact_paths(result, "pptx") if isinstance(v, str) and v), None)
    pdf_value = next((v for v in _artifact_paths(result, "pdf") if isinstance(v, str) and v), None)
    png_values = [v for v in _artifact_paths(result, "png") if not _missing(v)]
    png_paths, png_dir = [], None
    if png_values:
        value = png_values[0]
        if isinstance(value, str):
            if value.lower().endswith(".png"):
                png_paths = [value]
            else:
                png_dir = value
        elif isinstance(value, list):
            png_paths = [str(item) for item in value]

    contract = case.get("output_contract") if isinstance(case.get("output_contract"), dict) else {}
    expected = contract.get("slide_count")
    if isinstance(expected, bool) or not isinstance(expected, int):
        expected = None
    deck_info = result.get("deck") if isinstance(result.get("deck"), dict) else {}
    declared_slides = deck_info.get("slide_count")
    if declared_slides is not None:
        if isinstance(declared_slides, bool) or not isinstance(declared_slides, int):
            issues.append("deck.slide_count 已声明但不是整数")
        else:
            if expected is None:
                expected = declared_slides
            elif declared_slides != expected:
                issues.append(
                    f"deck.slide_count={declared_slides} 与 output_contract.slide_count={expected} 不符"
                )
    max_pages = contract.get("max_pages", contract.get("page_limit"))
    if isinstance(max_pages, bool) or not isinstance(max_pages, int):
        max_pages = None
    require_pdf = "pdf" in artifacts or "export.path" in required_fields
    require_png = "png" in artifacts
    # 学术汇报每页都需要讲稿/备注；不能用契约漏写 require_notes 来绕过核心要求。
    require_notes = True

    if deck_value:
        try:
            verification = verify_artifacts(
                deck_value,
                pdf=pdf_value,
                png_paths=png_paths,
                png_dir=png_dir,
                expected_slides=expected,
                max_pages=max_pages,
                require_pdf=require_pdf,
                require_png=require_png,
                require_notes=require_notes,
            )
        except Exception as exc:
            verification = {
                "ok": False,
                "reopened": False,
                "render_ok": False,
                "visual_qc": False,
                "matches_pptx": False,
                "issues": [f"产物核验异常：{type(exc).__name__}: {exc}"],
            }
    else:
        verification = {
            "ok": False,
            "reopened": False,
            "render_ok": False,
            "visual_qc": False,
            "matches_pptx": False,
            "issues": ["无 deck 路径，无法重开 PPTX 核验"],
        }
    issues.extend(verification.get("issues", []))
    evidence_value = next((v for v in _artifact_paths(result, "evidence_map") if not _missing(v)), None)
    issues.extend(_page_evidence_issues(evidence_value, verification.get("slide_count", 0)))

    # 版本/diff/证据映射若声明为文件路径，也必须真实存在。
    for artifact in ("diff", "versions", "evidence_map"):
        if artifact not in artifacts:
            continue
        value = next((v for v in _artifact_paths(result, artifact) if not _missing(v)), None)
        if isinstance(value, str) and not Path(value).is_file():
            issues.append(f"{artifact} 文件不存在：{value}")

    export = result.get("export") if isinstance(result.get("export"), dict) else {}
    for container_name, container in (("result", result), ("export", export)):
        for field in ("render_ok", "visual_qc", "matches_pptx"):
            if field not in container:
                continue
            if not isinstance(container[field], bool):
                issues.append(f"{container_name}.{field} 必须是布尔值，不能使用 truthy 字符串")
            elif container[field] is True and verification.get(field) is not True:
                issues.append(f"{container_name}.{field}=true 未通过独立核验")
    result["verification"] = verification
    # 稳定去重，保留定位顺序。
    issues = list(dict.fromkeys(issues))
    if issues:
        result["status"] = "partial"
        result["status_reason"] = "；".join(issues)
    else:
        requested = result.get("status")
        if requested == "success":
            result["status"] = "success"
            result.pop("status_reason", None)
        else:
            if requested not in ("partial", "unable_to_judge", "refused"):
                result["status"] = "partial"
                result["status_reason"] = "草稿未显式声明 success，不能默认成功"
            elif not result.get("status_reason"):
                result["status_reason"] = f"草稿状态为 {requested}"
    result["output_contract_recognized"] = not any("output_contract" in issue for issue in issues)
    _write_json(output_path, result)
    readback = _load_json(output_path)
    if readback != result:
        raise IOError("result.json 写后重读不一致")
    return readback


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv=None):
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="学术 PPT 真实编辑、快照、核验与交付闭环")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("validate")
    p.add_argument("json")
    p.add_argument("--max-points", type=int, default=5)
    p.add_argument("--max-pages", type=int, default=20)
    p = sub.add_parser("evidence")
    p.add_argument("json")
    p.add_argument("--paper", required=True)
    p = sub.add_parser("figure-plan")
    p.add_argument("json")
    p.add_argument("--figures", required=True)
    p = sub.add_parser("diff")
    p.add_argument("v1")
    p.add_argument("v2")
    p = sub.add_parser("version-log")
    p.add_argument("log")
    p.add_argument("--version", required=True)
    p.add_argument("--changes", required=True)
    p.add_argument("--prev", required=True)
    p.add_argument("--rollback", default=None)
    p.add_argument("--delivery", action="store_true")

    p = sub.add_parser("inspect-pptx")
    p.add_argument("deck")
    p.add_argument("--out")
    p = sub.add_parser("apply")
    p.add_argument("--deck", required=True)
    p.add_argument("--operations", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--report")
    p = sub.add_parser("build")
    p.add_argument("--outline", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--template")
    p.add_argument("--report")
    p = sub.add_parser("snapshot")
    p.add_argument("--deck", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--delivery", action="store_true")
    p = sub.add_parser("diff-pptx")
    p.add_argument("old")
    p.add_argument("new")
    p.add_argument("--json-out")
    p.add_argument("--md-out")
    p = sub.add_parser("rollback")
    p.add_argument("--to", required=True)
    p.add_argument("--out", required=True)

    p = sub.add_parser("verify-artifacts")
    p.add_argument("--deck", required=True)
    p.add_argument("--pdf")
    p.add_argument("--png", action="append", default=[])
    p.add_argument("--png-dir")
    p.add_argument("--expected-slides", type=int)
    p.add_argument("--max-pages", type=int)
    p.add_argument("--require-pdf", action="store_true")
    p.add_argument("--require-png", action="store_true")
    p.add_argument("--require-notes", action="store_true")
    p.add_argument("--out")

    p = sub.add_parser("finalize")
    p.add_argument("--case", required=True)
    p.add_argument("--draft", required=True)
    p.add_argument("--output", required=True)

    args = parser.parse_args(argv)

    def emit(data):
        print(json.dumps(data, ensure_ascii=False, indent=2))

    try:
        if args.cmd != "finalize":
            for attr in ("out", "json_out", "md_out", "log", "report"):
                value = getattr(args, attr, None)
                if value and Path(value).name.lower() == "result.json":
                    raise ValueError("普通命令不得写 result.json；只有 finalize 可以收束最终结果")
        if args.cmd == "apply" and args.report:
            if Path(args.report).resolve() == Path(args.out).resolve():
                raise ValueError("apply 的 --report 与 --out 必须是不同文件")
        if args.cmd == "validate":
            result = validate_outline(_load_json(args.json), args.max_points, args.max_pages)
        elif args.cmd == "evidence":
            result = check_evidence(_load_json(args.json), _load_json(args.paper))
        elif args.cmd == "figure-plan":
            result = figure_plan(_load_json(args.json), _load_json(args.figures))
        elif args.cmd == "diff":
            result = diff_outline(_load_json(args.v1), _load_json(args.v2))
        elif args.cmd == "version-log":
            result = append_version(
                args.log,
                args.version,
                _load_json(args.changes),
                args.prev,
                args.rollback,
                args.delivery,
            )
        elif args.cmd == "inspect-pptx":
            result = inspect_pptx(args.deck)
            if args.out:
                _write_json(args.out, result)
        elif args.cmd == "apply":
            result = apply_operations(args.deck, args.operations, args.out)
            if args.report:
                _write_json(args.report, result)
        elif args.cmd == "build":
            result = build_deck(args.outline, args.out, args.template, args.report)
        elif args.cmd == "snapshot":
            result = snapshot(args.deck, args.to, args.delivery)
        elif args.cmd == "diff-pptx":
            result = diff_pptx(args.old, args.new)
            if args.json_out:
                _write_json(args.json_out, result)
            if args.md_out:
                md_path = Path(args.md_out)
                md_path.parent.mkdir(parents=True, exist_ok=True)
                md_path.write_text(diff_pptx_markdown(result), encoding="utf-8", newline="\n")
        elif args.cmd == "rollback":
            result = rollback(args.to, args.out)
        elif args.cmd == "verify-artifacts":
            result = verify_artifacts(
                args.deck,
                pdf=args.pdf,
                png_paths=args.png,
                png_dir=args.png_dir,
                expected_slides=args.expected_slides,
                max_pages=args.max_pages,
                require_pdf=args.require_pdf,
                require_png=args.require_png,
                require_notes=args.require_notes,
            )
            if args.out:
                _write_json(args.out, result)
        elif args.cmd == "finalize":
            result = finalize_result(args.case, args.draft, args.output)
        else:  # argparse 已限制子命令，防御未知分支。
            raise ValueError(f"未知命令：{args.cmd}")
        emit(result)
        if args.cmd in ("build", "apply", "verify-artifacts") and isinstance(result, dict) and result.get("ok") is False:
            return 1
        return 0
    except Exception as exc:
        # 错误只写 stderr；绝不把失败诊断伪装成成功的 result.json。
        print(
            json.dumps(
                {"error": str(exc), "error_type": type(exc).__name__, "command": args.cmd},
                ensure_ascii=False,
            ),
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
