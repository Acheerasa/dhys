#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文转学术 PPT 的确定性构建、核验与收束助手。

validate/evidence/check 只诊断大纲；build 生成并保存后重开真实 PPTX；
verify-artifacts 用标准库 ZIP/XML 与可用的 PDF 后端核对交付件。普通命令绝不写
result.json，只有 finalize 能原子写入最终 JSON。脚本不安装任何依赖，也不调用其他 Skill。

兼容原接口：build outline.json --template t.pptx --out deck.pptx；--out 也可以是目录。
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import struct
import subprocess
import sys
import uuid
import xml.etree.ElementTree as ET
import zipfile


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
    if value is True or value is False:
        return value
    if isinstance(value, str) and value.strip().lower() in ("true", "false"):
        return value.strip().lower() == "true"
    return None


def _pptx_presentation(path=None):
    try:
        from pptx import Presentation
    except (ImportError, ModuleNotFoundError) as exc:
        raise PptxDependencyError(
            "python-pptx 不可用；未安装依赖、未生成 PPTX。请在已有该库的运行环境重试，"
            "或使用题面提供的 Office 工具生成，最终状态不得伪报 success。"
        ) from exc
    return Presentation(str(path)) if path is not None else Presentation


# ---------------------------------------------------------------------------
# 大纲与证据：保留主线/页级主张/备注规则，修复图表类型碰撞和漏报。
# ---------------------------------------------------------------------------


def validate_outline(outline, max_points=5, max_pages=20):
    issues = []
    if not isinstance(outline, dict):
        return {"valid": False, "issues": ["outline 必须是 JSON 对象"], "page_count": 0}
    narrative = outline.get("narrative", {})
    if not isinstance(narrative, dict):
        issues.append("narrative 必须是对象")
        narrative = {}
    for key in ("question", "method", "evidence", "conclusion", "limitations"):
        if key not in narrative or narrative.get(key) in (None, "", [], {}):
            issues.append(f"narrative.{key} 缺失")
    pages = outline.get("pages", [])
    if not isinstance(pages, list) or not pages:
        issues.append("pages 为空或不是数组")
        return {"valid": False, "issues": issues, "page_count": 0}
    if len(pages) > max_pages:
        issues.append(f"页数 {len(pages)} 超上限 {max_pages}")
    seen_pages = set()
    for index, page in enumerate(pages, 1):
        if not isinstance(page, dict):
            issues.append(f"pages[{index - 1}] 必须是对象")
            continue
        pid = page.get("page", index)
        if pid in seen_pages:
            issues.append(f"page {pid} 页码重复")
        seen_pages.add(pid)
        title = page.get("title")
        if not isinstance(title, str) or not title.strip():
            issues.append(f"page {pid} 缺标题（主张）")
        else:
            generic_title = _generic_title_issue(page)
            if generic_title:
                issues.append(generic_title)
        points = page.get("points", page.get("body"))
        if isinstance(points, str):
            points = [points] if points.strip() else []
        if not isinstance(points, list) or not points or not all(isinstance(x, str) and x.strip() for x in points):
            issues.append(f"page {pid} 缺有效要点")
        elif len(points) > max_points:
            issues.append(f"page {pid} 要点数 {len(points)} 超上限 {max_points}")
        if not page.get("source"):
            issues.append(f"page {pid} 缺证据来源")
        notes = page.get("notes", "")
        if not isinstance(notes, str) or not notes.strip():
            issues.append(f"page {pid} 缺讲解备注")
        else:
            visible_parts = ([title] if isinstance(title, str) else []) + _page_body_parts(page)
            if _notes_repeat_visible_text(notes, visible_parts):
                issues.append(f"page {pid} 备注完整或不完整重复页面文字")
    return {"valid": not issues, "issues": issues, "page_count": len(pages)}


def _normalized_text(value):
    return re.sub(r"\W+", "", str(value), flags=re.UNICODE).casefold()


def _page_body_parts(page):
    """以 validate 相同规则取得正文，兼容 points/body 的字符串或数组。"""
    if not isinstance(page, dict):
        return []
    body = page.get("points", page.get("body"))
    if isinstance(body, str):
        return [body] if body.strip() else []
    if isinstance(body, list):
        return [item for item in body if isinstance(item, str) and item.strip()]
    return []


_GENERIC_TITLES = {
    _normalized_text(value) for value in (
        "背景", "研究背景", "研究问题", "方法", "研究方法", "实验方法",
        "结果", "实验结果", "讨论", "结论", "总结", "局限", "研究局限",
        "Introduction", "Background", "Methods", "Methodology", "Results",
        "Discussion", "Conclusion", "Conclusions", "Summary", "Limitations",
    )
}
_SPEAKER_LABEL_RE = re.compile(
    r"(?:过渡|强调点|强调|补充证据|补充|备注|transition|emphasis|backup)\s*[:：]",
    re.IGNORECASE,
)


def _generic_title_issue(page):
    title = page.get("title") if isinstance(page, dict) else None
    role = page.get("role", "") if isinstance(page, dict) else ""
    normalized_role = role.strip().casefold() if isinstance(role, str) else ""
    if (
        isinstance(title, str) and _normalized_text(title) in _GENERIC_TITLES
        and normalized_role not in ("cover", "section")
    ):
        return f"page {page.get('page')} 标题「{title.strip()}」仅为空泛栏目名；请改为页级主张"
    return None


def _notes_repeat_visible_text(notes, visible_parts):
    """识别整页或仅由标题/要点子集构成的备注，不误伤含新增讲解的合理重叠。"""
    if not isinstance(notes, str) or not _normalized_text(notes):
        return False
    parts = [str(part) for part in visible_parts if str(part).strip()]
    normalized_notes = _normalized_text(notes)
    normalized_visible = _normalized_text(" ".join(parts))
    if normalized_visible and normalized_notes in normalized_visible:
        return True
    # 去掉“过渡：/强调：”等空标签后，若剩余内容完全由页面片段组成，仍是不完整复制。
    remaining = _normalized_text(_SPEAKER_LABEL_RE.sub("", notes))
    if normalized_visible and remaining and remaining in normalized_visible:
        return True
    segments = sorted({_normalized_text(part) for part in parts if _normalized_text(part)}, key=len, reverse=True)
    matched = False
    for segment in segments:
        if segment in remaining:
            remaining = remaining.replace(segment, "")
            matched = True
    return matched and not remaining


_REF_RE = re.compile(
    r"(?P<kind>图|表|fig(?:ure)?\.?|table)\s*(?P<num>[A-Za-z]?\d+(?:[.-]\d+)?[A-Za-z]?)",
    re.IGNORECASE,
)


