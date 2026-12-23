# 规范导出与文件检查参考

正式调用约定：

```text
python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

根目录 `export_artwork.py` 是自包含正式入口；`scripts/export_artwork.py` 只负责按自身路径定位并调用根入口。无安装、cwd、Ghostscript、Inkscape 或网络依赖。

## 1. 导出参数与规则

| 指标 | 实现 |
|---|---|
| 物理尺寸 | `width_mm / 25.4` 得英寸；高度按原纵横比并受 `max_height_mm` 限制；不用 `bbox_inches="tight"` |
| TIFF 分辨率 | 设置 Figure DPI 后由 FigureCanvasAgg 真实渲染，最终像素直接写 TIFF |
| TIFF 颜色/Alpha | 白底 `Image.alpha_composite` 后转 `RGB`、`CMYK` 或 `L` |
| TIFF 压缩 | LZW 对应 `tiff_lzw`，`null` 对应 raw；同时显式写 DPI 元数据 |
| PDF/EPS 字体 | embed：Type 42 TrueType；outline：渲染器 draw_text/draw_mathtext 改画填充路径 |
| 矢量线宽 | 遍历实际 artists 提高过细描边，最终仍从输出文件测量 |
| 禁止透明度 | 按 `alpha*c+(1-alpha)` 对颜色和白底拼合；矢量不栅格化 |
| PDF 位图 DPI | 像素尺寸/显示英寸；必要时对 `interpolation="none"` 改为 nearest 重采样 |

重采样只满足文件的有效放置 DPI，不恢复源图不存在的细节。PDF/EPS 不整页栅格化。

## 2. 最终文件实测

| 检查键 | 实测来源 |
|---|---|
| `format` | 魔数/EPSF 标记，并检查单页/单帧 |
| `width_mm`、`height_mm` | TIFF 像素和 x/y DPI；PDF MediaBox 或 pymupdf page rect；EPS HiResBoundingBox/BoundingBox；pt 乘 `25.4/72` |
| `dpi` | TIFF 标签结合真实像素；PDF 每个实际位图的像素和显示矩阵/bbox 的最小有效 DPI |
| `color_mode` | Pillow 最终 TIFF mode，L 报告为 `Grayscale` |
| `compression` | Pillow 最终 TIFF compression，`tiff_lzw` 报告为 `LZW` |
| `fonts` | PDF 字体对象、FontFile、pymupdf extract_font；EPS `BeginFont` 或 Matplotlib 的 `%%!PS-TrueTypeFont` 块；outline 还须无文字绘制/提取 |
| `min_line_width_pt` | PDF 实际 stroke 操作或 pymupdf drawings；EPS setlinewidth/slw；不是 rcParams |
| `transparency` | PDF ca/CA、SMask、透明度组、pymupdf opacity；EPS 透明度操作；TIFF Alpha/ExtraSamples |
| `file_size_mb` | 最终文件字节数除以 `1024*1024` |

pymupdf/pypdf 不可用时，PDF 使用标准库解析对象、Flate 内容流、MediaBox、字体资源、描边和图像矩阵；独立文本提取/渲染复核不可用时明确 skip，不能声称已经运行。

## 3. 报告硬约束

- 顶层为 `file`、`checks`、`all_pass`，可附加真实的 `unreported`。
- 每项 check 均为 `required`、`measured`、布尔 `pass`。
- 所有格式必含 format/width_mm/height_mm/file_size_mb；按格式和条件添加 dpi/color_mode/compression/fonts/min_line_width_pt/transparency。
- 数值单位只能是 mm、dpi、pt、MB；格式名为大写 `TIFF`/`PDF`/`EPS`。
- `all_pass` 是所有检查布尔值的逻辑与，未知或失败不能算通过。
- 不删除失败检查，不抄 required 作为 measured，不声称未执行的外部软件兼容性。

## 4. 常见确定失败

1. 只把入口留在 `scripts/`，自动评测器在根目录找不到正式脚本。
2. 根入口是依赖 cwd/PYTHONPATH 的 wrapper，被单独复制后无法运行。
3. 仍读取旧的 width/height 英寸字段，而不读取公开 `width_mm`/`max_height_mm`。
4. 输出旧 `items` 数组、小写格式名、`width_in`/`file_size`，而非公开 `checks` 键和单位。
5. 从 rcParams 报线宽，或从 savefig 参数报 DPI，而不是读最终文件。
6. `bbox_inches="tight"` 改变宽度，或只改 TIFF DPI 标签冒充真实渲染。
7. RGBA 直接丢弃 Alpha 而未按白底公式拼合。
8. EPS 只识别 `%%BeginFont`，漏掉 Matplotlib 实际输出的 `%%!PS-TrueTypeFont`。
9. PDF 忽略 `interpolation="none"` 位图的低有效 DPI。
10. 把缺库或作图异常写成 success/all_pass=true。
