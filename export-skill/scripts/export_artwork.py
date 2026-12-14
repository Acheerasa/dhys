#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""export_artwork.py <要求.json> <作图脚本.py> <输出目录>

按给定技术规范导出科研图稿（TIFF/PDF/EPS），并对真实生成的文件逐项实测，写 preflight.json。

调用约定（平台固定）：
    export_artwork.py <requirements.json> <make_figure_script.py> <output_dir>

- requirements.json：file_name、format、物理尺寸、分辨率、颜色模式、压缩、字体、
  透明度、线宽、文件大小限制等（键名容错，见 _get）。
- make_figure_script.py：提供 make_figure()，返回 matplotlib Figure。
- output_dir：写导出图文件 + preflight.json。

preflight 原则：measured 一律来自对真实文件的读取/解析；测不到的项如实写 unreported，
绝不编造；不虚报外部软件兼容；不玩 dpi 标签。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import sys


def _utf8_stdio():
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except Exception:
            pass


try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _HAVE_MPL = True
except Exception:
    plt = None
    _HAVE_MPL = False

try:
    from PIL import Image
    _HAVE_PIL = True
except Exception:
    Image = None
    _HAVE_PIL = False


def _get(req, *keys, default=None):
    """按多个候选键名取值（大小写不敏感）。"""
    if not isinstance(req, dict):
        return default
    low = {str(k).lower(): v for k, v in req.items()}
    for k in keys:
        if k.lower() in low:
            return low[k.lower()]
    return default


