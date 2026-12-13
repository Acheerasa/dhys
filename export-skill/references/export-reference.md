# 规范导出与文件检查参考资源（可复用）

`figure-export-preflight` Skill 的稳定参考：导出参数、preflight 实测方法、常见失败。

## 1. 导出参数（matplotlib/Pillow）

| 指标 | 设置方式 |
|---|---|
| 物理尺寸 | `fig.set_size_inches(w, h)`（mm 换算：1 in = 25.4 mm） |
| 分辨率 | `savefig(dpi=...)` |
| 字体嵌入 | `rcParams["pdf.fonttype"]=42`、`rcParams["ps.fonttype"]=42`（TrueType 嵌入可编辑） |
| 线宽 | `rcParams["lines.linewidth"]` |
| 颜色模式 | 位图用 Pillow `convert("RGB"/"CMYK"/"L")`；矢量 PDF 多为 RGB |
| 压缩（TIFF） | Pillow `compression="tiff_lzw"/"tiff_adobe_deflate"/"raw"` |
| 透明度 | `savefig(transparent=True)`（位图）；矢量格式透明度支持有限 |

- 用 `fig.tight_layout()` 防边缘裁切但**保持精确 figsize**；不用 `savefig(bbox_inches="tight")`（会把图裁小）。

## 2. preflight 实测方法

| 指标 | 实测 |
|---|---|
| 格式 | 魔数：PDF `%PDF`、EPS `%!PS-Adobe`、TIFF `II*\x00`/`MM\x00*` |
| 物理尺寸 | PDF `/MediaBox`、EPS `%%BoundingBox`（pt→in 除以 72）；TIFF `像素/dpi` |
| 分辨率 | TIFF `PIL.Image.info['dpi']`；矢量写 "vector" |
| 颜色模式 | TIFF `Image.mode`；PDF `/DeviceRGB|CMYK|Gray` |
| 字体嵌入 | PDF/EPS 查找 `/FontFile*` |
| 透明度 | 位图 alpha 通道/`transparency` info；PDF `/SMask`、`/Group /S /Transparency` |
| 压缩 | TIFF `Image.info['compression']`（`tiff_lzw`↔lzw、`tiff_adobe_deflate`↔zip 归一化） |
| 文件大小 | `os.path.getsize()` |

## 3. 诚实红线

1. measured 一律来自真实文件读取/解析，不抄配置、不估算。
2. 没在外部软件实际打开测试，绝不写"已验证 XX 软件兼容"。
3. 内嵌位图不玩 dpi 标签、不插值放大谎称"恢复原生高分辨率"。
4. 任一项不达标 pass=false，all_pass=false。

## 4. 常见失败（必须避免）

1. `bbox_inches="tight"` 导致物理尺寸偏离。
2. Pillow 重存 TIFF 丢 dpi 元数据（须显式写 `dpi=(d,d)`）。
3. TIFF 默认带 alpha（RGBA）未按要求转 RGB/CMYK。
4. 压缩名不归一化（`tiff_lzw` vs `lzw`）。
5. 边缘文字被裁（未用 `tight_layout` 或尺寸不含标签）。
6. 字体未嵌入（PDF/EPS 未设 fonttype=42）。
7. 分辨率/尺寸不符栏宽。
8. preflight 的 measured 抄配置而非实测。
9. 虚报外部软件兼容。
10. 玩 dpi 标签或插值放大谎称高分辨率。
