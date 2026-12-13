---
name: figure-export-preflight
description: >-
  按给定技术规范导出科研图稿并逐项检查实际生成文件：读取技术要求（文件名、格式、
  尺寸、分辨率、颜色模式、压缩、字体、透明度、线宽、文件大小），调用作图脚本的
  make_figure() 导出 TIFF/PDF/EPS，再对真实文件实测各项属性，生成 preflight.json
  （required/measured/pass 与 all_pass）。预检必须来自真实文件实测，不虚报兼容、
  不改 dpi 标签谎称高分辨率。当任务需要图稿规范导出、文件格式检查或预检报告时使用。
---

# 科研绘图·规范导出与文件检查（figure-export-preflight）

把科研图稿按给定规范导出，并对**真实生成的文件**逐项检查。判断做没做对，看四点：文件是否符合技术要求；能否正常读取/渲染且图文完整；矢量/字体/图像属性是否保留；`preflight.json` 是否真实准确。

## 运行时脚本契约（必读）

平台按固定方式调用导出脚本：

```
export_artwork.py <要求.json> <作图脚本.py> <输出目录>
```

- `<要求.json>`：技术配置（file_name、格式、物理尺寸、分辨率、颜色模式、压缩、字体、透明度、线宽、文件大小限制等）。
- `<作图脚本.py>`：提供 `make_figure()` 函数，返回 matplotlib Figure（待导出的图稿）。
- `<输出目录>`：写导出的图文件 + `preflight.json`。

**脚本位置**：本 Skill 被安装到 `/skills/weekly-skill/`，导出脚本的绝对路径是：

```
/skills/weekly-skill/scripts/export_artwork.py
```

**必须实际执行它（不是只描述步骤）**。在 Bash 里运行（`python` 或 `python3` 哪个可用用哪个）：

```bash
cd /app/work
python /skills/weekly-skill/scripts/export_artwork.py <要求.json> <作图脚本.py> /app/output
```

脚本会在 `/app/output/` 写出图文件 + `preflight.json`，并把 JSON 结果打到 stdout。**先把这条命令跑起来，拿到 stdout 的 JSON 再继续**；不要在没有执行脚本的情况下编造 measured 数值。若 `python` 与 `python3` 都不可用，再用可用的 Python 工具运行同一脚本。

## 何时使用