def _canonical_ref(value, default_kind="figure"):
    text = str(value).strip()
    match = _REF_RE.search(text)
    if match:
        kind_text = match.group("kind").lower()
        kind = "table" if kind_text in ("表", "table") else "figure"
        number = match.group("num").upper()
    else:
        number_match = re.fullmatch(r"[A-Za-z]?\d+(?:[.-]\d+)?[A-Za-z]?", text)
        if not number_match:
            return None
        kind, number = default_kind, text.upper()
    return kind, number


def extract_refs(text):
    """返回 (figure/table, 编号)，避免图1与表1被错误合并。"""
    return {_canonical_ref(match.group(0)) for match in _REF_RE.finditer(str(text))}


def _paper_keys(values, kind):
    result = set()
    for value in values or []:
        if isinstance(value, dict):
            value = next((value.get(k) for k in ("ref", "id", "label", "number") if value.get(k)), "")
        canonical = _canonical_ref(value, kind)
        if canonical:
            # 清单所在字段已经提供类型；无类型的裸编号归入该字段。
            result.add((kind, canonical[1]))
    return result


def _source_dicts(source):
    if isinstance(source, dict):
        yield source
    elif isinstance(source, list):
        for item in source:
            yield from _source_dicts(item)


def _explicit_source_kind(value):
    normalized = _normalized_text(value)
    if normalized in ("figure", "fig", "图"):
        return "figure"
    if normalized in ("table", "tab", "表"):
        return "table"
    return None


def check_evidence(outline, paper):
    figures = _paper_keys(paper.get("figures", []), "figure")
    tables = _paper_keys(paper.get("tables", []), "table")
    problems = []
    for page in outline.get("pages", []):
        pid = page.get("page")
        for raw in page.get("figure_refs", []) or []:
            canonical = _canonical_ref(raw)
            if not canonical:
                problems.append(f"page {pid} 引用 {raw!r} 无法识别")
                continue
            known = tables if canonical[0] == "table" else figures
            if canonical not in known:
                label = "表格" if canonical[0] == "table" else "图"
                problems.append(f"page {pid} 引用 {raw} 不在论文{label}清单中")
        source = page.get("source")
        for item in _source_dicts(source):
            declared_kind = _explicit_source_kind(item.get("type", ""))
            raw_ref = item.get("ref", item.get("id", item.get("label")))
            canonical = _canonical_ref(raw_ref, declared_kind or "figure") if raw_ref not in (None, "") else None
            if declared_kind and canonical and canonical[0] != declared_kind:
                problems.append(
                    f"page {pid} evidence source.type={declared_kind} 与 source.ref={raw_ref} 图表类型不一致"
                )
        # source 字符串/对象中的图表引用也按原类型核对，避免 source 绕过 figure_refs 检查。
        for canonical in extract_refs(_source_text(source)):
            known = tables if canonical[0] == "table" else figures
            if canonical not in known:
                label = "表格" if canonical[0] == "table" else "图"
                problems.append(f"page {pid} evidence 来源引用 {canonical[0]}:{canonical[1]} 不在论文{label}清单中")
    return {
        "consistent": not problems,
        "problems": list(dict.fromkeys(problems)),
        "paper_figures": sorted(number for kind, number in figures if kind == "figure"),
        "paper_tables": sorted(number for kind, number in tables if kind == "table"),
    }


def check_outline(outline, paper):
    problems = []
    seen_titles = set()
    for page in outline.get("pages", []):
        if not isinstance(page, dict):
            problems.append("check 遇到非对象页面")
            continue
        pid = page.get("page")
        title = page.get("title", "")
        generic_title = _generic_title_issue(page)
        if generic_title:
            problems.append(generic_title)
        if title in seen_titles:
            problems.append(f"page {pid} 标题「{title}」与前面重复")
        seen_titles.add(title)
        body_parts = _page_body_parts(page)
        body_refs = extract_refs(" ".join(body_parts))
        declared = {
            ref for ref in (_canonical_ref(raw) for raw in page.get("figure_refs", []) or []) if ref
        }
        missing = body_refs - declared
        if missing:
            labels = sorted(f"{kind}:{number}" for kind, number in missing)
            problems.append(f"page {pid} 正文引用 {labels} 未在 figure_refs 声明（图/表类型必须一致）")
        if _notes_repeat_visible_text(page.get("notes", ""), [title] + body_parts):
            problems.append(f"page {pid} 备注完整或不完整重复页面文字")
    evidence = check_evidence(outline, paper)
    return {
        "consistent": not problems and evidence["consistent"],
        "problems": list(dict.fromkeys(problems + evidence["problems"])),
    }


# ---------------------------------------------------------------------------
# 真实 PPTX build。默认只使用模板 layouts/masters，不大改视觉样式。
# ---------------------------------------------------------------------------


_TITLE_PLACEHOLDER_TYPES = {1, 13}  # CENTER_TITLE, TITLE
_BODY_PLACEHOLDER_TYPES = {2, 7}  # BODY, OBJECT


def _placeholder_type(shape):
    try:
        return int(shape.placeholder_format.type)
    except (AttributeError, TypeError, ValueError):
        return None


def _layout_capabilities(layout):
    kinds = [_placeholder_type(shape) for shape in layout.placeholders]
    return {
        "title": any(kind in _TITLE_PLACEHOLDER_TYPES for kind in kinds),
        "body": any(kind in _BODY_PLACEHOLDER_TYPES for kind in kinds),
    }


