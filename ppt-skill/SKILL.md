---
name: paper-to-academic-ppt
description: >-
  把一篇论文或研究材料转成可讲、可核验、可编辑的学术 PPT：提取研究问题/方法/结果/
  限制形成叙事主线，设计页级主张与讲解顺序，按模板生成可编辑演示文件并写讲稿备注
  （备注不重复页面文字），为每页保留论文图/表/章节定位，检查真实 PDF/PNG 导出与可编辑性。
  当任务需要论文转 PPT、学术汇报幻灯片、演示文稿生成或页级证据映射时使用。
---

# 论文转学术 PPT（paper-to-academic-ppt）

把论文从“连续叙述”重写成“页级离散表达”：一页一个主张，主张背后挂着论文的图/表/结论，在给定模板里排得下、讲得通、打开就能放映。判断标准：主线与论文贡献一致；每页可回溯到图/表/章节/页码；成品可打开、播放、编辑，并有真实导出件与复跑记录。

## 运行时工具与确定性闭环（主路径，必读）

运行时可使用 `office-renderer`（PPTX→PDF/PNG）、`scientific-python`、`latex-compiler`、`pdf-text-tool`、`pdf-render-tool`；以本次环境实测为准。**必须实际执行代码生成 PPTX，必须实际导出 PDF 和逐页 PNG**，不能用计划、推理或文字路径替代二进制产物。

本 Skill 安装在 `/skills/weekly-skill/`，唯一助手为 `/skills/weekly-skill/scripts/deck.py`，不依赖其他 Skill。脚本自身不安装依赖。`build` 需要当前环境已有的 `python-pptx`；不可用时明确返回 2、不伪造 PPTX/result，Agent 可改用题面已有 Office 工具，但最终缺产物必须 `partial`。

```bash
cd /app/work
python /skills/weekly-skill/scripts/deck.py validate outline.json --max-pages 20
python /skills/weekly-skill/scripts/deck.py evidence outline.json --paper paper.json
python /skills/weekly-skill/scripts/deck.py check outline.json --paper paper.json
python /skills/weekly-skill/scripts/deck.py build outline.json \
  --template /input/template.pptx \
  --out /app/output/deck.pptx \
  --report /app/work/build.json
```

- **接口兼容**：`build outline.json -o out.pptx` 仍可用；也支持 `--outline outline.json`。`--out /app/output` 这种目录形式会写 `/app/output/deck.pptx`。
- **普通命令不碰最终 JSON**：`validate/evidence/check/build/verify-artifacts` 只写自己的报告或交付件，绝不隐式写 `/app/output/result.json`，也绝不默认 `success`。只有文末 `finalize` 能写最终 `result.json`。
- **退出语义**：结构/证据不一致及 `build`/`verify-artifacts` 的 `ok=false` 返回 1，报告仍保留；参数、依赖或运行异常返回 2。先生成诚实部分产物，再增量修复。
- **证据科学核验**：`build` 同时生成 `evidence_map.json`，其中 `verified=false` 是待核验标记。Agent 必须对照原论文逐页检查来源、编号、数值、单位和结论后，将每页改为 JSON `true`；不能用字符串 `"true"`。

## 何时使用与输入约定

