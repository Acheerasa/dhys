#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Export a matplotlib figure and preflight the actual TIFF/PDF/EPS file.

Platform entry point (this file is deliberately self-contained):
    python -X utf8 export_artwork.py <requirements.json> <figure.py> <output_dir>

Only matplotlib, numpy, Pillow and, when available, pymupdf/pypdf are used.
No Ghostscript, Inkscape, subprocess, network access, or installation is needed.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import sys
import zlib

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import colors as mcolors
    from matplotlib import image as mimage
    from matplotlib.lines import Line2D
    from matplotlib.spines import Spine
    HAVE_MATPLOTLIB = True
except Exception:
    plt = None
    HAVE_MATPLOTLIB = False

try:
    from PIL import Image
    HAVE_PILLOW = True
except Exception:
    Image = None
    HAVE_PILLOW = False

try:
    import fitz  # pymupdf
except Exception:
    fitz = None

try:
    from pypdf import PdfReader
except Exception:
    PdfReader = None

MM_PER_INCH = 25.4
REQUIRED_FIELDS = (
    "journal", "file_name", "format", "width_mm", "max_height_mm", "dpi",
    "color_mode", "compression", "transparency_allowed", "fonts",
    "min_line_width_pt", "max_file_size_mb",
)
NUM = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][-+]?\d+)?"


def _utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass


def _number(value, default=None):
    try:
        result = float(value)
        return result if math.isfinite(result) else default
    except (TypeError, ValueError):
        return default


def _round(value, digits=4):
    value = _number(value)
    return round(value, digits) if value is not None else None


def validate_requirements(req):
    if not isinstance(req, dict):
        raise ValueError("要求.json 顶层必须是对象")
    missing = [key for key in REQUIRED_FIELDS if key not in req]
    if missing:
        raise ValueError("要求.json 缺少字段: " + ", ".join(missing))
    fmt = str(req["format"]).upper()
    if fmt not in {"TIFF", "PDF", "EPS"}:
        raise ValueError("format 必须为 TIFF、PDF 或 EPS")
    name = req["file_name"]
    if not isinstance(name, str) or not name or Path(name).name != name:
        raise ValueError("file_name 必须是不含目录的非空文件名")
    expected_ext = {"TIFF": {".tif", ".tiff"}, "PDF": {".pdf"}, "EPS": {".eps"}}[fmt]
    if Path(name).suffix.lower() not in expected_ext:
        raise ValueError(f"file_name 扩展名与 format={fmt} 不一致")
    if _number(req["width_mm"]) is None or float(req["width_mm"]) <= 0:
        raise ValueError("width_mm 必须为正数")
    if _number(req["max_height_mm"]) is None or float(req["max_height_mm"]) <= 0:
        raise ValueError("max_height_mm 必须为正数")
    dpi = _number(req["dpi"])
    if dpi is None or not 300 <= dpi <= 1200:
        raise ValueError("dpi 必须在 300–1200 之间")
    if not isinstance(req["transparency_allowed"], bool):
        raise ValueError("transparency_allowed 必须为布尔值")
    if _number(req["max_file_size_mb"]) is None or float(req["max_file_size_mb"]) <= 0:
        raise ValueError("max_file_size_mb 必须为正数")
    if fmt == "TIFF":
        if req["color_mode"] not in {"RGB", "CMYK", "Grayscale"}:
            raise ValueError("TIFF color_mode 必须为 RGB、CMYK 或 Grayscale")
        if req["compression"] not in {None, "LZW"}:
            raise ValueError("TIFF compression 只能为 LZW 或 null")
        if req["fonts"] is not None or req["min_line_width_pt"] is not None:
            raise ValueError("TIFF 的 fonts 和 min_line_width_pt 必须为 null")
    else:
        if req["fonts"] not in {"embed", "outline"}:
            raise ValueError("PDF/EPS fonts 必须为 embed 或 outline")
        width = _number(req["min_line_width_pt"])
        if width is None or width < 0:
            raise ValueError("PDF/EPS min_line_width_pt 必须为非负数")