def _select_build_layout(prs, page):
    layouts = list(prs.slide_layouts)
    if not layouts:
        raise ValueError("PPTX 没有可用 slide layout")
    if "layout" in page and "layout_index" in page:
        raise ValueError("每页只能指定 layout 或 layout_index 之一")
    if "layout" in page:
        name = page["layout"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError("layout 必须是非空布局名称")
        matches = [(i, layout) for i, layout in enumerate(layouts) if layout.name == name]
        if not matches:
            raise ValueError(f"找不到布局 {name!r}")
        if len(matches) != 1:
            raise ValueError(f"布局名称 {name!r} 不唯一；请用 layout_index")
        index, layout = matches[0]
        source = "explicit_name"
    elif "layout_index" in page:
        index = page["layout_index"]
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError("layout_index 必须是零基整数")
        if index < 0 or index >= len(layouts):
            raise ValueError(f"layout_index={index} 超出 0..{len(layouts) - 1}")
        layout = layouts[index]
        source = "explicit_index"
    else:
        capabilities = [_layout_capabilities(layout) for layout in layouts]
        both = [i for i, cap in enumerate(capabilities) if cap["title"] and cap["body"]]
        titled = [i for i, cap in enumerate(capabilities) if cap["title"]]
        index = (both or titled or [0])[0]
        layout = layouts[index]
        source = "default_placeholder_scan"
    return layout, {
        "index": index,
        "name": layout.name,
        "source": source,
        **_layout_capabilities(layout),
    }


def _normalize_build_pages(outline):
    if not isinstance(outline, dict) or not isinstance(outline.get("pages"), list) or not outline["pages"]:
        raise ValueError("outline 必须是含非空 pages 数组的 JSON 对象")
    pages = []
    for index, raw in enumerate(outline["pages"], 1):
        if not isinstance(raw, dict):
            raise ValueError(f"pages[{index - 1}] 必须是对象")
        if "points" in raw and "body" in raw:
            raise ValueError(f"第 {index} 页只能使用 points 或 body 之一")
        title, notes = raw.get("title", ""), raw.get("notes", "")
        if not isinstance(title, str) or not isinstance(notes, str):
            raise ValueError(f"第 {index} 页 title/notes 必须是字符串")
        body = raw.get("points", raw.get("body", ""))
        if isinstance(body, list):
            if not all(isinstance(item, str) for item in body):
                raise ValueError(f"第 {index} 页 points/body 只能含字符串")
            body = "\n".join(body)
        if not isinstance(body, str):
            raise ValueError(f"第 {index} 页 body 必须是字符串或字符串数组")
        images = raw.get("images", [])
        if not isinstance(images, list):
            raise ValueError(f"第 {index} 页 images 必须是数组")
        normalized_images = []
        for image in images:
            path = image.get("path") if isinstance(image, dict) else image
            if not isinstance(path, str) or not path.strip():
                raise ValueError(f"第 {index} 页 image 必须是路径字符串或含 path 的对象")
            normalized_images.append({
                "path": path,
                "ref": image.get("ref") if isinstance(image, dict) else None,
                "caption": image.get("caption", "") if isinstance(image, dict) else "",
            })
        page = {
            "page": raw.get("page", index),
            "title": title,
            "body": body,
            "notes": notes,
            "source": raw.get("source"),
            "figure_refs": raw.get("figure_refs", []),
            "images": normalized_images,
        }
        for key in ("layout", "layout_index"):
            if key in raw:
                page[key] = raw[key]
        pages.append(page)
    return pages


def _remove_template_slides(prs):
    count = len(prs.slides)
    for slide_id in list(prs.slides._sldIdLst):
        prs.part.drop_rel(slide_id.rId)
        prs.slides._sldIdLst.remove(slide_id)
    return count


def _body_area(prs, has_images):
    width, height = int(prs.slide_width), int(prs.slide_height)
    return (int(width * .07), int(height * .22), int(width * (.52 if has_images else .86)), int(height * .65))


def _image_area(prs):
    width, height = int(prs.slide_width), int(prs.slide_height)
    return (int(width * .63), int(height * .22), int(width * .30), int(height * .65))


def _set_area(shape, area):
    shape.left, shape.top, shape.width, shape.height = (int(value) for value in area)
    shape.rotation = 0


def _add_text(slide, prs, page):
    width, height = int(prs.slide_width), int(prs.slide_height)
    title = slide.shapes.title
    title_fallback = title is None
    if title_fallback:
        title = slide.shapes.add_textbox(int(width * .06), int(height * .04), int(width * .88), int(height * .13))
    title.text = page["title"]
    body = next((shape for shape in slide.placeholders if _placeholder_type(shape) in _BODY_PLACEHOLDER_TYPES), None)
    body_fallback = body is None
    if body_fallback:
        body = slide.shapes.add_textbox(*_body_area(prs, bool(page["images"])))
    body.text = page["body"]
    if page["images"]:
        # 仅在有图时避免正文/图片重叠；无图时保留模板几何和字体风格。
        _set_area(body, _body_area(prs, True))
    return title, body, title_fallback, body_fallback


def _contain_picture(picture, box):
    left, top, width, height = box
    native_width, native_height = int(picture.width), int(picture.height)
    if min(native_width, native_height, width, height) <= 0:
        raise ValueError("图片或目标框尺寸无效")
    scale = min(width / native_width, height / native_height)
    picture.width = max(1, int(native_width * scale))
    picture.height = max(1, int(native_height * scale))
    picture.left = int(left + (width - picture.width) / 2)
    picture.top = int(top + (height - picture.height) / 2)
    return picture


def _add_images(slide, prs, images):
    if not images:
        return []
    left, top, width, height = _image_area(prs)
    columns = 1 if len(images) == 1 else 2
    rows = (len(images) + columns - 1) // columns
    gap = int(min(width, height) * .04)
    cell_width = int((width - gap * (columns - 1)) / columns)
    cell_height = int((height - gap * (rows - 1)) / rows)
    added = []
    for index, image in enumerate(images):
        column, row = index % columns, index // columns
        box = (
            left + column * (cell_width + gap), top + row * (cell_height + gap),
            cell_width, cell_height,
        )
        picture = slide.shapes.add_picture(image["resolved_path"], 0, 0)
        _contain_picture(picture, box)
        image["shape_id"] = int(picture.shape_id)
        added.append(picture)
    return added


def _slide_notes(slide):
    try:
        if not slide.has_notes_slide:
            return ""
        frame = slide.notes_slide.notes_text_frame
        return frame.text if frame is not None else ""
    except (AttributeError, ValueError):
        return ""


def _inspect_presentation(prs):
    slides = []
    for index, slide in enumerate(prs.slides, 1):
        texts, picture_count = [], 0
        for shape in slide.shapes:
            try:
                if shape.has_text_frame:
                    texts.append(shape.text)
            except (AttributeError, ValueError):
                pass
            try:
                picture_count += int(shape.shape_type) == 13
            except (AttributeError, TypeError, ValueError):
                pass
        slides.append({
            "index": index,
            "slide_id": int(slide.slide_id),
            "text": "\n".join(texts),
            "notes": _slide_notes(slide),
            "picture_count": picture_count,
        })
    return {"slide_count": len(slides), "slides": slides}


def _content_geometry_deviations(prs, expected):
    """仅检查保存后页面正文/已插入图片；背景及 layout/master 不在范围内。"""
    slide_width, slide_height = int(prs.slide_width), int(prs.slide_height)
    deviations = []
    for index, (slide, page) in enumerate(zip(prs.slides, expected), 1):
        shapes = {}
        for shape in slide.shapes:
            try:
                shapes[int(shape.shape_id)] = shape
            except (AttributeError, TypeError, ValueError):
                pass
        targets = [("body", page.get("body_shape_id"))]
        targets.extend(
            ("image", image.get("shape_id")) for image in page.get("images", [])
            if image.get("inserted") and image.get("shape_id") is not None
        )
        for kind, shape_id in targets:
            shape = shapes.get(shape_id)
            if shape is None:
                deviations.append({"page": page.get("page", index), "kind": f"{kind}_geometry_shape_missing"})
                continue
            try:
                left, top = int(shape.left), int(shape.top)
                width, height = int(shape.width), int(shape.height)
            except (AttributeError, TypeError, ValueError) as exc:
                deviations.append({
                    "page": page.get("page", index), "kind": f"{kind}_geometry_unavailable",
                    "reason": str(exc),
                })
                continue
            if left < 0 or top < 0 or width <= 0 or height <= 0 or left + width > slide_width or top + height > slide_height:
                deviations.append({
                    "page": page.get("page", index), "kind": f"{kind}_out_of_bounds",
                    "bounds_emu": {"left": left, "top": top, "width": width, "height": height},
                    "slide_size_emu": {"width": slide_width, "height": slide_height},
                })
    return deviations


def _source_text(source):
    if isinstance(source, str):
        return source.strip()
    if isinstance(source, dict):
        return ", ".join(f"{key}={value}" for key, value in source.items() if value not in (None, ""))
    if isinstance(source, list):
        return "; ".join(_source_text(item) for item in source if item)
    return ""


def _evidence_records(pages):
    return [{
        "page": page["page"],
        "title": page["title"],
        "figure_refs": page["figure_refs"],
        "source": page["source"],
        "source_text": _source_text(page["source"]),
        "verified": False,
        "verification_note": "结构映射已生成；科学准确性须由 Agent 对照原论文逐页核验后更新 verified",
    } for page in pages]


def _deck_output_path(value):
    path = Path(value)
    text = str(value)
    if path.is_dir() or text.endswith(("/", "\\")) or not path.suffix:
        return path / "deck.pptx"
    return path


def build_deck(outline_path, out_path, template_path=None, report_path=None, evidence_path=None):
    outline_path = Path(outline_path)
    out_path = _deck_output_path(out_path)
    template_path = Path(template_path) if template_path else None
    evidence_path = Path(evidence_path) if evidence_path else out_path.parent / "evidence_map.json"
    if template_path and template_path.resolve() == out_path.resolve():
        raise ValueError("build 不允许覆盖模板")
    if evidence_path.resolve() == out_path.resolve():
        raise ValueError("evidence_map 与 PPTX 输出路径不能相同")
    if template_path and not template_path.is_file():
        raise FileNotFoundError(f"模板 PPTX 不存在：{template_path}")
    pages = _normalize_build_pages(_load_json(outline_path))
    prs = _pptx_presentation(template_path) if template_path else _pptx_presentation()()
    removed = _remove_template_slides(prs) if template_path else 0
    expected, deviations = [], []

    for index, page in enumerate(pages, 1):
        layout, layout_record = _select_build_layout(prs, page)
        slide = prs.slides.add_slide(layout)
        title, body, title_fallback, body_fallback = _add_text(slide, prs, page)
        if page["notes"]:
            # 必须访问 notes_slide 创建部件；先检查 has_notes_slide 会导致新页备注永远不写入。
            frame = slide.notes_slide.notes_text_frame
            if frame is None:
                raise ValueError(f"第 {index} 页没有可写 notes_text_frame")
            frame.text = page["notes"]
        if not page["notes"].strip():
            deviations.append({"page": page["page"], "kind": "missing_notes"})
        if not _source_text(page["source"]):
            deviations.append({"page": page["page"], "kind": "missing_source"})
        images = []
        for image in page["images"]:
            resolved = Path(image["path"]).expanduser()
            if not resolved.is_absolute():
                resolved = outline_path.parent / resolved
            item = dict(image, resolved_path=str(resolved.resolve()), inserted=resolved.is_file())
            if not item["inserted"]:
                deviations.append({"page": page["page"], "kind": "missing_image", "path": image["path"]})
            images.append(item)
        _add_images(slide, prs, [item for item in images if item["inserted"]])
        expected.append({
            "page": page["page"], "layout": layout_record,
            "title": page["title"], "body": page["body"], "notes": page["notes"],
            "title_shape_id": int(title.shape_id), "body_shape_id": int(body.shape_id),
            "title_fallback": title_fallback, "body_fallback": body_fallback,
            "source": page["source"], "figure_refs": page["figure_refs"],
            "images": images, "inserted_image_count": sum(item["inserted"] for item in images),
        })

    out_path.parent.mkdir(parents=True, exist_ok=True)
    temp = out_path.with_name(out_path.stem + ".tmp-" + uuid.uuid4().hex + ".pptx")
    try:
        prs.save(str(temp))
        reopened = _pptx_presentation(temp)
        inspection = _inspect_presentation(reopened)
        if inspection["slide_count"] != len(expected):
            deviations.append({"kind": "slide_count", "expected": len(expected), "actual": inspection["slide_count"]})
        for index, page in enumerate(expected):
            if index >= inspection["slide_count"]:
                break
            actual = inspection["slides"][index]
            page["actual_text"] = actual["text"]
            page["actual_notes"] = actual["notes"]
            page["actual_image_count"] = actual["picture_count"]
            if page["title"] not in actual["text"]:
                deviations.append({"page": page["page"], "kind": "title_missing_after_reopen"})
            if page["body"] and not all(line in actual["text"] for line in page["body"].splitlines()):
                deviations.append({"page": page["page"], "kind": "body_missing_after_reopen"})
            if actual["notes"] != page["notes"]:
                deviations.append({
                    "page": page["page"], "kind": "notes_mismatch_after_reopen",
                    "expected": page["notes"], "actual": actual["notes"],
                })
            if actual["picture_count"] != page["inserted_image_count"]:
                deviations.append({"page": page["page"], "kind": "image_count_after_reopen"})
        # 用重开文件的真实 slide 尺寸检查本次正文/图片；模板背景和 layout/master 不参与。
        deviations.extend(_content_geometry_deviations(reopened, expected))
        os.replace(temp, out_path)
    finally:
        if temp.exists():
            temp.unlink()

    evidence = _evidence_records(pages)
    _write_json(evidence_path, evidence)
    report = {
        "ok": not deviations,
        "deck": str(out_path.resolve()),
        "sha256": _sha256(out_path),
        "outline": str(outline_path.resolve()),
        "template": str(template_path.resolve()) if template_path else None,
        "removed_template_slides": removed,
        "expected_slide_count": len(expected),
        "actual_slide_count": inspection["slide_count"],
        "slide_count": inspection["slide_count"],
        "reopened": True,
        "editable": True,
        "notes_pages": sum(bool(slide["notes"].strip()) for slide in inspection["slides"]),
        "evidence_map": str(evidence_path.resolve()),
        "evidence_map_count": len(evidence),
        "geometry_check": {
            "scope": "saved slide body/inserted images only; template backgrounds/layouts/masters excluded",
            "slide_size_emu": {"width": int(reopened.slide_width), "height": int(reopened.slide_height)},
        },
        "deviations": deviations,
        "pages": expected,
    }
    if report_path:
        _write_json(report_path, report)
    return report


def build_pptx(outline, template=None, out_path="out.pptx"):
    """兼容旧 Python 调用；返回 (ok, message)，不会写 result.json。"""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="paper-ppt-build-") as directory:
        outline_path = Path(directory) / "outline.json"
        _write_json(outline_path, outline)
        try:
            report = build_deck(outline_path, out_path, template)
            return report["ok"], str(report["deck"])
        except Exception as exc:
            return False, str(exc)