- 任务要求论文/研究材料转学术 PPT、演示文稿、页级证据映射或讲稿备注。
- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`（含听众/时长/页数等）。
- `/input/task.md`：任务说明；材料含论文 PDF/全文、模板 PPTX，可能有起始 deck。
- 工作目录 `/app/work`；最终产物 `/app/output/`：可编辑 PPTX + 实际 PDF + 逐页 PNG + 页级证据映射 + `result.json`。

**先读 `case.json`、`task.md`、实际论文、模板/起始 deck，再动手。** 实际文件是唯一事实依据，不依据错误领域标签补造内容。若有起始 deck，优先用 `python-pptx` 在原页面实例中适配，保留其 layouts/masters；`build` 用于从大纲重建页面，模板示例页会删除，但 layouts/masters 保留。

## 核心流程（按序执行）

1. **读边界**：确定论文、模板/起始 deck、听众、时长、页数上限与 `output_contract`。
2. **读论文**：PDF 用 `pdf-text-tool` 提取；定位标题、摘要、引言、方法、结果、图、表、结论、局限的章节/页码。图表资产用 `pdf-render-tool` 实际截取，不能虚构。
3. **提取主线**：研究问题→核心做法→关键证据→结论→局限；区分主结论与支撑细节。
4. **设计页结构**：一页一个主张，决定图表引用与讲解顺序，按听众/时长控制信息密度。
5. **证据映射**：每页写图/表/章节/页码；`figure_refs` 与页面引用一致；图表类型不能混淆。
6. **写讲稿备注**：每页写过渡、强调点与被问时的补充证据，不重复页面文字。
7. **真实 build**：按模板 layouts/placeholders 生成；检查 build report 的页数、逐页文字、notes、图片数和 `deviations`。
8. **真实渲染**：用 `office-renderer` 导出 PDF 和每页一张 PNG，放入本 deck 独立目录；逐页视觉检查字体、溢出、项目符号、图像裁切和母版。
9. **独立核验与收束**：运行 `verify-artifacts`，准备 result draft，最后仅运行 `finalize`。

## 大纲与 build 示例（仅为接口示例，非正式案例答案）

`/app/work/outline.json`：

```json
{
  "narrative": {
    "question": "论文要回答的问题",
    "method": "核心方法与创新",
    "evidence": ["图3：主要证据及其结论"],
    "conclusion": "论文自己的结论",
    "limitations": "论文声明的边界"
  },
  "pages": [
    {
      "page": 1,
      "role": "result",
      "title": "方法在指定数据集上降低误差",
      "points": ["保留全部对照组", "误差数值与单位见原图"],
      "figure_refs": ["图3"],
      "source": {"type": "figure", "ref": "图3", "page": 5},
      "notes": "过渡：由方法转到证据。强调：结论仅适用于该数据集。补充：被问时说明对照设置。",
      "images": [{"path": "assets/figure3.png", "ref": "图3", "caption": "原图，见论文图3"}]
    }
  ]
}
```

正文使用 `points` 字符串数组或 `body` 字符串/字符串数组，二选一。图片路径相对 outline 文件；只插入真实存在且可解析的图片并等比 contain，缺图记入 `deviations` 且 `ok=false`。可用真实 `layout` 名称或零基整数 `layout_index`，二选一；未指定时扫描真实标题/正文占位符，**不假定 layout[1]**。槽位不足才在页面实例补文本框，不改母版；无图时保留模板几何，有图时只调整正文/图片区域避免重叠。

`build` 保存到临时文件后用 `python-pptx` 重开，逐页核对页数、标题、正文、图片数和 notes，再替换目标 PPTX；按真实 slide 尺寸检查本次正文/图片越界，模板背景及 layout/master 不纳入。新页备注通过 `notes_slide` 实际创建并回读，不能因 `has_notes_slide=false` 而跳过。report 记录实际页数、notes 页数、证据映射路径、模板示例页删除数、布局选择和所有偏差。

`/app/work/paper.json` 只放从论文实际定位的清单，例如：

```json
{"figures": ["图1", "图3"], "tables": ["表1"]}
```

`validate/check` 将仅“方法/结果/讨论/结论/Methods/Results”等栏目名判为需改成页级主张（明确 `role=cover/section` 可豁免）；备注只复制全部或部分页面文字会报错。`check` 按 `(figure/table, 编号)` 核对 points/body、`figure_refs` 与 `source.type/ref`，避免图表类型错位或正文引用未声明。

## 叙事骨架与页结构（保留的内容规则）

- **研究问题**：论文要回答什么，不照抄摘要。
- **核心做法**：方法关键思路与创新点，一两句话。
- **关键证据**：支撑结论的主要图/表/实验，编号 + 一句话结论。
- **结论/局限**：论文自己的结论、明说局限与适用边界，不拔高。
- **一页一个主张**：标题是主张，不是“结果”“方法”等空泛词；单页要点 ≤5，短语优先，最多标题→要点→子要点三层。
- **主线必需页齐全**：背景/问题/方法/结果×N/结论/局限；支撑细节进备注或附录，页数不得超限。
- 不按段落顺序搬运；不把示意图当实验数据；不把他人结果当本文结果。

## 图表引用、证据与备注（保留的质量红线）

- 页内“图3”“表2”必须存在于论文且含义一致；数值、单位、方法名、结论逐字核对，不按印象取整。
- 每页来源写图/表/章节/页码；示意图/流程图标明示意，他人结果标出处。公式为图片时引用位置，不猜着重排。
- 备注包括**过渡 + 强调点 + 补充证据**；它是“怎么讲”，不是把标题和要点复制一遍。
- `evidence_map` 每页必须有整数 `page`、非空 `source`、布尔 `verified`；最终 success 前逐页 `verified=true`。脚本只独立验证映射结构/覆盖，不把结构通过冒充科学准确性认证。

## 模板约束与版面适配

- 使用模板标题/正文/图片占位符及字号、配色、页脚，不擅自改母版。
- 长标题换行或精简但保留术语；多图等比缩放；大表格精简列或拆页。
- 源 PPTX 的文本、图形、图片须可逐页编辑，不能把整页渲染成一张图片冒充可编辑稿。
- 字体缺失时记录 `uncertainty`；不得为了“修好”而任意替换字体或大规模改视觉风格。

## 实际 PDF/PNG 与结构核验

先实际导出，再执行：

```bash
python /skills/weekly-skill/scripts/deck.py verify-artifacts \
  --deck /app/output/deck.pptx \
  --pdf /app/output/deck.pdf \
  --png-dir /app/output/png \
  --evidence-map /app/output/evidence_map.json \
  --expected-slides 10 --require-pdf --require-png \
  --require-notes --require-evidence \
  --out /app/output/verification.json
