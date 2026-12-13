---
name: academic-ppt-template-fit
description: >-
  把源论文与图表真正套进指定 PPT 模板并适配版式：识别母版/版式/占位符结构并把内容
  写入正确版式、保留主题字体与主题色，在固定版心内处理文本框溢出/长标题/多图并排/
  跨页一致（形成可解释的字号与间距阶梯），按容器等比缩放或裁切图表并统一图号引用，
  对整册批量统一页脚/页码/标题位置/留白/字号层级并校验导出与 pptx 渲染一致。当任务
  需要 PPT 模板套用、版式适配、字体配色规范、图表适配或批量一致性校验时使用。
---

# 学术 PPT 模板与格式适配（academic-ppt-template-fit）

把源论文与图表**真正套进指定模板**，而不是把段落粘进默认模板。判断做没做对，看三件事：指定模板是否被真实套用（母版、版式、占位符继承关系可查）；页内内容与源论文和图表是否对得上；整册版式与导出结果能否被他人按记录复跑并逐页核对。

## 运行时工具（主路径，必读）

运行时提供 `office-renderer`（docx/pptx→PDF/PNG）、`scientific-python`、`pdf-text-tool`、`pdf-render-tool`、`font-discovery`（定位中英文字体）。

- **读模板/写 PPTX**：`python-pptx`（`python -m pip install python-pptx`）；用 `slide_masters`/`slide_layouts`/`placeholders` 识别母版、版式、占位符结构。
- **确定性助手脚本**：本 Skill 安装在 `/skills/weekly-skill/`，脚本绝对路径 `/skills/weekly-skill/scripts/template.py`。在 Bash 里用 `python` 或 `python3` 实际执行：

```bash
cd /app/work
python /skills/weekly-skill/scripts/template.py font-scale --text "长标题" --width-cm 12 --base-pt 20 --min-pt 12
python /skills/weekly-skill/scripts/template.py fit-figure --img-w 1200 --img-h 800 --box-w 10 --box-h 6
python /skills/weekly-skill/scripts/template.py consistency pages.json
python /skills/weekly-skill/scripts/template.py inspect template.pptx
```

**必须实际执行脚本/代码生成可编辑 PPTX**（`/app/output/` 下要有可打开的 .pptx + 导出 PDF/PNG），不能用文字描述替代。
- **渲染检查**：`office-renderer` 导出 PDF/PNG，与 pptx 逐页比对。
- 脚本失败就跳过，用推理完成并写证据；成品、模板继承记录、导出件、偏差记录必须真实生成到 `/app/output/`，且无论成败都写 `/app/output/result.json`。

## 何时使用