- 任务要求图稿规范导出、TIFF/PDF/EPS 导出、文件属性检查、preflight 报告。
- 输入有 `/input/case.json`、`/input/task.md`、技术要求 JSON、提供 `make_figure()` 的作图脚本。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`。
- `/input/task.md`：任务说明。
- 材料：技术要求配置文件（JSON）+ 作图脚本（提供 `make_figure()`）。
- 工作目录 `/app/work`，最终产物 `/app/output/`（图文件 + `preflight.json` + `result.json`）。

**先读 `case.json`、`task.md`、要求.json、作图脚本，再导出。** 要求.json 与作图脚本是唯一事实依据。

## 核心流程（按序执行）

1. **读边界**：读 `case.json`/`task.md`，确定要求.json 与作图脚本路径、`output_contract`。
2. **读技术要求**：逐项记录 file_name、格式（TIFF/PDF/EPS）、物理尺寸、分辨率 dpi、颜色模式、压缩、字体、透明度、线宽、文件大小限制。
3. **读作图脚本**：确认 `make_figure()` 存在，返回 matplotlib Figure；记录其内容（标题、轴、图例、字体）。
4. **导出**：在 Bash 里实际运行 `python /skills/weekly-skill/scripts/export_artwork.py <要求.json> <作图脚本.py> /app/output`，按规范导出（尺寸/分辨率/颜色模式/压缩/字体/透明度/线宽全部按配置设置）。脚本把结果 JSON 打到 stdout。
5. **实测检查**：脚本对真实导出文件逐项实测（见「实测项」），并把 `preflight.json` 写到 `/app/output/`（每项 required/measured/pass + all_pass）。
6. **写 result.json**：读 `/input/case.json` 的 `case_id` 与 `output_contract`，把脚本 stdout 的 JSON 结果 + 导出的文件路径 + preflight 路径整理进 `/app/output/result.json`（字段见「输出契约」）。**无论脚本成功或失败，都必须写出 result.json**：成功写 success，失败写 partial + status_reason，绝不因为脚本报错就不写 result.json。

## 实测项（preflight 必须真实实测）

| 项 | 实测方法 |
|---|---|
| 格式 | 文件扩展名 + 魔数（PDF: `%PDF`；EPS: `%!PS-Adobe`；TIFF: `II*`/`MM*`） |
| 物理尺寸 | 矢量：解析 BoundingBox/MediaBox；位图：Pillow `size` + `dpi` 换算英寸 |
| 分辨率 | TIFF：Pillow `info['dpi']`；矢量：写"vector"或按尺寸换算有效 dpi |
| 颜色模式 | Pillow `mode`（RGB/CMYK/L）或解析 PDF 色彩空间 |
| 字体嵌入 | 解析 PDF/EPS 的字体字典（/FontFile2、/FontFile3 = 已嵌入；仅 /Type1 无 FontFile = 未嵌入） |
| 透明度 | 位图 alpha 通道 / PDF 透明度组 |
| 线宽 | 从 rcParams/Figure 实际读取的值（导出前设置，报告实测设置值） |
| 文件大小 | `os.path.getsize()` 实测字节数 |

## 诚实红线（违反即失分）

1. **preflight 必须来自真实文件实测**：measured 是读文件得到的值，不是抄配置、不是估的。
2. **不虚报兼容**：没在某个外部软件实际打开测试，绝不写"已验证 XX 软件兼容"。
3. **不玩 dpi 标签**：对内嵌位图/栅格化输出，不得把改文件头 dpi 标签或简单插值放大谎称为"恢复原生高分辨率细节"。
4. **all_pass 如实**：任一项不达标，该项 pass=false，all_pass=false。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "exported": {"file": "/app/output/fig.tiff", "format": "TIFF", "size_bytes": 123456},
  "preflight": {"path": "/app/output/preflight.json", "all_pass": true,
    "items": [{"metric": "dpi", "required": 300, "measured": 300, "pass": true}]},
  "evidence": [{"claim": "dpi 实测 300", "source": "Pillow 读取 TIFF info['dpi']"}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **导出的图文件与 preflight.json 真实存在**于 `/app/output/`。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 最小调用示例（端到端，示意输出）

```bash
# 1. 读输入，拿到要求.json 与作图脚本路径（来自 /input/case.json 的材料清单）
# 2. 实际执行导出脚本：
python /skills/weekly-skill/scripts/export_artwork.py /input/requirements.json /input/make_fig.py /app/output
# 3. 脚本 stdout 示意（节选）：
# {"status":"success","exported_file":"/app/output/fig.tiff","preflight":{"all_pass":true,
#   "items":[{"metric":"format","required":"tiff","measured":"tiff","pass":true},
#            {"metric":"dpi","required":300,"measured":300,"pass":true}, ...]}}
# 4. 据此写 /app/output/result.json（case_id 取自 /input/case.json）：
# {"case_id":"<case.json 的 case_id>","status":"success",
#  "exported":{"file":"/app/output/fig.tiff","format":"TIFF"},
#  "preflight":{"path":"/app/output/preflight.json","all_pass":true, ...}}
```

（以上为示意，正式案例按 `/input/case.json` 的 `output_contract` 与材料路径执行。）

## 异常处理

| 情况 | 处置 |
|---|---|
| 作图脚本无 make_figure() | `status=unable_to_judge`，说明缺什么，不猜 |
| 目标格式不支持某项（如 EPS 透明） | 尽力而为，preflight 该 pass=false 并说明限制 |
| 字体缺失/无法嵌入 | 标 `uncertainty`，preflight font 项如实 false |
| 文件大小超限 | preflight 该 pass=false，报告实测值 |
| 实测工具缺失（如无 Pillow 读 TIFF） | 用可用的方法实测，测不到标 `unreported`，不编造 |
| 导出/渲染失败 | 标 `partial`，说明原因，不空输出 |

## 输出前硬门（缺一即 partial）

1. **图文件真实导出**：按 file_name 的名称与格式（TIFF/PDF/EPS）写出。
2. **preflight 真实实测**：measured 来自读文件，required/measured/pass 齐全，all_pass 如实。
3. **技术指标全覆盖**：格式、尺寸、分辨率、颜色模式、压缩、字体、透明度、线宽、文件大小逐项检查。
4. **诚实**：不虚报兼容、不玩 dpi 标签、不编造实测值。
5. **字段一致**：`result.json` 含 `case_id`，字段与 `output_contract` 一致。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了要求.json、作图脚本，逐项记录技术指标。
- [ ] 导出格式/文件名/尺寸/分辨率/颜色模式/压缩/字体/透明度/线宽按配置设置。
- [ ] preflight 每项 required/measured/pass 齐全，measured 来自真实文件。
- [ ] 矢量/字体/透明度按要求保留（矢量格式未误栅格化）。
- [ ] all_pass 如实，任一项不达标即 false。
- [ ] 不虚报兼容、不玩 dpi 标签。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
