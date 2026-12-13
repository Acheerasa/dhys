# SUBMISSION

## 好任务

科研图在作图软件里预览正常，导出后却常出现边缘文字被裁、特殊符号缺失、甚至文件打不开；物理尺寸、分辨率、颜色模式、字体或线宽不符合要求，也会影响图稿交付。现有脚本导出的典型失败是：用 `bbox_inches="tight"` 导致物理尺寸偏离、Pillow 重存 TIFF 丢 dpi、默认带 alpha 未转 RGB、压缩名不归一化、字体未嵌入、preflight 报告抄配置而非实测、虚报软件兼容、玩 dpi 标签谎称高分辨率。

本作品面向「规范导出与文件检查」：按给定技术要求导出 TIFF/PDF/EPS，并对真实生成的文件逐项实测，生成 `preflight.json`（required/measured/pass + all_pass）。典型输入是技术要求 JSON + 提供 `make_figure()` 的作图脚本；期望产出是按 `file_name` 指定名称与格式导出的图文件 + 实测的 `preflight.json` + `result.json`。不处理：新增科学数据分析、重设计科研内容。

## 好作品

**Skill：`figure-export-preflight`**

- **入口与分工**：`SKILL.md`（主流程 + 实测项 + 诚实红线）+ `scripts/export_artwork.py`（核心导出与 preflight 脚本，按平台契约 `export_artwork.py <要求.json> <作图脚本.py> <输出目录>` 调用）+ `references/export-reference.md`（导出参数、实测方法、常见失败）。
- **关键流程**：读要求 → 读作图脚本 → 导出（尺寸/分辨率/颜色模式/压缩/字体/透明度/线宽按配置）→ 实测真实文件 → 写 `preflight.json` → 核对 → `result.json`。
- **方法学保证**：用 `tight_layout` 防边缘裁切但保持精确 figsize；字体嵌入（fonttype=42）；TIFF 后处理转 RGB/CMYK 并保留 dpi；压缩名归一化；preflight 的 measured 全部来自真实文件读取（魔数/MediaBox/BoundingBox/Pillow dpi 与 mode/字体字典/文件大小）。
- **诚实红线**：measured 不抄配置、不估算；不虚报软件兼容；不玩 dpi 标签；任一项不达标 pass=false。
- **脚本**：`export_artwork.py` 纯 matplotlib + Pillow 实现，已按 TIFF/PDF/EPS 三种格式实测通过。

## 好效果

- **实测验证**：用自备 `make_figure()` 样例实测——TIFF 导出后 preflight 各项 required/measured/pass 正确，`all_pass=true`（格式 tiff、宽 3.5in、高 2.8in、dpi 300、RGB、LZW 压缩、线宽 1.5、文件大小符合）；PDF 与 EPS 路径同样 `all_pass=true`，且 PDF 字体嵌入项实测通过。
- **修过的真实问题**：初版 `bbox_inches="tight"` 导致尺寸偏离（3.5→3.43in）、Pillow 重存丢 dpi（300→1.0）、默认 RGBA 未转 RGB、`tiff_lzw` 与 `lzw` 不归一——逐一修复后全部通过，说明 preflight 是真实实测而非走过场。
- **限制**：EPS/PDF 的透明度支持有限，不支持的项如实 pass=false 并说明；Pillow 缺失时 TIFF 属性标 `unreported`，不编造。

（本说明为提交材料，非正式案例结果；正式案例由平台固定运行。）