- 任务要求 PPT 模板套用、版式适配、字体配色规范、图表适配、批量一致性校验。
- 输入有 `/input/case.json`、`/input/task.md`，材料含论文、模板 PPTX、可能的起始 deck。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`。
- `/input/task.md`：任务说明。
- 材料：论文（PDF/全文）、模板 PPTX、可选的起始 deck。
- 工作目录 `/app/work`，最终产物 `/app/output/`（pptx + 导出 PDF/PNG + 模板继承记录 + 偏差记录 + `result.json`）。

**先读 `case.json`、`task.md`、论文、模板，再动手。** 论文与模板是唯一事实依据。

## 核心流程（按序执行）

1. **读边界**：读 `case.json`/`task.md`，确定论文/模板路径、`output_contract`。
2. **读模板结构**：`python-pptx` 读取母版、版式、占位符（类型/位置/尺寸）、主题字体与主题色，产出 `template_map`（可查的继承关系）。
3. **读论文 + 提取主线**：研究问题/方法/结果/结论/局限，页级主张与图表引用（与源一致）。
4. **内容写入正确版式**：按页类型选对应版式（封面/章节/内容/图表/结论），内容写入正确占位符；占位符缺失用最接近的版式并记录。
5. **版式约束**：固定版心内定位对齐；文本框溢出→换行/精简（保留术语），不把字号压到不可读；形成字号间距阶梯。
6. **字体颜色**：中英字体搭配、字号层级、主题色与强调色、对比度与印刷可读性；字体缺失用 `font-discovery` 定位或回退。
7. **图表适配**：按容器等比缩放或裁切，保留坐标轴/图例可读；统一图号与正文引用；矢量位图混排规则。
8. **批量一致性**：整册统一页脚、页码、标题位置、留白、字号层级；校验文件完整性与导出结果。
9. **导出校验**：`office-renderer` 导出 PDF/PNG，与 pptx 逐页比对，记录字体替换/图片丢失/备注错位。
10. **产出**：pptx + 导出件 + 模板继承记录 + 偏差记录 + `result.json`。

## 模板套用（母版/版式/占位符继承）

- **读结构**：`slide_masters` → `slide_layouts` → `placeholders`，记录每版式的占位符类型/位置/尺寸，产出 `template_map`。
- **写入正确版式**：封面用 title 版式、章节用 section header、内容用 title+content、图表用 picture 版式；不把内容硬塞进一个版式。
- **保留主题**：用主题字体与主题色，不覆盖母版配色与页脚。
- **占位符缺失**：用最接近的版式 + 记录 `change_log`，不新建文本框破坏母版。
- **继承可查**：每个 slide 记录其 layout/master 来源，供复跑核对。

## 版式约束（版心/溢出/阶梯）

- **版心**：内容定位在固定版心内，对齐统一（左对齐/居中按页类型）。
- **溢出处理**：标题过长→换行或精简（保留术语）；正文溢出→删冗余、分页，**不把字号压到不可读**（正文 ≥ 可读下限）。
- **字号阶梯**：标题 / 小节 / 正文 / 注释 形成可解释的层级（如 28/20/16/12），全册一致。
- **多图并排**：按容器均分，等宽等高，留统一间距。

## 字体与颜色

- **中英搭配**：中文用中文字体、西文用匹配西文字体，混排统一基线；`font-discovery` 定位。
- **字号层级**：全册一致（标题/正文/注释/页脚）。
- **主题色与强调色**：正文用主题色，强调用强调色；连续量不用彩虹色。
- **对比度与印刷**：正文/背景对比度足够，色盲友好 + 灰度可辨；打印版式不依赖颜色区分。

## 图表适配

- **等比缩放**：图按容器等比缩放，**不拉伸变形**；超出版心时等比裁切或缩小。
- **可读性**：缩放后坐标轴刻度、图例、标注仍可读；不可读则重绘或分页放大。
- **图号统一**：图号与正文引用一一对应；图注与图上标注一致。
- **矢量位图混排**：矢量图用可编辑格式，位图保 300dpi；混排时统一尺寸与边框。

## 批量一致性与校验

- **统一规则**：页脚、页码、标题位置、留白、字号层级全册统一应用，不只修封面和前三页。
- **校验**：处理后逐页检查继承关系、字体、图号、占位符；导出后比对 PDF/PNG 与 pptx 一致性。
- **偏差记录**：每处偏差写 `change_log`（改了什么、为什么、可回退）。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "template_map": [{"layout": "Title Slide", "master": "Master1", "placeholders": [{"idx": 0, "type": "title"}]}],
  "deck": {"path": "/app/output/deck.pptx", "slide_count": 10, "editable": true, "inheritance_ok": true},
  "export": {"path": "/app/output/deck.pdf", "render_ok": true, "matches_pptx": true},
  "font_color": {"cn_font": "微软雅黑", "en_font": "Arial", "hierarchy": [28, 20, 16, 12]},
  "figure_adaptation": [{"ref": "图1", "disposition": "scaled", "aspect_ratio_kept": true}],
  "consistency": {"footer_ok": true, "page_number_ok": true, "title_position_ok": true},
  "deviations": [{"page": 3, "what": "正文换行", "why": "溢出"}],
  "evidence_map": [{"page": 1, "source": "图1, p.3", "verified": true}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **pptx、导出件、模板继承记录、偏差记录真实存在**于 `/app/output/`。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 异常处理

| 情况 | 处置 |
|---|---|
| 模板缺版式/占位符 | 用最接近版式，写 `change_log`，不破坏母版 |
| 文本框溢出 | 换行/精简（保留术语），不把字号压到不可读 |
| 字体缺失 | `font-discovery` 定位或回退，记录 `uncertainty` |
| 图表源失效/不可取数 | 标 `unreported` 或引用原图，不拉伸变形 |
| 图表拉伸变形 | 等比缩放重做，写 `conflicts` |
| 只修了部分页 | 批量统一应用，逐页校验 |
| 导出字体替换/图片丢失 | 记录偏差，修到与 pptx 一致 |
| PDF 加密/公式为图片 | `unable_to_judge` 或标 `uncertainty`，不猜 |

## 输出前硬门（缺一即 partial）

1. **模板真实套用**：母版/版式/占位符继承关系可查，内容写入正确版式，主题字体色保留。
2. **版式不崩**：文本框溢出已处理，不靠字号压到不可读，字号间距阶梯一致。
3. **字体颜色合规**：中英搭配、字号层级、主题色强调色、对比度达标。
4. **图表不变形**：等比缩放/裁切，坐标轴图例可读，图号与引用一致。
5. **批量一致**：页脚/页码/标题位置/留白/字号全册统一，不只修封面前三页。
6. **导出一致**：PDF/PNG 与 pptx 渲染一致，字体替换/图片丢失记录并处理。
7. **诚实**：字段与 `output_contract` 一致，偏差/失败不静默。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、论文、模板，模板母版/版式/占位符结构清楚。
- [ ] 内容写入正确版式，继承关系可查，主题字体色保留。
- [ ] 文本框溢出已处理，字号间距阶梯全册一致。
- [ ] 中英字体搭配、对比度、主题色强调色合规。
- [ ] 图表等比缩放/裁切，不变形，图号与引用一致。
- [ ] 页脚/页码/标题位置/留白批量统一，逐页校验。
- [ ] 导出 PDF/PNG 与 pptx 一致，偏差记录齐全。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