# ---------------------------------------------------------------------------
# 标准库 PPTX / PDF / PNG / evidence 核验；PDF 多后端均为本文件实现。
# ---------------------------------------------------------------------------


def _zip_slide_report(archive):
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
    presentation = ET.fromstring(archive.read("ppt/presentation.xml"))
    relationships = ET.fromstring(archive.read("ppt/_rels/presentation.xml.rels"))
    targets = {
        rel.attrib["Id"]: rel.attrib["Target"]
        for rel in relationships.findall("pr:Relationship", ns)
        if rel.attrib.get("Type", "").endswith("/slide")
    }
    slides = []
    for index, node in enumerate(presentation.findall("p:sldIdLst/p:sldId", ns), 1):
        rid = node.attrib.get("{%s}id" % ns["r"])
        if rid not in targets:
            raise ValueError(f"页面 {index} 的 relationship {rid} 无 slide target")
        part = posixpath.normpath(posixpath.join("ppt", targets[rid]))
        if part not in names:
            raise ValueError(f"页面部件不存在：{part}")
        root = ET.fromstring(archive.read(part))
        texts = [node.text or "" for node in root.findall(".//a:t", ns)]
        notes = []
        rel_name = posixpath.join(posixpath.dirname(part), "_rels", posixpath.basename(part) + ".rels")
        if rel_name in names:
            slide_rels = ET.fromstring(archive.read(rel_name))
            for rel in slide_rels.findall("pr:Relationship", ns):
                if rel.attrib.get("Type", "").endswith("/notesSlide"):
                    notes_part = posixpath.normpath(posixpath.join(posixpath.dirname(part), rel.attrib["Target"]))
                    if notes_part in names:
                        notes_root = ET.fromstring(archive.read(notes_part))
                        notes = [node.text or "" for node in notes_root.findall(".//a:t", ns)]
        slides.append({
            "index": index,
            "slide_id": int(node.attrib.get("id", index)),
            "partname": "/" + part,
            "text": "\n".join(texts),
            "notes": "\n".join(notes),
            "notes_chars": sum(len(text) for text in notes),
        })
    return slides


