---
name: figure-export-preflight
description: >-
  按 12 字段技术规范调用 make_figure() 导出 TIFF/PDF/EPS，直接实测真实文件的格式、
  毫米尺寸、DPI、颜色、压缩、字体、透明度、矢量描边线宽和文件大小，生成符合
  checks required/measured/pass 契约的 preflight.json。需要科研图规范导出或预检时使用。
---

# 科研图规范导出与文件预检

## 固定入口（必须执行）

正式入口是提交包**根目录**的 `export_artwork.py`，它包含全部导出和预检逻辑，单独复制到任意目录也能运行，不依赖安装、同级辅助模块或当前工作目录。`scripts/export_artwork.py` 仅为旧路径兼容入口。

```bash
python -X utf8 <Skill根目录>/export_artwork.py <要求.json> <作图脚本.py> <输出目录>
# 旧路径仍可用，但新任务优先根入口：
python -X utf8 <Skill根目录>/scripts/export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

若安装位置为 `/skills/weekly-skill`，实际命令为：

```bash
python -X utf8 /skills/weekly-skill/export_artwork.py /input/requirements.json /input/make_fig.py /app/output
```

不要用聊天中临时编写的导出脚本代替此入口。脚本只使用预装的 matplotlib、numpy、Pillow，以及可用时的 pymupdf/pypdf；不调用 Ghostscript、Inkscape、TeX、网络或安装命令。正常单案例应在 120 秒内完成。

## 输入契约：恰好使用这 12 个字段

| 字段 | 含义 |
|---|---|
| `journal` | 期刊备注 |
| `file_name` | 输出文件名，扩展名须与格式一致 |
| `format` | `TIFF`、`PDF` 或 `EPS`，只输出单页 |
| `width_mm` | 成图宽度，实测误差须 `<= 0.5 mm` |
| `max_height_mm` | 高度上限；优先按原图纵横比计算高度，超高时截到上限 |
| `dpi` | 300–1200；TIFF 直接按此分辨率渲染，PDF 位图检查有效 DPI |
| `color_mode` | TIFF 的 `RGB`、`CMYK` 或 `Grayscale`；矢量格式为 `null` |
| `compression` | TIFF 的 `LZW` 或 `null`；矢量格式为 `null` |
| `transparency_allowed` | 布尔值；`false` 时把半透明颜色按白底等效拼合 |
| `fonts` | PDF/EPS 的 `embed` 或 `outline`；TIFF 为 `null` |
| `min_line_width_pt` | PDF/EPS 每条实际描边的最小 pt；TIFF 为 `null` |
| `max_file_size_mb` | 文件大小上限，按 `1024 * 1024` 字节/MB |

作图脚本必须提供可调用的 `make_figure()`，返回 matplotlib `Figure`。本任务不新增科学分析，也不重设计科研内容。

## 执行与输出

1. 读取要求 JSON 和作图脚本，确认 12 字段与 `make_figure()`。
2. 实际执行上面的根入口命令。不要用 `bbox_inches="tight"` 改变物理尺寸。
3. 脚本在输出目录写入：
   - 以 `file_name` 命名的 TIFF/PDF/EPS；
   - `preflight.json`；
   - `result.json`（含 `case_id`、`status`、导出信息和实测检查）。
4. 检查命令退出状态、`status_reason`、文件是否真实存在，以及 `all_pass`。`status=success` 表示导出和测量已执行，是否符合全部技术要求以 `all_pass` 为准；失败时为 `status=partial`、退出码 1，并仍落盘布尔 `pass=false` 的报告。
5. 不改写实测值。如果宿主另行提供 `case_id`，可用 `--case-id` 传入，或只补填 `result.json.case_id`。

## `preflight.json` 精确结构

顶层必须含 `file`、对象 `checks` 和布尔 `all_pass`。每个 check 恰好含 `required`、`measured` 和布尔 `pass`。尺寸单位是 mm，DPI 单位是 dpi，线宽单位是 pt，文件大小单位是 MB。

```json
{
  "file": "Fig2.pdf",
  "checks": {
    "format": {"required": "PDF", "measured": "PDF", "pass": true},
    "width_mm": {"required": 89.0, "measured": 89.0, "pass": true},
    "height_mm": {"required": "<= 240.0", "measured": 66.75, "pass": true},
    "file_size_mb": {"required": "<= 5.0", "measured": 0.041, "pass": true},
    "fonts": {"required": "embed", "measured": "TrueType", "pass": true},
    "min_line_width_pt": {"required": ">= 0.5", "measured": 0.8, "pass": true},
    "transparency": {"required": "none", "measured": "none", "pass": true}
  },
  "all_pass": true
}
```

必填键规则：

- 所有格式：`format`、`width_mm`、`height_mm`、`file_size_mb`。
- TIFF：另有 `dpi`、`color_mode`；要求 LZW 时另有 `compression`。
- PDF/EPS：另有 `fonts`、`min_line_width_pt`。
- PDF 实际含内嵌位图时另有 `dpi`，其 measured 是各嵌入位图显示尺寸换算所得有效 DPI 的最小值；纯矢量 PDF 不伪造此键。
- `transparency_allowed=false` 时另有 `transparency`，要求值为 `none`。
- `all_pass` 必须等于所有布尔单项 pass 的逻辑与；测量失败不能写成 true。

## 导出与实测规则

- **尺寸/完整性**：按原图纵横比设置目标宽度与高度，使用 `tight_layout()` 收进标签，保持画布物理尺寸，不做紧边界裁切。
- **TIFF**：FigureCanvasAgg 以要求 DPI 真实渲染；白底拼合 Alpha 后转 RGB/CMYK/L；由 Pillow 写入 DPI 标签与 LZW/raw。检查魔数、页数、像素/DPI 换算尺寸、模式、压缩和 Alpha/ExtraSamples。
- **PDF/EPS**：保留矢量，不将整页栅格化。`embed` 使用 Type 42 TrueType，禁止 Type 3；`outline` 通过渲染器把文字和 mathtext 画为路径，不留下字体对象或可提取文字。
- **线宽**：导出前遍历现有 Line/Spine/Collection/Patch 等 artist 提高过细描边；报告值来自输出 PDF 描边操作/绘图对象或 EPS `setlinewidth`，不是 rcParams。
- **透明度**：`false` 时按 `alpha*c + (1-alpha)*1` 对矢量颜色和内嵌图像做白底拼合；实测 PDF 透明度状态/软蒙版、EPS 透明度操作或 TIFF Alpha。
- **PDF 位图**：用像素尺寸与实际显示矩阵计算有效 DPI。`interpolation="none"` 会绕过后端重采样，导出时改为 nearest 以满足放置分辨率；这只是重采样，不声称恢复原图不存在的高分辨率细节。
- **字体测量**：优先 pymupdf，辅以 pypdf；不可用时用 PDF 对象/解压内容流与 EPS 字体块做结构检查。独立 PDF 文本提取/渲染复核需要本机实际存在 pymupdf 或 pypdf，缺失时应明确 skip，不声称做过。
- **文件大小**：对最终文件 `getsize()` 后除以 `1024*1024`，不以压缩前或中间文件代替。

## 诚实边界

- measured 必须来自最终真实文件；不从配置抄值，不用导出参数冒充实测。
- 未实际运行的外部阅读器、Ghostscript 或 Inkscape 兼容性一律不声称已验证。
- 缺失依赖、无效输入、作图异常或无法测量时写 `unreported`/`status_reason`，相关项 `pass=false`，不编造成功。
- 文件超限或某项不达标时保留真实产物和报告，不通过删检查键或修改 all_pass 掩盖。