def load_make_figure(script_path):
    """Load a caller-supplied script by absolute path, independent of cwd."""
    script_path = os.path.abspath(script_path)
    spec = importlib.util.spec_from_file_location("_artwork_input_figure", script_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载作图脚本: {script_path}")
    module = importlib.util.module_from_spec(spec)
    # Some figure scripts import a sibling helper.  This does not affect entry-point
    # discovery: export_artwork.py itself never relies on this path modification.
    old_path = list(sys.path)
    sys.path.insert(0, str(Path(script_path).parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path[:] = old_path
    function = getattr(module, "make_figure", None)
    if not callable(function):
        raise RuntimeError("作图脚本必须提供可调用的 make_figure()")
    return function


def call_make_figure(function):
    result = function()
    if isinstance(result, (tuple, list)) and result:
        result = result[0]
    if result is None:
        result = plt.gcf() if plt is not None else None
    if result is None or not hasattr(result, "savefig") or not hasattr(result, "set_size_inches"):
        raise RuntimeError("make_figure() 必须返回 matplotlib Figure")
    return result


def apply_rcparams(req):
    if not HAVE_MATPLOTLIB:
        return
    # Type 42 is an embedded, editable TrueType font, not Type 3.
    plt.rcParams["pdf.fonttype"] = 42
    plt.rcParams["ps.fonttype"] = 42
    plt.rcParams["pdf.use14corefonts"] = False
    plt.rcParams["ps.useafm"] = False
    plt.rcParams["text.usetex"] = False
    if req["format"].upper() in {"PDF", "EPS"}:
        width = float(req["min_line_width_pt"])
        for key in ("lines.linewidth", "axes.linewidth", "patch.linewidth",
                    "grid.linewidth", "hatch.linewidth", "xtick.major.width",
                    "xtick.minor.width", "ytick.major.width", "ytick.minor.width"):
            plt.rcParams[key] = max(float(plt.rcParams[key]), width)


def _walk_artists(artist):
    seen = set()

    def walk(item):
        if id(item) in seen:
            return
        seen.add(id(item))
        yield item
        try:
            children = item.get_children()
        except Exception:
            children = ()
        for child in children:
            yield from walk(child)

    yield from walk(artist)


def enforce_line_widths(fig, minimum):
    """Adjust existing artists; the report later measures the output, not rcParams."""
    for artist in _walk_artists(fig):
        try:
            width = artist.get_linewidth()
            if width is not None:
                values = width if isinstance(width, (tuple, list)) else [width]
                changed = False
                new_values = []
                for value in values:
                    value = float(value)
                    # A zero-width patch edge is commonly a disabled edge.  Lines and
                    # spines, however, can emit a real zero-width stroke and are raised.
                    if value < minimum and (value > 0 or isinstance(artist, (Line2D, Spine))):
                        value = minimum
                        changed = True
                    new_values.append(value)
                if changed:
                    artist.set_linewidth(new_values if isinstance(width, (tuple, list)) else new_values[0])
        except (AttributeError, TypeError, ValueError):
            pass
        try:
            widths = artist.get_linewidths()
            values = [float(value) for value in widths]
            if any(0 < value < minimum for value in values):
                artist.set_linewidths([max(value, minimum) if value > 0 else value for value in values])
        except (AttributeError, TypeError, ValueError):
            pass


def _flatten_rgba(value, artist_alpha=None):
    try:
        rgba = list(mcolors.to_rgba(value, artist_alpha))
    except (TypeError, ValueError):
        return value
    alpha = rgba[3]
    if 0 < alpha < 1:
        return tuple(alpha * channel + (1 - alpha) for channel in rgba[:3]) + (1.0,)
    return tuple(rgba)


def _flatten_array(values, artist_alpha=None):
    import numpy as np
    array = np.asarray(values)
    if array.ndim != 2 or array.shape[1] != 4:
        return values
    result = array.copy()
    for index, rgba in enumerate(array):
        result[index] = _flatten_rgba(rgba, artist_alpha)
    return result


def flatten_transparency(fig):
    """Composite visible semitransparent vector colors over white, retaining vectors."""
    if req_allows_transparency(fig):
        return
    # Populate mappable/collection colors before reading and compositing them.
    fig.canvas.draw()
    for artist in _walk_artists(fig):
        try:
            alpha = artist.get_alpha()
        except Exception:
            alpha = None
        if isinstance(artist, mimage.AxesImage):
            try:
                data = artist.get_array()
                rgba = artist.to_rgba(data, alpha=alpha, bytes=False)
                import numpy as np
                rgba = np.asarray(rgba)
                a = rgba[..., 3:4]
                rgb = rgba[..., :3] * a + (1.0 - a)
                artist.set_data(rgb)
                artist.set_alpha(None)
                continue
            except Exception as exc:
                raise RuntimeError(f"无法拼合内嵌图像透明度: {exc}") from exc
        for getter, setter in (("get_facecolor", "set_facecolor"),
                               ("get_edgecolor", "set_edgecolor")):
            try:
                getattr(artist, setter)(_flatten_rgba(getattr(artist, getter)(), alpha))
            except (AttributeError, TypeError, ValueError):
                pass
        for getter, setter in (("get_facecolors", "set_facecolors"),
                               ("get_edgecolors", "set_edgecolors")):
            try:
                getattr(artist, setter)(_flatten_array(getattr(artist, getter)(), alpha))
            except (AttributeError, TypeError, ValueError):
                pass
        try:
            color = artist.get_color()
            if color is not None:
                artist.set_color(_flatten_rgba(color, alpha))
        except (AttributeError, TypeError, ValueError):
            pass
        # Preserve an intentionally invisible artist; clear other global alpha after
        # compositing the actual colors so the backend cannot emit another alpha state.
        if alpha is not None and not (isinstance(alpha, (int, float)) and alpha == 0):
            try:
                artist.set_alpha(None)
            except (AttributeError, TypeError, ValueError):
                pass


def req_allows_transparency(fig):
    # Set by export_figure immediately before flatten_transparency.  Keeping this
    # separate avoids changing the public helper's signature used by older callers.
    return bool(getattr(fig, "_export_transparency_allowed", False))


def _draw_text_as_path(self, gc, x, y, text, prop, angle, ismath=False, mtext=None):
    """Renderer hook: draw the same glyphs as filled paths, without font objects."""
    if ismath == "TeX":
        raise RuntimeError("outline 模式不支持外部 TeX；请使用 matplotlib mathtext")
    from matplotlib.path import Path as MplPath
    from matplotlib.transforms import Affine2D
    features = mtext.get_fontfeatures() if mtext is not None else None
    language = mtext.get_language() if mtext is not None else None
    vertices, codes = self._text2path.get_text_path(
        prop, text, ismath=bool(ismath), features=features, language=language)
    transform = (Affine2D()
                 .scale(prop.get_size_in_points() / self._text2path.FONT_SCALE)
                 .rotate_deg(angle).translate(x, y))
    self.draw_path(gc, MplPath(vertices, codes), transform, gc.get_rgb())


def _draw_mathtext_as_path(self, gc, x, y, text, prop, angle):
    return _draw_text_as_path(self, gc, x, y, text, prop, angle, ismath=True)


def save_vector(fig, path, fmt, dpi, outline):
    if not outline:
        fig.savefig(path, format=fmt.lower(), dpi=dpi, transparent=False,
                    bbox_inches=None, facecolor=fig.get_facecolor())
        return
    if fmt == "PDF":
        from matplotlib.backends.backend_pdf import RendererPdf as renderer
    else:
        from matplotlib.backends.backend_ps import RendererPS as renderer
    original_text = renderer.draw_text
    original_math = renderer.draw_mathtext
    renderer.draw_text = _draw_text_as_path
    renderer.draw_mathtext = _draw_mathtext_as_path
    try:
        fig.savefig(path, format=fmt.lower(), dpi=dpi, transparent=False,
                    bbox_inches=None, facecolor=fig.get_facecolor())
    finally:
        renderer.draw_text = original_text
        renderer.draw_mathtext = original_math


def export_figure(fig, req, out_dir):
    if not HAVE_MATPLOTLIB:
        raise RuntimeError("matplotlib 不可用，无法导出")
    fmt = req["format"].upper()
    if fmt == "TIFF" and not HAVE_PILLOW:
        raise RuntimeError("Pillow 不可用，无法导出和实测 TIFF")
    # Re-apply after the user script: figure code may have changed global rcParams.
    apply_rcparams(req)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(os.path.abspath(out_dir), req["file_name"])
    width_mm = float(req["width_mm"])
    max_height_mm = float(req["max_height_mm"])
    original_width, original_height = [float(v) for v in fig.get_size_inches()]
    if original_width <= 0 or original_height <= 0:
        raise RuntimeError("作图脚本返回了无效的原图尺寸")
    height_mm = min(width_mm * original_height / original_width, max_height_mm)
    fig.set_size_inches(width_mm / MM_PER_INCH, height_mm / MM_PER_INCH, forward=True)
    try:
        fig.tight_layout()  # Keep labels inside without changing the physical canvas.
    except Exception:
        pass
    if fmt in {"PDF", "EPS"}:
        enforce_line_widths(fig, float(req["min_line_width_pt"]))
    if fmt == "PDF":
        # interpolation='none' bypasses backend resampling and can leave an image
        # below the required effective DPI.  Resample pixels for placement only;
        # this does not claim to restore detail absent from the source image.
        for artist in _walk_artists(fig):
            if isinstance(artist, mimage.AxesImage) and artist.get_interpolation() == "none":
                artist.set_interpolation("nearest")
    fig._export_transparency_allowed = bool(req["transparency_allowed"])
    if not req["transparency_allowed"]:
        flatten_transparency(fig)
    dpi = int(req["dpi"])
    if fmt == "TIFF":
        # Render once at the requested physical resolution, then write the final
        # pixels directly.  No DPI-only relabelling and no intermediate TIFF rewrite.
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        fig.set_dpi(dpi)
        canvas = FigureCanvasAgg(fig)
        canvas.draw()
        image = Image.frombytes("RGBA", canvas.get_width_height(), canvas.buffer_rgba())
        background = Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(background, image)
        mode = {"RGB": "RGB", "CMYK": "CMYK", "Grayscale": "L"}[req["color_mode"]]
        if image.mode != mode:
            image = image.convert(mode)
        options = {"dpi": (dpi, dpi), "format": "TIFF"}
        if req["compression"] == "LZW":
            options["compression"] = "tiff_lzw"
        else:
            options["compression"] = "raw"
        # Passing an explicit binary stream also avoids Pillow's platform-specific
        # "w+b" reopen of a file that matplotlib has just closed on Windows.
        with open(path, "w+b") as handle:
            image.save(handle, **options)
        image.close()
    else:
        save_vector(fig, path, fmt, dpi, req["fonts"] == "outline")
    return path


# ------------------------- Measure the actual files -------------------------

def _measure_tiff(path, measured):
    if not HAVE_PILLOW:
        measured["errors"].append("Pillow 不可用，无法读取 TIFF")
        return
    with Image.open(path) as image:
        measured["pages"] = int(getattr(image, "n_frames", 1))
        measured["width_px"], measured["height_px"] = image.size
        dpi = image.info.get("dpi")
        if isinstance(dpi, (tuple, list)) and len(dpi) >= 2:
            x_dpi, y_dpi = _number(dpi[0]), _number(dpi[1])
            if x_dpi and y_dpi:
                measured["dpi"] = min(x_dpi, y_dpi)
                measured["width_mm"] = image.size[0] / x_dpi * MM_PER_INCH
                measured["height_mm"] = image.size[1] / y_dpi * MM_PER_INCH
        measured["color_mode"] = {"L": "Grayscale", "RGB": "RGB", "CMYK": "CMYK"}.get(
            image.mode, image.mode)
        compression = image.info.get("compression")
        measured["compression"] = {"tiff_lzw": "LZW", "raw": "none", None: "none"}.get(
            compression, str(compression) if compression is not None else "none")
        extra_samples = image.tag_v2.get(338, ()) if hasattr(image, "tag_v2") else ()
        measured["transparency"] = (image.mode in {"RGBA", "LA", "PA"} or
                                    "transparency" in image.info or bool(extra_samples))


def _pdf_objects(data):
    objects = {}
    for match in re.finditer(rb"(?ms)(\d+)\s+(\d+)\s+obj\b(.*?)\bendobj", data):
        objects[int(match.group(1))] = match.group(3)
    return objects


def _decoded_pdf_streams(objects):
    streams = []
    for number, body in objects.items():
        match = re.search(rb"(?s)stream\r?\n(.*?)\r?\nendstream", body)
        if not match:
            continue
        header = body[:match.start()]
        # Font and image streams are binary, not page content streams.
        if re.search(rb"/FontFile|/Subtype\s*/Image\b", header):
            continue
        stream = match.group(1)
        if b"/FlateDecode" in header:
            try:
                stream = zlib.decompress(stream)
            except zlib.error:
                continue
        streams.append((number, header, stream))
    return streams


def _pdf_tokens(content):
    # Strings are single tokens so letters inside labels are not parsed as operators.
    pattern = rb"\((?:\\.|[^\\()])*\)|<[^>]*>|/[^\s\[\]<>()/]+|" + NUM.encode() + rb"|[A-Za-z*'\"]+|\[|\]"
    return re.findall(pattern, content)


def _matrix_multiply(left, right):
    a, b, c, d, e, f = left
    g, h, i, j, k, l = right
    return (a*g + c*h, b*g + d*h, a*i + c*j, b*i + d*j,
            a*k + c*l + e, b*k + d*l + f)


def _scan_pdf_content(streams, objects, raw):
    widths = []
    image_dpis = []
    images = {}
    for number, body in objects.items():
        if re.search(rb"/Subtype\s*/Image\b", body):
            width = re.search(rb"/Width\s+(" + NUM.encode() + rb")", body)
            height = re.search(rb"/Height\s+(" + NUM.encode() + rb")", body)
            if width and height:
                images[number] = (float(width.group(1)), float(height.group(1)))
    names = {match.group(1): int(match.group(2))
             for match in re.finditer(rb"/([A-Za-z0-9_.-]+)\s+(\d+)\s+\d+\s+R\b", raw)
             if int(match.group(2)) in images}
    for _, _, content in streams:
        tokens = _pdf_tokens(content)
        operands = []
        line_width = None
        graphics_stack = []
        ctm = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
        ctm_stack = []
        for token in tokens:
            if token.startswith(b"/") or token.startswith(b"(") or token.startswith(b"<") or token in {b"[", b"]"}:
                operands.append(token)
                continue
            try:
                operands.append(float(token))
                continue
            except ValueError:
                pass
            op = token
            if op == b"w" and operands and isinstance(operands[-1], float):
                line_width = abs(operands[-1])
            elif op == b"q":
                graphics_stack.append(line_width)
                ctm_stack.append(ctm)
            elif op == b"Q":
                if graphics_stack:
                    line_width = graphics_stack.pop()
                if ctm_stack:
                    ctm = ctm_stack.pop()
            elif op in {b"S", b"s", b"B", b"B*", b"b", b"b*"} and line_width is not None:
                widths.append(line_width)
            elif op == b"cm" and len(operands) >= 6 and all(isinstance(v, float) for v in operands[-6:]):
                ctm = _matrix_multiply(operands[-6:], ctm)
            elif op == b"Do" and operands and isinstance(operands[-1], bytes):
                image_number = names.get(operands[-1][1:])
                if image_number in images:
                    pixel_width, pixel_height = images[image_number]
                    a, b, c, d, _, _ = ctm
                    width_pt = math.hypot(a, b)
                    height_pt = math.hypot(c, d)
                    if width_pt > 0 and height_pt > 0:
                        image_dpis.extend((pixel_width * 72 / width_pt,
                                           pixel_height * 72 / height_pt))
            operands = []
    return widths, image_dpis, images


def _measure_pdf_syntax(path, measured, data):
    objects = _pdf_objects(data)
    streams = _decoded_pdf_streams(objects)
    media = re.search(rb"/MediaBox\s*\[\s*(" + NUM.encode() + rb")\s+(" + NUM.encode() +
                      rb")\s+(" + NUM.encode() + rb")\s+(" + NUM.encode() + rb")\s*\]", data)
    if media:
        x0, y0, x1, y1 = [float(media.group(i)) for i in range(1, 5)]
        measured["width_mm"] = (x1 - x0) * MM_PER_INCH / 72
        measured["height_mm"] = (y1 - y0) * MM_PER_INCH / 72
    measured["pages"] = len(re.findall(rb"/Type\s*/Page(?!s)\b", data)) or None
    font_objects = [body for body in objects.values() if re.search(rb"/Type\s*/Font\b", body)]
    measured["font_count"] = len(font_objects)
    measured["type3"] = any(re.search(rb"/Subtype\s*/Type3\b", body) for body in font_objects)
    measured["fonts_embedded"] = bool(font_objects) and bool(re.search(rb"/FontFile[23]?\b", data))
    kinds = []
    if re.search(rb"/FontFile2\b", data):
        kinds.append("TrueType")
    if re.search(rb"/FontFile3\b", data):
        kinds.append("OpenType/CFF")
    if re.search(rb"/FontFile\b", data):
        kinds.append("Type1")
    measured["fonts"] = ", ".join(kinds) if kinds else ("Type3" if measured["type3"] else "none")
    content = b"\n".join(stream for _, _, stream in streams)
    measured["text_extractable"] = bool(re.search(rb"\b(?:Tj|TJ)\b", content))
    widths, image_dpis, images = _scan_pdf_content(streams, objects, data)
    measured["line_widths"] = widths
    measured["min_line_width_pt"] = min(widths) if widths else None
    measured["image_count"] = len(images)
    measured["dpi"] = min(image_dpis) if image_dpis else None
    alpha_found = False
    for match in re.finditer(rb"/(?:ca|CA)\s+(" + NUM.encode() + rb")", data + b"\n" + content):
        value = float(match.group(1))
        if 0 < value < 1:
            alpha_found = True
    measured["transparency"] = bool(alpha_found or
        re.search(rb"/SMask\s+(?!/None\b)", data) or
        re.search(rb"/Group\s*<<[^>]*?/S\s*/Transparency\b", data, re.S))
    return objects, streams


def _measure_with_pypdf(path, measured):
    if PdfReader is None:
        return
    try:
        reader = PdfReader(path, strict=False)
        measured["pages"] = len(reader.pages)
        if len(reader.pages) == 1:
            page = reader.pages[0]
            text = page.extract_text() or ""
            measured["text_extractable"] = bool(text.strip())
    except Exception as exc:
        measured["errors"].append(f"pypdf 补充读取失败: {exc}")


def _measure_with_fitz(path, measured):
    if fitz is None:
        return
    try:
        with fitz.open(path) as document:
            measured["pages"] = document.page_count
            if document.page_count != 1:
                return
            page = document[0]
            measured["width_mm"] = page.rect.width * MM_PER_INCH / 72
            measured["height_mm"] = page.rect.height * MM_PER_INCH / 72
            text = page.get_text("text") or ""
            measured["text_extractable"] = bool(text.strip())
            fonts = page.get_fonts(full=True)
            measured["font_count"] = len(fonts)
            kinds = sorted({str(font[2]) for font in fonts})
            measured["fonts"] = ", ".join(kinds) if kinds else "none"
            measured["type3"] = any("type3" in str(font[2]).lower() for font in fonts)
            embedded = []
            for font in fonts:
                try:
                    embedded.append(bool(document.extract_font(font[0])[3]))
                except Exception:
                    embedded.append(False)
            measured["fonts_embedded"] = bool(fonts) and all(embedded)
            drawings = page.get_drawings()
            widths = [float(item["width"]) for item in drawings
                      if "s" in str(item.get("type", "")) and _number(item.get("width")) is not None]
            measured["line_widths"] = widths
            measured["min_line_width_pt"] = min(widths) if widths else None
            alpha = any(0 < float(item.get("fill_opacity", 1)) < 1 or
                        0 < float(item.get("stroke_opacity", 1)) < 1 for item in drawings)
            infos = page.get_image_info(xrefs=True)
            measured["image_count"] = len(infos)
            dpis = []
            for info in infos:
                box = info.get("bbox", (0, 0, 0, 0))
                width_pt = abs(float(box[2]) - float(box[0]))
                height_pt = abs(float(box[3]) - float(box[1]))
                if width_pt and height_pt:
                    dpis.extend((float(info["width"]) * 72 / width_pt,
                                 float(info["height"]) * 72 / height_pt))
                if info.get("smask", 0):
                    alpha = True
            measured["dpi"] = min(dpis) if dpis else None
            measured["transparency"] = bool(measured["transparency"] or alpha)
    except Exception as exc:
        measured["errors"].append(f"pymupdf 读取失败: {exc}")


def _measure_pdf(path, measured, data):
    objects, _ = _measure_pdf_syntax(path, measured, data)
    _measure_with_pypdf(path, measured)
    _measure_with_fitz(path, measured)


def _strip_eps_fonts(text):
    return re.sub(r"(?ms)^%%BeginFont:.*?^%%EndFont\s*", "", text)


def _measure_eps(measured, data):
    text = data.decode("latin-1", errors="replace")
    box = re.search(r"%%HiResBoundingBox:\s*(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")", text)
    if not box:
        box = re.search(r"%%BoundingBox:\s*(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")\s+(" + NUM + r")", text)
    if box:
        x0, y0, x1, y1 = [float(box.group(i)) for i in range(1, 5)]
        measured["width_mm"] = (x1 - x0) * MM_PER_INCH / 72
        measured["height_mm"] = (y1 - y0) * MM_PER_INCH / 72
    pages = re.search(r"^%%Pages:\s*(\d+)", text, re.M)
    measured["pages"] = int(pages.group(1)) if pages else 1
    fonts = re.findall(r"(?ms)^%%BeginFont:\s*(\S+)(.*?)^%%EndFont", text)
    # Matplotlib's current PS backend emits %%!PS-TrueTypeFont without DSC
    # BeginFont/EndFont wrappers.  Treat each marker as an embedded font block.
    markers = list(re.finditer(r"(?m)^\s*%%!PS-TrueTypeFont[^\r\n]*", text))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else text.find("%%EndProlog", marker.end())
        if end < 0:
            end = len(text)
        fonts.append((marker.group(0), text[marker.end():end]))
    measured["font_count"] = len(fonts)
    measured["type3"] = any(re.search(r"/FontType\s+3\b", body) for _, body in fonts)
    embedded = [bool(re.search(r"\bsfnts\b|/FontFile\b|\beexec\b", body)) for _, body in fonts]
    measured["fonts_embedded"] = bool(fonts) and all(embedded)
    kinds = []
    if any(re.search(r"/FontType\s+42\b", body) or name.startswith("%%!PS-TrueTypeFont") for name, body in fonts):
        kinds.append("TrueType")
    if any(re.search(r"/FontType\s+1\b", body) for _, body in fonts):
        kinds.append("Type1")
    measured["fonts"] = ", ".join(kinds) if kinds else ("Type3" if measured["type3"] else "none")
    content = _strip_eps_fonts(text)
    measured["text_extractable"] = bool(re.search(r"\b(?:glyphshow|show|ashow|widthshow)\b", content))
    widths = [float(value) for value in re.findall(r"(" + NUM + r")\s+(?:setlinewidth|slw)\b", content)]
    measured["line_widths"] = widths
    measured["min_line_width_pt"] = min(widths) if widths else None
    measured["transparency"] = bool(re.search(r"\bsetopacityalpha\b|/(?:ca|CA)\s+(?!1(?:\.0*)?\b)(?:" + NUM + r")", content))
    measured["image_count"] = 0  # DPI for embedded bitmaps is required only for PDF.


def measure_file(path):
    measured = {"format": None, "width_mm": None, "height_mm": None, "dpi": None,
                "color_mode": None, "compression": None, "fonts": None,
                "font_count": 0, "fonts_embedded": False, "type3": False,
                "text_extractable": False, "min_line_width_pt": None,
                "transparency": None, "image_count": 0, "pages": 0,
                "size_bytes": None, "errors": []}
    if not path or not os.path.isfile(path):
        measured["errors"].append("导出文件不存在")
        return measured
    measured["size_bytes"] = os.path.getsize(path)
    with open(path, "rb") as handle:
        data = handle.read()
    if data.startswith(b"%PDF"):
        measured["format"] = "PDF"
        _measure_pdf(path, measured, data)
    elif data.startswith(b"%!PS-Adobe") and b"EPSF" in data[:256]:
        measured["format"] = "EPS"
        _measure_eps(measured, data)
    elif data[:4] in {b"II*\x00", b"MM\x00*"}:
        measured["format"] = "TIFF"
        _measure_tiff(path, measured)
    else:
        measured["format"] = "unknown"
        measured["errors"].append("无法识别文件魔数")
    return measured


def _check(required, actual, passed):
    return {"required": required, "measured": actual, "pass": bool(passed)}


def build_preflight(req, path, measured=None):
    measured = measured or {"errors": ["导出未执行"], "size_bytes": None}
    fmt = str(req.get("format", "")).upper() if isinstance(req, dict) else ""
    file_name = req.get("file_name") if isinstance(req, dict) else None
    width_req = _number(req.get("width_mm")) if isinstance(req, dict) else None
    height_req = _number(req.get("max_height_mm")) if isinstance(req, dict) else None
    size_req = _number(req.get("max_file_size_mb")) if isinstance(req, dict) else None
    width = _number(measured.get("width_mm"))
    height = _number(measured.get("height_mm"))
    size_bytes = _number(measured.get("size_bytes"))
    size_mb = size_bytes / (1024 * 1024) if size_bytes is not None else None
    checks = {
        "format": _check(fmt or None, measured.get("format"),
                         fmt in {"TIFF", "PDF", "EPS"} and measured.get("format") == fmt and measured.get("pages") == 1),
        "width_mm": _check(width_req, _round(width),
                           width_req is not None and width is not None and abs(width - width_req) <= 0.5),
        "height_mm": _check(f"<= {_round(height_req)}" if height_req is not None else None,
                            _round(height), height_req is not None and height is not None and height <= height_req + 0.01),
        "file_size_mb": _check(f"<= {_round(size_req)}" if size_req is not None else None,
                               _round(size_mb, 6), size_req is not None and size_mb is not None and size_mb <= size_req),
    }
    if fmt == "TIFF":
        dpi_req = _number(req.get("dpi"))
        dpi = _number(measured.get("dpi"))
        checks["dpi"] = _check(dpi_req, _round(dpi), dpi_req is not None and dpi is not None and abs(dpi - dpi_req) <= 1)
        checks["color_mode"] = _check(req.get("color_mode"), measured.get("color_mode"),
                                      measured.get("color_mode") == req.get("color_mode"))
        if req.get("compression") == "LZW":
            checks["compression"] = _check("LZW", measured.get("compression"), measured.get("compression") == "LZW")
    elif fmt in {"PDF", "EPS"}:
        font_req = req.get("fonts")
        if font_req == "outline":
            font_ok = measured.get("font_count") == 0 and not measured.get("text_extractable")
        else:
            font_ok = (measured.get("font_count", 0) > 0 and measured.get("fonts_embedded") is True and
                       not measured.get("type3") and measured.get("text_extractable") is True)
        checks["fonts"] = _check(font_req, measured.get("fonts"), font_ok)
        line_req = _number(req.get("min_line_width_pt"))
        line = _number(measured.get("min_line_width_pt"))
        checks["min_line_width_pt"] = _check(f">= {_round(line_req)}" if line_req is not None else None,
                                             _round(line), line_req is not None and line is not None and line + 1e-6 >= line_req)
        if fmt == "PDF" and measured.get("image_count", 0) > 0:
            dpi_req = _number(req.get("dpi"))
            dpi = _number(measured.get("dpi"))
            checks["dpi"] = _check(f">= {_round(dpi_req)}" if dpi_req is not None else None,
                                   _round(dpi), dpi_req is not None and dpi is not None and dpi >= dpi_req)
    elif not fmt:
        # A malformed/unreadable request still receives a schema-shaped failure report.
        for key in ("dpi", "color_mode", "compression", "fonts", "min_line_width_pt"):
            checks[key] = _check(None, None, False)
    if not isinstance(req, dict) or req.get("transparency_allowed") is False:
        transparency = measured.get("transparency")
        checks["transparency"] = _check("none", "present" if transparency else "none" if transparency is False else None,
                                        transparency is False)
    errors = list(measured.get("errors", []))
    report = {"file": file_name, "checks": checks,
              "all_pass": bool(checks) and all(item["pass"] is True for item in checks.values())}
    if errors:
        report["unreported"] = errors
    return report


def _read_case_id():
    for path in ("/input/case.json", "/app/input/case.json"):
        try:
            with open(path, encoding="utf-8") as handle:
                return json.load(handle).get("case_id")
        except (OSError, ValueError, TypeError):
            pass
    return None


def _write_json(path, value):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def main(argv=None):
    _utf8_stdio()
    parser = argparse.ArgumentParser(description="规范导出 TIFF/PDF/EPS 并实测 preflight")
    parser.add_argument("requirements")
    parser.add_argument("make_figure_script")
    parser.add_argument("output_dir")
    parser.add_argument("--case-id", default=None)
    args = parser.parse_args(argv)
    output_dir = os.path.abspath(args.output_dir)
    os.makedirs(output_dir, exist_ok=True)
    req = {}
    path = None
    measured = None
    fig = None
    status = "partial"
    reason = None
    try:
        with open(args.requirements, encoding="utf-8") as handle:
            req = json.load(handle)
        validate_requirements(req)
        if not HAVE_MATPLOTLIB:
            raise RuntimeError("matplotlib 不可用，无法导出")
        apply_rcparams(req)
        fig = call_make_figure(load_make_figure(args.make_figure_script))
        path = export_figure(fig, req, output_dir)
        measured = measure_file(path)
        preflight = build_preflight(req, path, measured)
        status = "success"  # Successful execution; all_pass independently reports compliance.
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"
        if os.environ.get("EXPORT_ARTWORK_DEBUG"):
            import traceback
            traceback.print_exc()
        if path and os.path.isfile(path) and measured is None:
            try:
                measured = measure_file(path)
            except Exception:
                measured = None
        preflight = build_preflight(req, path, measured)
        preflight.setdefault("unreported", []).append(reason)
    finally:
        if fig is not None and plt is not None:
            plt.close(fig)

    preflight_path = os.path.join(output_dir, "preflight.json")
    _write_json(preflight_path, preflight)
    result = {
        "case_id": args.case_id or _read_case_id(),
        "status": status,
        "preflight": {"path": preflight_path, "all_pass": preflight["all_pass"], "checks": preflight["checks"]},
        "evidence": [{"claim": "preflight measured the exported file", "source": "export_artwork.py"}],
        "uncertainty": preflight.get("unreported", []),
        "unreported": preflight.get("unreported", []), "conflicts": [], "change_log": [],
    }
    if reason:
        result["status_reason"] = reason
    if path and measured and measured.get("size_bytes") is not None:
        result["exported"] = {"file": path, "format": measured.get("format"),
                              "size_bytes": measured.get("size_bytes")}
    _write_json(os.path.join(output_dir, "result.json"), result)
    print(json.dumps({"status": status, "status_reason": reason, "exported_file": path,
                      "preflight": preflight}, ensure_ascii=False))
    return 0 if status == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