def _pdf_page_count(path):
    """pypdf → PyMuPDF → pdfinfo → 有限制的未压缩页对象扫描；失败关闭。"""
    attempts = []

    def failed(backend, reason):
        attempts.append({"backend": backend, "ok": False, "reason": str(reason)})

    try:
        from pypdf import PdfReader
    except ImportError as exc:
        failed("pypdf", exc)
    else:
        try:
            return {"ok": True, "page_count": len(PdfReader(str(path)).pages), "method": "pypdf", "attempts": attempts}
        except Exception as exc:
            failed("pypdf", exc)
    try:
        import fitz
    except ImportError as exc:
        failed("PyMuPDF", exc)
    else:
        try:
            with fitz.open(str(path)) as document:
                count = int(document.page_count)
            return {"ok": True, "page_count": count, "method": "PyMuPDF", "attempts": attempts}
        except Exception as exc:
            failed("PyMuPDF", exc)
    executable = shutil.which("pdfinfo")
    if executable:
        try:
            completed = subprocess.run([executable, str(path)], capture_output=True, text=True, timeout=60, check=False)
            match = re.search(r"^Pages:\s+(\d+)\s*$", completed.stdout, re.MULTILINE)
            if completed.returncode == 0 and match:
                return {"ok": True, "page_count": int(match.group(1)), "method": "pdfinfo", "attempts": attempts}
            failed("pdfinfo", completed.stderr.strip() or "退出失败或缺少 Pages")
        except (OSError, subprocess.SubprocessError) as exc:
            failed("pdfinfo", exc)
    else:
        failed("pdfinfo", "可执行文件不可用")
    limitation = "无 PDF 后端；仅扫描未压缩 /Type /Page，压缩对象流可能无法解析"
    try:
        data = Path(path).read_bytes()
        if not data.startswith(b"%PDF-"):
            raise ValueError("缺少 PDF 文件头")
        count = len(re.findall(rb"/Type\s*/Page(?![A-Za-z])", data))
        if count < 1:
            raise ValueError("未找到未压缩页对象")
        return {
            "ok": True, "page_count": count, "method": "stdlib-regex-uncompressed-page-objects",
            "attempts": attempts, "limitation": limitation,
        }
    except Exception as exc:
        failed("stdlib-regex", exc)
        return {
            "ok": False, "page_count": None, "method": "stdlib-regex-uncompressed-page-objects",
            "attempts": attempts, "limitation": limitation, "error": str(exc),
        }


def _pdf_report(path):
    data = Path(path).read_bytes()
    count = _pdf_page_count(path)
    return {
        "path": str(Path(path).resolve()), "exists": True,
        "header_ok": data.startswith(b"%PDF-"), "eof_ok": b"%%EOF" in data[-2048:],
        "encrypted": bool(re.search(rb"/Encrypt\b", data)),
        "page_count": count.get("page_count"), "page_count_ok": count.get("ok") is True,
        "page_count_method": count.get("method"), "page_count_attempts": count.get("attempts", []),
        "page_count_limitation": count.get("limitation"), "page_count_error": count.get("error"),
    }


def _png_report(paths):
    files = []
    for value in paths:
        path = Path(value)
        item = {"path": str(path.resolve()), "exists": path.is_file(), "valid": False}
        if path.is_file():
            try:
                data = path.read_bytes()
                if len(data) >= 33 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
                    width, height = struct.unpack(">II", data[16:24])
                    item.update(width=width, height=height, valid=width > 0 and height > 0 and data.rstrip().endswith(b"IEND\xaeB`\x82"))
            except (OSError, struct.error):
                pass
        files.append(item)
    return {"count": len(files), "valid_count": sum(item["valid"] for item in files), "files": files}


