# SUBMISSION

## 好任务

本作品面向“规范导出与文件检查”：输入公开的 12 字段要求 JSON 和提供 `make_figure()` 的 matplotlib 作图脚本，输出指定 `file_name` 的单页 TIFF/PDF/EPS、实测 `preflight.json` 和 `result.json`。检查覆盖真实格式、毫米尺寸、DPI、TIFF 颜色/压缩、矢量字体/线宽、禁止透明度时的拼合和文件大小。

它解决的是交付阶段的可复现问题：入口位置不符合自动评测契约、物理尺寸被紧边界裁切改变、只改 DPI 标签、Alpha 被直接丢弃、字体或细线不合规，以及报告照抄参数而非读取最终文件。不新增科学数据分析，不重设计科研图内容，不声称未运行的外部软件兼容性。

## 好作品

- **正式入口**：根目录 `export_artwork.py` 自包含全部逻辑，可直接执行 `python -X utf8 export_artwork.py <要求.json> <作图脚本.py> <输出目录>`；单独复制该文件后也不依赖安装、辅助模块或 cwd。`scripts/export_artwork.py` 保留旧路径兼容，通过 `__file__` 的绝对解析定位根入口。
- **指导与参考**：`SKILL.md` 给出固定命令、12 字段、条件必填 checks 和失败处理；`references/export-reference.md` 记录导出/测量方法与确定失败；`tests/test_export.py` 是仅用标准库 unittest 的真实 CLI 回归测试。
- **导出**：宽度使用 `width_mm`，高度按原纵横比并受 `max_height_mm` 限制；TIFF 由 FigureCanvasAgg 按目标 DPI 真实渲染后写 RGB/CMYK/Grayscale 和 LZW/raw；PDF/EPS 保留矢量，支持 Type 42 字体嵌入或文字/mathtext 转路径。
- **真实性**：TIFF 读最终像素、DPI、mode、压缩和 ExtraSamples；PDF 读 MediaBox、字体对象、内容流描边、图像显示矩阵和透明度，存在 pymupdf/pypdf 时进一步读取；EPS 读 BoundingBox、实际字体块和 setlinewidth。线宽不是 rcParams 汇报，文件大小按最终字节数除以 `1024*1024`。
- **边界处理**：禁止透明度时按白底公式拼合；PDF `interpolation="none"` 位图改为 nearest 重采样以满足有效放置 DPI，但不声称恢复原生细节。无 Ghostscript、Inkscape、TeX、网络或安装依赖。
- **报告**：顶层 `file/checks/all_pass`，每项恰好有 `required/measured/布尔 pass`；按格式和位图/LZW/透明度条件生成必填键。缺库、作图异常或测量失败返回退出码 1、`status=partial` 和真实 false 项，不删键掩盖失败。

## 好效果

2026-12-23 在本机 Python 3.12.14、matplotlib 3.11.2、numpy 2.5.3、Pillow 12.3.0 实际运行：

```text
python -X utf8 -m unittest discover -s tests -v
Ran 11 tests in 23.415s
OK (skipped=1)
```

即 **10 项通过、1 项明确跳过**。测试每次都把根 `export_artwork.py` 单独复制到隔离目录，并从无关 cwd 调用真实 CLI；另测了旧 scripts 入口。实际完成了 9 次成功导出执行，覆盖 TIFF RGB/LZW、CMYK/LZW、Grayscale/raw，PDF/EPS embed 与 outline，以及含 `interpolation="none"` 位图的 PDF 有效 DPI；成功样例的 `all_pass=true` 且 schema/条件键通过断言。两个预期失败测试分别验证缺少 `make_figure()` 和模拟缺少 matplotlib，均返回 1、`status=partial`、`all_pass=false`，并保留完整 checks。

本机没有 pymupdf（fitz）和 pypdf，因此第 11 项 pymupdf 独立 PDF 渲染/文本提取复核明确 **skip**，没有声称运行过；本地 PDF 检查实际使用的是标准库对象/Flate 内容流解析。没有把跳过项计入通过项。

限制：严格输入校验会拒绝缺 12 字段、扩展名与格式不一致或不合法取值；文件超过上限、无法测量或 artist 无法按规范调整时如实 `pass=false`，不保证所有任意图稿都能自动满足互相冲突的限制。未做 Ghostscript、Inkscape 或外部阅读器兼容性验证。