```

该命令执行 PPTX ZIP CRC、XML 页面顺序/文字/notes 解析；有 `python-pptx` 时再重开语义核验。核对实际页数/上限、每页备注、证据覆盖、PDF 页数和逐页 PNG 数量/格式。PDF 页数按 **pypdf → PyMuPDF(fitz) → pdfinfo** 使用当前已有后端并记录尝试；全部不可用时才回退到未压缩 `/Type /Page` 扫描，明确 `page_count_limitation`，找不到页对象则失败关闭，不把 0 当页数。脚本不自动安装这些后端。

`render_ok/matches_pptx` 只表示结构、PDF 页数与 PNG 数量匹配；`visual_qc=false` 是默认值，**不能替代 Agent 对实际 PNG 的逐页视觉检查**。导出或视觉检查失败时最终不得报 success。

## 输出契约与 finalize（唯一写 result.json 的入口）

先按 `case.json` 的原始 `output_contract` 写 `/app/work/result_draft.json`，保留契约要求的全部字段，并可包含：

```json
{
  "case_id": "<与 case.json 完全相等>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "narrative": {"question": "...", "method": "...", "evidence": ["图3: ..."], "conclusion": "...", "limitations": "..."},
  "outline": [{"page": 1, "role": "result", "title": "主张", "points": ["..."], "figure_refs": ["图1"], "source": {"type": "figure", "ref": "图1", "page": 3}}],
  "deck": {"path": "/app/output/deck.pptx", "slide_count": 10, "editable": true},
  "export": {"path": "/app/output/deck.pdf", "png_dir": "/app/output/png"},
  "evidence_map": "/app/output/evidence_map.json",
  "speaker_notes": {"provided": true, "style": "transition+emphasis+backup"},
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

最后精确执行：

```bash
python /skills/weekly-skill/scripts/deck.py finalize \
  --case /input/case.json \
  --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

`finalize` 严格核对 `case_id`，识别 `required_fields/fields/required`、`artifacts/required_files/required_outputs/deliverables/outputs/files`、`require_pdf/require_png/require_notes/require_evidence`、`slide_count/max_pages/page_limit/max_slides/slide_limit/slides` 等字段，保留 draft 的其他原字段。无论契约是否显式列出，本题 success 都必须有真实 PPTX、PDF、逐页 PNG、每页 notes 和证据映射。

它独立重跑产物核验，以实测覆盖 `deck.slide_count/editable`、`export.render_ok` 和 `verification`；检查必填字段/文件、页数、备注、证据覆盖及 `verified=true`。缺产物、契约不可识别、声明值不一致、自报渲染成功但未通过实测均会非 success 并写具体 `status_reason`。最终 JSON 原子写入后重读并比较完整内容。`partial` 也应执行 finalize 落盘；`unable_to_judge/refused` 在有核验问题时会保留原状态并补充原因。

## 异常处理

| 情况 | 处置 |
|---|---|
| PDF 加密/无法提取 | `unable_to_judge`，说明缺什么，不猜 |
| 公式为图片 | 标 `uncertainty`，引用图号/页码而非重排 |
| 图表无法提取 | 标 `unreported`，写来源页码，不伪造图 |
| `python-pptx` 不可用 | build 明确失败；改用已有 Office 工具或 `partial`，不自动安装 |
| 模板占位符不足 | 最接近布局或页内补槽位，写 `change_log`，不改母版 |
| 字体缺失 | 标 `uncertainty`，不擅换字体 |
| 页数超限 | 合并支撑页、精简要点，写 `change_log` |
| PDF/PNG 导出或渲染失败 | 保留真实部分产物，最终非 success，不伪造导出件 |
| 证据未核实/缺页 | 补查原论文；无法核实则非 success 并定位页码 |

## 输出前硬门（缺一即非 success）

1. 主线齐全且与论文贡献一致；页级主张与页序可讲。
2. 每页来源、图表编号、数值/单位/方法名/结论经原文核验，证据映射覆盖全部页面。
3. 每页备注有过渡/强调/补充证据，不重复页面文字。
4. 模板 layouts/占位符/字号/配色/页脚合规，源 PPTX 可编辑。
5. PDF/PNG 为本次实际导出，页数与 PPTX 一致，逐页视觉检查通过。
6. `result.json` 保留原 `output_contract` 字段，`case_id` 严格相等，状态与不确定性诚实，且只由 finalize 写入。

## 本地自查（提交 Skill 时）

```bash
python -m unittest discover -s /skills/weekly-skill/tests -v
```

测试只用标准库即可运行结构/契约/PDF/PNG 回归；`python-pptx` 缺失时真实 build 集成测试会明确 `skipped`，不能把 skip 写成集成通过。