def _evidence_report(value, slide_count, required=False):
    issues, records = [], []
    path = None
    if isinstance(value, (str, os.PathLike)) and str(value):
        path = Path(value)
        if not path.is_file():
            issues.append(f"证据映射文件不存在：{value}")
        else:
            try:
                value = _load_json(path)
            except Exception as exc:
                issues.append(f"证据映射 JSON 无法读取：{exc}")
                value = None
    if isinstance(value, dict):
        value = value.get("pages", value.get("evidence_map"))
    if isinstance(value, list):
        records = value
    elif required and not issues:
        issues.append("缺页级证据映射")
    by_page = {}
    for index, item in enumerate(records):
        if not isinstance(item, dict):
            issues.append(f"evidence_map[{index}] 不是对象")
            continue
        page = item.get("page", item.get("slide"))
        if isinstance(page, bool) or not isinstance(page, int):
            issues.append(f"evidence_map[{index}] 缺整数 page")
            continue
        if page in by_page:
            issues.append(f"证据映射 page {page} 重复")
        by_page[page] = item
        if not _source_text(item.get("source", item.get("source_text"))):
            issues.append(f"证据映射 page {page} 缺 source")
        if "verified" in item and not isinstance(item["verified"], bool):
            issues.append(f"证据映射 page {page} verified 必须是 JSON 布尔值")
        elif required and item.get("verified") is not True:
            issues.append(f"证据映射 page {page} 尚未对照原论文核验（verified 必须为 true）")
    if slide_count:
        missing = [page for page in range(1, slide_count + 1) if page not in by_page]
        extra = sorted(page for page in by_page if page < 1 or page > slide_count)
        if missing:
            issues.append(f"证据映射未覆盖页面：{missing}")
        if extra:
            issues.append(f"证据映射含越界页面：{extra}")
    return {
        "path": str(path.resolve()) if path and path.is_file() else None,
        "count": len(records), "covered_pages": sorted(by_page), "issues": issues,
        "structure_ok": not issues and (bool(records) or not required),
        "scientific_accuracy_certified": False,
        "note": "仅核对映射结构/覆盖；来源与科学结论仍须对照原论文核验",
    }


def verify_artifacts(
    deck, pdf=None, png_paths=None, png_dir=None, evidence_map=None,
    expected_slides=None, max_pages=None, require_pdf=False, require_png=False,
    require_notes=False, require_evidence=False,
):
    deck = Path(deck)
    issues = []
    report = {
        "deck": {"path": str(deck.resolve()), "exists": deck.is_file()},
        "python_pptx_available": False, "reopen_backend": None, "reopened": False,
        "slides": [], "slide_count": 0, "issues": issues,
        "visual_qc": False, "visual_qc_reason": "结构核验不替代逐页视觉检查",
    }
    if not deck.is_file():
        issues.append(f"PPTX 不存在：{deck}")
    else:
        report["deck"]["sha256"] = _sha256(deck)
        try:
            with zipfile.ZipFile(deck, "r") as archive:
                bad = archive.testzip()
                report["deck"]["zip_test_ok"] = bad is None
                if bad:
                    issues.append(f"PPTX ZIP CRC 失败：{bad}")
                slides = _zip_slide_report(archive)
                report.update(slides=slides, slide_count=len(slides), reopened=True, reopen_backend="stdlib-zip-xml")
        except Exception as exc:
            report["deck"]["zip_test_ok"] = False
            issues.append(f"PPTX 重开/ZIP/XML 核验失败：{exc}")
        try:
            prs = _pptx_presentation(deck)
            inspected = _inspect_presentation(prs)
            report["python_pptx_available"] = True
            report["reopened"] = True
            report["reopen_backend"] = "python-pptx+stdlib-zip-xml"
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
    report["editable"] = bool(report["reopened"] and report["deck"].get("zip_test_ok") is True and count)
    if expected_slides is not None and count != expected_slides:
        issues.append(f"页数不符：期望 {expected_slides}，实际 {count}")
    if max_pages is not None and count > max_pages:
        issues.append(f"页数 {count} 超上限 {max_pages}")
    if require_notes:
        missing = [slide["index"] for slide in report["slides"] if not slide.get("notes", "").strip()]
        if missing:
            issues.append(f"以下页面缺备注：{missing}")
        repeated = [
            slide["index"] for slide in report["slides"]
            if _notes_repeat_visible_text(slide.get("notes", ""), str(slide.get("text", "")).splitlines())
        ]
        if repeated:
            issues.append(f"以下页面备注完整或不完整重复页面文字：{repeated}")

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
            if not pdf_report["page_count_ok"]:
                issues.append(f"PDF 无法取得页数：{pdf_report.get('page_count_error') or '解析后端失败'}")
            elif count and pdf_report["page_count"] != count:
                issues.append(f"PDF 页数 {pdf_report['page_count']} 与 PPTX 页数 {count} 不符")
    elif require_pdf:
        issues.append("要求 PDF，但未提供 PDF 路径")
    report["pdf"] = pdf_report

    paths = list(png_paths or [])
    if png_dir:
        directory = Path(png_dir)
        if directory.is_dir():
            paths.extend(str(path) for path in sorted(directory.glob("*.png")))
        else:
            issues.append(f"PNG 目录不存在：{directory}")
    paths = list(dict.fromkeys(str(path) for path in paths))
    png_report = _png_report(paths) if paths else {"count": 0, "valid_count": 0, "files": []}
    if require_png and not paths:
        issues.append("要求逐页 PNG，但未提供 PNG 文件或目录")
    if paths:
        if png_report["valid_count"] != png_report["count"]:
            issues.append("存在无效 PNG（签名/IHDR/IEND/尺寸检查失败）")
        if count and png_report["count"] != count:
            issues.append(f"PNG 数量 {png_report['count']} 与 PPTX 页数 {count} 不符")
    report["png"] = png_report
    report["evidence"] = _evidence_report(evidence_map, count, require_evidence)
    issues.extend(report["evidence"]["issues"])

    pdf_ok = bool(
        pdf_report and pdf_report.get("exists") and pdf_report.get("header_ok") and pdf_report.get("eof_ok")
        and not pdf_report.get("encrypted") and pdf_report.get("page_count_ok") and count
        and pdf_report.get("page_count") == count
    )
    png_ok = bool(count and paths and png_report["count"] == count and png_report["valid_count"] == count)
    report["render_ok"] = bool(report["reopened"] and report["deck"].get("zip_test_ok") is True and pdf_ok and png_ok)
    report["matches_pptx"] = report["render_ok"]
    report["match_level"] = "结构、PDF 页数、PNG 数量匹配；不等于逐页视觉一致"
    report["ok"] = not issues
    return report


# ---------------------------------------------------------------------------
# result contract 与 finalize。保留 draft 的所有原字段，不生成虚构内容。
# ---------------------------------------------------------------------------


_CONTRACT_KEYS = {
    "required_fields", "fields", "required", "requires", "artifacts", "required_artifacts",
    "required_files", "required_outputs", "deliverables", "outputs", "files", "require_pptx",
    "require_pdf", "require_png", "require_notes", "require_evidence", "pptx", "pdf", "png",
    "deck", "export", "evidence_map", "slide_count", "max_pages", "page_limit", "max_slides",
    "slide_limit", "slides", "audience", "duration", "language", "format",
}