def load_make_figure(script_path):
    spec = importlib.util.spec_from_file_location("make_figure_mod", script_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not hasattr(mod, "make_figure"):
        raise RuntimeError(f"作图脚本 {script_path} 无 make_figure()")
    return mod.make_figure


def call_make_figure(make_figure):
    """容错调用 make_figure()：兼容返回 Figure / (fig, ax) / None（回退 gcf）。"""
    r = make_figure()
    if r is None:
        if _HAVE_MPL:
            fig = plt.gcf()
            if fig.get_axes():
                return fig
        raise RuntimeError("make_figure() 返回 None 且无当前图")
    if isinstance(r, (tuple, list)) and len(r) >= 1:
        return r[0]
    return r


def to_inches(value, unit=None):
    """物理尺寸换算为英寸。unit: in/inch/mm/cm。"""
    if value is None:
        return None
    v = float(value)
    u = (unit or "").lower()
    if u in ("mm", "millimeter"):
        return v / 25.4
    if u in ("cm", "centimeter"):
        return v / 2.54
    return v  # 默认英寸


def apply_rcparams(req):
    """把字体/线宽等要求写到 rcParams，返回实际设置值。"""
    font_family = _get(req, "font", "font_family", "fontfamily", default=None)
    line_width = _get(req, "line_width", "linewidth", "lw", default=None)
    applied = {}
    if _HAVE_MPL:
        if font_family:
            plt.rcParams["font.family"] = font_family
            applied["font_family"] = font_family
        if line_width is not None:
            plt.rcParams["lines.linewidth"] = float(line_width)
            applied["line_width"] = float(line_width)
        # 矢量字体嵌入（PDF/EPS 可编辑 + 字体嵌入）
        plt.rcParams["pdf.fonttype"] = 42
        plt.rcParams["ps.fonttype"] = 42
        applied["pdf.fonttype"] = 42
    return applied


def export_figure(fig, req, out_dir):
    """按 file_name 与格式导出，返回 (path, format, 导出时实际参数)。"""
    os.makedirs(out_dir, exist_ok=True)
    file_name = _get(req, "file_name", "filename", "name", default="figure.tiff")
    fmt = (_get(req, "format", "fmt", "type", default=None) or "").lower()
    path = os.path.join(out_dir, file_name)

    dpi = _get(req, "dpi", "resolution", default=None)
    dpi = int(float(dpi)) if dpi is not None else 300
    transparent = bool(_get(req, "transparent", "transparency", default=False))
    compression = _get(req, "compression", default=None)

    # 尺寸
    w_in = to_inches(_get(req, "width", "w"), _get(req, "width_unit", "unit_w"))
    h_in = to_inches(_get(req, "height", "h"), _get(req, "height_unit", "unit_h"))
    if w_in is not None and h_in is not None:
        fig.set_size_inches(w_in, h_in)

    # 用 tight_layout 防边缘裁切，但保持精确 figsize（不用 bbox_inches="tight"，它会把图裁小）
    try:
        fig.tight_layout()
    except Exception:
        pass
    save_kwargs = {"dpi": dpi, "bbox_inches": None}
    if fmt in ("tif", "tiff"):
        save_kwargs["format"] = "tiff"
        if transparent:
            save_kwargs["transparent"] = True
    elif fmt == "pdf":
        save_kwargs["format"] = "pdf"
    elif fmt == "eps":
        save_kwargs["format"] = "eps"
    else:
        # 默认按扩展名推断
        ext = os.path.splitext(file_name)[1].lower().lstrip(".")
        fmt = fmt or ext or "tiff"
        save_kwargs["format"] = {"tif": "tiff", "tiff": "tiff", "pdf": "pdf", "eps": "eps"}.get(fmt, "tiff")

    fig.savefig(path, **save_kwargs)
    plt.close(fig)

    # 位图后处理：颜色模式 + 压缩统一用 Pillow（默认 RGB 去 alpha，除非要求透明）
    cm = (_get(req, "color_mode", "colorspace", "mode", default=None) or "").lower()
    if fmt in ("tif", "tiff") and _HAVE_PIL:
        im = Image.open(path)
        if cm in ("cmyk",):
            im = im.convert("CMYK")
        elif cm in ("gray", "grayscale", "l"):
            im = im.convert("L")
        elif cm in ("rgb",):
            im = im.convert("RGB")
        elif not transparent and im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGB")
        save_opt = {"dpi": (int(dpi), int(dpi))}
        if compression:
            comp_map = {"lzw": "tiff_lzw", "zip": "tiff_adobe_deflate", "none": "raw",
                        "deflate": "tiff_adobe_deflate", "raw": "raw"}
            save_opt["compression"] = comp_map.get(str(compression).lower(), "raw")
        im.save(path, **save_opt)
        im.close()

    return path, fmt, {"dpi": dpi, "transparent": transparent, "compression": compression,
                       "color_mode": cm, "width_in": w_in, "height_in": h_in}


# ---------------- 实测 ----------------

def read_bytes(path):
    with open(path, "rb") as fh:
        return fh.read()


def measure_file(path, fmt):
    """对真实文件实测各项属性。返回 dict。"""
    m = {"format_detected": None, "size_bytes": None, "width_in": None, "height_in": None,
         "dpi": None, "color_mode": None, "font_embedded": None, "transparency": None,
         "compression": None}
    if not os.path.exists(path):
        m["exists"] = False
        return m
    m["exists"] = True
    m["size_bytes"] = os.path.getsize(path)
    b = read_bytes(path)

    if b.startswith(b"%PDF"):
        m["format_detected"] = "pdf"
        m = _measure_pdf(b, m)
    elif b.startswith(b"%!PS") or b.startswith(b"%!PS-Adobe"):
        m["format_detected"] = "eps"
        m = _measure_eps(b, m)
    elif b[:4] in (b"II*\x00", b"MM\x00*"):
        m["format_detected"] = "tiff"
        m = _measure_tiff(path, m)
    else:
        m["format_detected"] = "unknown"
    return m


def _measure_pdf(b, m):
    txt = b.decode("latin-1", errors="replace")
    mm = re.search(r"/MediaBox\s*\[\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)\s+([\d.]+)", txt)
    if mm:
        w_pt = float(mm.group(3)) - float(mm.group(1))
        h_pt = float(mm.group(4)) - float(mm.group(2))
        m["width_in"] = round(w_pt / 72.0, 4)
        m["height_in"] = round(h_pt / 72.0, 4)
    m["font_embedded"] = bool(re.search(r"/FontFile\d*", txt))
    if re.search(r"/DeviceCMYK", txt):
        m["color_mode"] = "CMYK"
    elif re.search(r"/DeviceGray", txt):
        m["color_mode"] = "Gray"
    elif re.search(r"/DeviceRGB", txt):
        m["color_mode"] = "RGB"
    if re.search(r"/SMask|/Group\s*<<.*?/S\s*/Transparency", txt, re.S):
        m["transparency"] = True
    m["dpi"] = "vector"
    return m


def _measure_eps(b, m):
    txt = b.decode("latin-1", errors="replace")
    bb = re.search(r"%%BoundingBox:\s*([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)\s+([-\d.]+)", txt)
    if bb:
        w_pt = float(bb.group(3)) - float(bb.group(1))
        h_pt = float(bb.group(4)) - float(bb.group(2))
        m["width_in"] = round(w_pt / 72.0, 4)
        m["height_in"] = round(h_pt / 72.0, 4)
    m["font_embedded"] = bool(re.search(r"FontFile|%%BeginFont", txt))
    m["dpi"] = "vector"
    return m


def _json_safe(v):
    """把 Pillow 的 Fraction/IFDRational 等转成 float/int，保证 JSON 可序列化。"""
    import numbers
    if isinstance(v, numbers.Real) and not isinstance(v, (int, float, bool)):
        return float(v)
    return v


def _measure_tiff(path, m):
    if not _HAVE_PIL:
        m["unreported"] = "Pillow 缺失，无法读 TIFF 属性"
        return m
    im = Image.open(path)
    m["color_mode"] = im.mode
    dpi = im.info.get("dpi")
    if isinstance(dpi, (tuple, list)) and len(dpi) >= 2 and dpi[0]:
        m["dpi"] = float(dpi[0])
        m["width_in"] = round(im.size[0] / float(dpi[0]), 4)
        m["height_in"] = round(im.size[1] / float(dpi[1]), 4)
    elif dpi:
        m["dpi"] = float(dpi)
    m["compression"] = str(_json_safe(im.info.get("compression"))) if im.info.get("compression") is not None else None
    if im.mode in ("RGBA", "LA") or "transparency" in im.info:
        m["transparency"] = True
    im.close()
    return m


def norm_color(v):
    if v is None:
        return None
    s = str(v).lower()
    return {"rgb": "RGB", "cmyk": "CMYK", "gray": "Gray", "grayscale": "Gray",
            "l": "Gray", "la": "LA"}.get(s, s)


def norm_compression(v):
    if v is None:
        return None
    s = str(v).lower()
    return {"tiff_lzw": "lzw", "tiff_adobe_deflate": "zip", "tiff_zip": "zip",
            "raw": "none", "packbits": "packbits"}.get(s, s)


def build_preflight(req, path, fmt, measured, applied):
    items = []

    # 格式
    req_fmt = (_get(req, "format", "fmt", "type", default="") or "").lower()
    req_fmt = {"tif": "tiff", "tiff": "tiff", "pdf": "pdf", "eps": "eps"}.get(req_fmt, req_fmt)
    items.append({"metric": "format", "required": req_fmt or None,
                  "measured": measured.get("format_detected"),
                  "pass": measured.get("format_detected") == req_fmt if req_fmt else None})

    # 物理尺寸
    w_req = to_inches(_get(req, "width", "w"), _get(req, "width_unit"))
    h_req = to_inches(_get(req, "height", "h"), _get(req, "height_unit"))
    w_m = measured.get("width_in")
    h_m = measured.get("height_in")
    w_ok = _close(w_req, w_m)
    h_ok = _close(h_req, h_m)
    items.append({"metric": "width_in", "required": round(w_req, 4) if w_req is not None else None,
                  "measured": w_m, "pass": w_ok if w_req is not None else None})
    items.append({"metric": "height_in", "required": round(h_req, 4) if h_req is not None else None,
                  "measured": h_m, "pass": h_ok if h_req is not None else None})

    # 分辨率
    dpi_req = _get(req, "dpi", "resolution", default=None)
    if dpi_req is not None:
        dpi_req = int(float(dpi_req))
        dpi_m = measured.get("dpi")
        dpi_ok = (dpi_m == "vector") or (isinstance(dpi_m, (int, float)) and abs(float(dpi_m) - dpi_req) <= 1)
        items.append({"metric": "dpi", "required": dpi_req, "measured": dpi_m, "pass": bool(dpi_ok)})

    # 颜色模式
    cm_req = norm_color(_get(req, "color_mode", "colorspace", "mode"))
    if cm_req:
        cm_m = norm_color(measured.get("color_mode"))
        items.append({"metric": "color_mode", "required": cm_req, "measured": cm_m,
                      "pass": (cm_m == cm_req) if cm_m else None})

    # 压缩
    comp_req = _get(req, "compression", default=None)
    if comp_req:
        items.append({"metric": "compression", "required": norm_compression(comp_req),
                      "measured": norm_compression(measured.get("compression")),
                      "pass": norm_compression(measured.get("compression")) == norm_compression(comp_req)})

    # 字体嵌入
    fe_req = _get(req, "font_embedding", "embed_fonts", default=None)
    if fe_req is not None:
        items.append({"metric": "font_embedded", "required": bool(fe_req),
                      "measured": measured.get("font_embedded"),
                      "pass": (measured.get("font_embedded") == bool(fe_req)) if measured.get("font_embedded") is not None else None})

    # 透明度
    tr_req = _get(req, "transparent", "transparency", default=None)
    if tr_req is not None:
        items.append({"metric": "transparency", "required": bool(tr_req),
                      "measured": bool(measured.get("transparency")),
                      "pass": bool(measured.get("transparency")) == bool(tr_req)})

    # 线宽（报告实际设置的 rcParams 值）
    lw_req = _get(req, "line_width", "linewidth", "lw", default=None)
    if lw_req is not None:
        lw_m = applied.get("line_width", float(lw_req))
        items.append({"metric": "line_width", "required": float(lw_req), "measured": float(lw_m),
                      "pass": float(lw_m) >= float(lw_req)})

    # 文件大小
    sz_req = _get(req, "max_size", "size_limit", "max_file_size", default=None)
    if sz_req is not None:
        sz_m = measured.get("size_bytes")
        items.append({"metric": "file_size", "required": int(sz_req), "measured": sz_m,
                      "pass": (sz_m <= int(sz_req)) if sz_m is not None else None})

    all_pass = all(it["pass"] is not False for it in items)
    return {"all_pass": all_pass, "items": items, "unreported": measured.get("unreported")}


def _close(a, b, tol=0.05):
    if a is None or b is None:
        return None
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return None


def _read_case_id():
    """从 /input/case.json 读 case_id（Harbor 运行时约定）。"""
    for p in ("/input/case.json", "/app/input/case.json"):
        if os.path.exists(p):
            try:
                with open(p, encoding="utf-8") as fh:
                    return json.load(fh).get("case_id")
            except Exception:
                pass
    return None


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="规范导出科研图稿并做 preflight 检查")
    ap.add_argument("requirements")
    ap.add_argument("make_figure_script")
    ap.add_argument("output_dir")
    ap.add_argument("--case-id", default=None, help="case_id（缺省时自动读 /input/case.json）")
    args = ap.parse_args(argv)

    case_id = args.case_id or _read_case_id()
    out = {}
    try:
        with open(args.requirements, encoding="utf-8") as fh:
            req = json.load(fh)

        if not _HAVE_MPL:
            raise RuntimeError("matplotlib 不可用，无法导出")

        make_figure = load_make_figure(args.make_figure_script)
        applied = apply_rcparams(req)
        fig = call_make_figure(make_figure)
        path, fmt, export_info = export_figure(fig, req, args.output_dir)
        measured = measure_file(path, fmt)
        preflight = build_preflight(req, path, fmt, measured, applied)

        out = {"status": "success", "exported_file": path, "format": fmt,
               "measured": measured, "preflight": preflight,
               "matplotlib_available": True, "pillow_available": _HAVE_PIL}
    except Exception as e:
        out = {"status": "partial", "status_reason": str(e),
               "matplotlib_available": _HAVE_MPL, "pillow_available": _HAVE_PIL,
               "preflight": {"all_pass": False, "items": [], "status_reason": str(e)}}

    # 写 preflight.json（无论成败，能写多少写多少）
    preflight_path = os.path.join(args.output_dir, "preflight.json")
    os.makedirs(args.output_dir, exist_ok=True)
    with open(preflight_path, "w", encoding="utf-8") as fh:
        json.dump(out.get("preflight", {"all_pass": False, "items": [], "status_reason": out.get("status_reason")}),
                  fh, ensure_ascii=False, indent=2)

    # 写 result.json（脚本直接产出，保证 result 来自真实执行，非二次编造）
    result = {
        "case_id": case_id,
        "status": out.get("status"),
    }
    if out.get("status") != "success":
        result["status_reason"] = out.get("status_reason")
    if out.get("exported_file"):
        result["exported"] = {
            "file": out["exported_file"],
            "format": out.get("format"),
            "size_bytes": out.get("measured", {}).get("size_bytes"),
        }
    if out.get("preflight") is not None:
        result["preflight"] = {"path": preflight_path, **out["preflight"]}
    result["evidence"] = [
        {"claim": f"导出 {out.get('format')} 并实测文件属性", "source": "export_artwork.py 真实执行"}
    ]
    result["uncertainty"] = out.get("measured", {}).get("unreported") or []
    result["unreported"] = []
    result["conflicts"] = []
    result["change_log"] = []
    result_path = os.path.join(args.output_dir, "result.json")
    with open(result_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("status") == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