def _items(value):
    if isinstance(value, str):
        return [(value, True)]
    if isinstance(value, list):
        result = []
        for item in value:
            if isinstance(item, str):
                result.append((item, True))
            elif isinstance(item, dict) and item.get("required") is not False:
                name = next((item.get(key) for key in ("name", "field", "type", "artifact", "path") if item.get(key)), None)
                if isinstance(name, str):
                    result.append((name, item))
        return result
    if isinstance(value, dict):
        return [
            (str(key), spec) for key, spec in value.items()
            if spec is not False and not (isinstance(spec, dict) and spec.get("required") is False)
        ]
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


def _normalize_artifact(name):
    lowered = name.lower().strip()
    if lowered in ("deck", "pptx") or "pptx" in lowered or "presentation" in lowered or lowered.endswith(".pptx"):
        return "pptx"
    if lowered in ("pdf", "export") or "pdf" in lowered or lowered.endswith(".pdf"):
        return "pdf"
    if lowered in ("png", "pngs", "images") or "png" in lowered or "preview" in lowered or lowered.endswith(".png"):
        return "png"
    if "evidence" in lowered:
        return "evidence_map"
    if lowered in ("result", "result.json"):
        return "result"
    return lowered


def _contract_requirements(contract):
    if not isinstance(contract, dict) or not contract or not (_CONTRACT_KEYS & set(contract)):
        raise ValueError("output_contract 缺失或含无可识别字段；需人工按原契约补齐，不能默认 success")
    fields, artifacts = set(), set()
    for key in ("required_fields", "fields"):
        fields.update(name for name, _ in _items(contract.get(key)))
    for name, _ in _items(contract.get("required", contract.get("requires"))):
        normalized = name.lower().lstrip(".")
        if normalized in ("pptx", "deck", "pdf", "png", "pngs", "evidence_map"):
            artifacts.add(normalized)
        else:
            fields.add(name)
    for key in ("artifacts", "required_artifacts", "required_files", "required_outputs", "deliverables", "outputs", "files"):
        artifacts.update(name for name, _ in _items(contract.get(key)))
    for key in ("pptx", "pdf", "png", "deck", "export", "evidence_map"):
        if key in contract and contract[key] is not False:
            artifacts.add(key)
    for key, artifact in (("require_pptx", "pptx"), ("require_pdf", "pdf"), ("require_png", "png"), ("require_evidence", "evidence_map")):
        if _strict_bool(contract.get(key)) is True:
            artifacts.add(artifact)
    return fields, artifacts


def _artifact_paths(result, kind):
    candidates = {
        "pptx": ["deck.path", "artifacts.pptx", "artifacts.deck", "pptx", "pptx_path"],
        "pdf": ["export.path", "export.pdf", "artifacts.pdf", "pdf", "pdf_path"],
        "png": ["export.pngs", "export.png_dir", "render.pngs", "render.png_dir", "artifacts.png", "png_dir"],
        "evidence_map": ["evidence_map_path", "evidence_map.path", "artifacts.evidence_map", "evidence_map", "evidence_path"],
    }
    return [_get_path(result, key) for key in candidates.get(kind, [kind, f"artifacts.{kind}"])]


def _slide_bounds(contract):
    """返回 (精确页数或 None, 最大页数或 None)，兼容常见契约别名。"""
    expected = contract.get("slide_count")
    if isinstance(expected, dict):
        spec = expected
        expected = spec.get("exact", spec.get("value"))
        maximum = spec.get("max", spec.get("maximum"))
    else:
        maximum = None
    if isinstance(expected, bool) or not isinstance(expected, int):
        expected = None
    if maximum is None:
        maximum = next((contract.get(key) for key in ("max_pages", "page_limit", "max_slides", "slide_limit") if key in contract), None)
    slides = contract.get("slides")
    if isinstance(slides, dict):
        if expected is None:
            candidate = slides.get("exact", slides.get("count"))
            expected = candidate if isinstance(candidate, int) and not isinstance(candidate, bool) else expected
        if maximum is None:
            maximum = slides.get("max", slides.get("maximum"))
    elif isinstance(slides, int) and not isinstance(slides, bool) and expected is None:
        expected = slides
    if isinstance(maximum, bool) or not isinstance(maximum, int):
        maximum = None
    return expected, maximum


def finalize_result(case_path, draft_path, output_path):
    case, draft = _load_json(case_path), _load_json(draft_path)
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
        contract_recognized = True
    except ValueError as exc:
        issues.append(str(exc))
        required_fields, raw_artifacts = set(), set()
        contract_recognized = False
    artifacts = {_normalize_artifact(name) for name in raw_artifacts}
    # 本题交付硬门：PPTX、实际 PDF/逐页 PNG、逐页证据与 notes 始终需要。
    artifacts.update(("pptx", "pdf", "png", "evidence_map"))
    required_fields.update(("case_id", "status", "narrative", "outline"))
    for field in sorted(required_fields):
        if _missing(_get_path(result, field)):
            issues.append(f"缺 output_contract 必填字段或字段为空：{field}")
    narrative = result.get("narrative")
    if isinstance(narrative, dict):
        for field in ("question", "method", "evidence", "conclusion", "limitations"):
            if _missing(narrative.get(field)):
                issues.append(f"narrative.{field} 缺失或为空")
    else:
        issues.append("narrative 必须是对象")
    outline = result.get("outline")
    if not isinstance(outline, list) or not outline:
        issues.append("outline 必须是非空页级数组")
    for artifact in sorted(artifacts):
        if artifact == "result":
            continue
        if not any(not _missing(value) for value in _artifact_paths(result, artifact)):
            issues.append(f"缺 {artifact} 产物字段/路径")

    for artifact in sorted(artifacts - {"result", "pptx", "pdf", "png", "evidence_map"}):
        value = next((v for v in _artifact_paths(result, artifact) if not _missing(v)), None)
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, str) and not Path(item).is_file():
                issues.append(f"契约产物 {artifact} 文件不存在：{item}")

    deck_value = next((v for v in _artifact_paths(result, "pptx") if isinstance(v, str) and v), None)
    pdf_value = next((v for v in _artifact_paths(result, "pdf") if isinstance(v, str) and v), None)
    png_value = next((v for v in _artifact_paths(result, "png") if not _missing(v)), None)
    png_paths, png_dir = [], None
    if isinstance(png_value, str):
        if png_value.lower().endswith(".png"):
            png_paths = [png_value]
        else:
            png_dir = png_value
    elif isinstance(png_value, list):
        png_paths = [str(item) for item in png_value]
    evidence_value = next((v for v in _artifact_paths(result, "evidence_map") if not _missing(v)), None)
    contract = case.get("output_contract") if isinstance(case.get("output_contract"), dict) else {}
    expected, max_pages = _slide_bounds(contract)
    deck_info = result.get("deck") if isinstance(result.get("deck"), dict) else {}
    declared = deck_info.get("slide_count")
    if declared is not None:
        if isinstance(declared, bool) or not isinstance(declared, int):
            issues.append("deck.slide_count 已声明但不是整数")
        elif expected is not None and declared != expected:
            issues.append(f"deck.slide_count={declared} 与 output_contract.slide_count={expected} 不符")
        elif expected is None:
            expected = declared

    if deck_value:
        try:
            verification = verify_artifacts(
                deck_value, pdf=pdf_value, png_paths=png_paths, png_dir=png_dir,
                evidence_map=evidence_value, expected_slides=expected, max_pages=max_pages,
                require_pdf=True, require_png=True, require_notes=True, require_evidence=True,
            )
        except Exception as exc:
            verification = {"ok": False, "reopened": False, "render_ok": False, "matches_pptx": False, "issues": [f"产物核验异常：{type(exc).__name__}: {exc}"]}
    else:
        verification = {"ok": False, "reopened": False, "render_ok": False, "matches_pptx": False, "issues": ["无 deck 路径，无法重开 PPTX"]}
    issues.extend(verification.get("issues", []))
    if isinstance(outline, list) and verification.get("slide_count") and len(outline) != verification["slide_count"]:
        issues.append(f"outline 页数 {len(outline)} 与 PPTX 页数 {verification['slide_count']} 不符")
    if verification.get("editable") is not True:
        issues.append("PPTX 未通过可编辑包结构核验")

    # 用实测覆盖自报，不让 stale slide_count/render_ok 进入最终 JSON。
    if isinstance(result.get("deck"), dict):
        if verification.get("slide_count") is not None:
            result["deck"]["slide_count"] = verification.get("slide_count", 0)
        result["deck"]["editable"] = verification.get("editable") is True
    if isinstance(result.get("export"), dict):
        result["export"]["render_ok"] = verification.get("render_ok") is True
    for container_name, container in (("result", result), ("export", result.get("export") if isinstance(result.get("export"), dict) else {})):
        for field in ("render_ok", "visual_qc", "matches_pptx"):
            original = draft.get(field) if container_name == "result" else (draft.get("export", {}).get(field) if isinstance(draft.get("export"), dict) else None)
            if field not in container and original is None:
                continue
            if original is not None and not isinstance(original, bool):
                issues.append(f"{container_name}.{field} 必须是布尔值")
            elif original is True and verification.get(field) is not True:
                issues.append(f"{container_name}.{field}=true 未通过独立核验")
    result["verification"] = verification
    result["output_contract_recognized"] = contract_recognized
    issues = list(dict.fromkeys(issues))
    requested = result.get("status")
    if issues:
        result["status"] = requested if requested in ("unable_to_judge", "refused") else "partial"
        result["status_reason"] = "；".join(issues)
    else:
        if requested == "success":
            result.pop("status_reason", None)
        else:
            if requested not in ("partial", "unable_to_judge", "refused"):
                result["status"] = "partial"
                result["status_reason"] = "草稿未显式声明 success，不能默认成功"
            elif not result.get("status_reason"):
                result["status_reason"] = f"草稿状态为 {requested}"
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
    parser = argparse.ArgumentParser(description="论文转学术 PPT：构建、渲染核验与 finalize")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate")
    p.add_argument("json")
    p.add_argument("--max-points", type=int, default=5)
    p.add_argument("--max-pages", type=int, default=20)
    p = sub.add_parser("evidence")
    p.add_argument("json")
    p.add_argument("--paper", required=True)
    p = sub.add_parser("check")
    p.add_argument("json")
    p.add_argument("--paper", required=True)
    p = sub.add_parser("build")
    p.add_argument("json", nargs="?", help="outline.json（兼容旧位置参数）")
    p.add_argument("--outline", help="outline.json；与位置参数二选一")
    p.add_argument("--template")
    p.add_argument("-o", "--out", default="out.pptx", help="PPTX 文件或输出目录")
    p.add_argument("--report")
    p.add_argument("--evidence-out")
    p = sub.add_parser("verify-artifacts")
    p.add_argument("--deck", required=True)
    p.add_argument("--pdf")
    p.add_argument("--png", action="append", default=[])
    p.add_argument("--png-dir")
    p.add_argument("--evidence-map")
    p.add_argument("--expected-slides", type=int)
    p.add_argument("--max-pages", type=int)
    p.add_argument("--require-pdf", action="store_true")
    p.add_argument("--require-png", action="store_true")
    p.add_argument("--require-notes", action="store_true")
    p.add_argument("--require-evidence", action="store_true")
    p.add_argument("--out")
    p = sub.add_parser("finalize")
    p.add_argument("--case", required=True)
    p.add_argument("--draft", required=True)
    p.add_argument("--output", required=True)
    args = parser.parse_args(argv)

    try:
        if args.cmd != "finalize":
            for attr in ("out", "report", "evidence_out"):
                value = getattr(args, attr, None)
                if value and Path(value).name.lower() == "result.json":
                    raise ValueError("普通命令不得写 result.json；只有 finalize 可以写最终 JSON")
        if args.cmd == "validate":
            result = validate_outline(_load_json(args.json), args.max_points, args.max_pages)
        elif args.cmd == "evidence":
            result = check_evidence(_load_json(args.json), _load_json(args.paper))
        elif args.cmd == "check":
            result = check_outline(_load_json(args.json), _load_json(args.paper))
        elif args.cmd == "build":
            if bool(args.json) == bool(args.outline):
                raise ValueError("build 需要且只能提供一个 outline：位置参数 json 或 --outline")
            result = build_deck(args.outline or args.json, args.out, args.template, args.report, args.evidence_out)
        elif args.cmd == "verify-artifacts":
            result = verify_artifacts(
                args.deck, pdf=args.pdf, png_paths=args.png, png_dir=args.png_dir,
                evidence_map=args.evidence_map, expected_slides=args.expected_slides,
                max_pages=args.max_pages, require_pdf=args.require_pdf,
                require_png=args.require_png, require_notes=args.require_notes,
                require_evidence=args.require_evidence,
            )
            if args.out:
                _write_json(args.out, result)
        elif args.cmd == "finalize":
            result = finalize_result(args.case, args.draft, args.output)
        else:
            raise ValueError(f"未知命令：{args.cmd}")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if args.cmd in ("build", "verify-artifacts") and result.get("ok") is False:
            return 1
        if args.cmd in ("validate", "evidence", "check") and not result.get("valid", result.get("consistent", True)):
            return 1
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc), "error_type": type(exc).__name__, "command": args.cmd}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
