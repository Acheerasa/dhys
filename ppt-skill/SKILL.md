---
name: paper-to-academic-ppt
description: >-
  把一篇论文或研究材料转成可讲、可核验、可编辑的学术 PPT：提取研究问题/方法/结果/
  限制形成叙事主线，设计页级主张与讲解顺序，按模板生成可编辑演示文件并写讲稿备注
  （备注不重复页面文字），为每页保留论文图/表/章节定位，检查导出渲染与可编辑性。
  当任务需要论文转 PPT、学术汇报幻灯片、演示文稿生成或页级证据映射时使用。
---

# 论文转学术 PPT（paper-to-academic-ppt）

把论文从"连续叙述"重写成"页级离散表达"：一页一个主张，主张背后挂着论文的图/表/结论，在给定模板里排得下、讲得通、打开就能放映。

判断做没做对，看三件事：主线是否与论文自身贡献一致（不是按段落搬运）；每一页能否回溯到论文的图、表、章节或数据；成品能否在指定模板与软件版本正常打开、播放、编辑，并由他人按记录复跑出同一版式。

## 运行时工具（主路径，必读）

运行时提供 `office-renderer`（渲染 docx/pptx→PDF/PNG）、`scientific-python`、`latex-compiler`、`pdf-text-tool`、`pdf-render-tool`。

- **生成/编辑 PPTX**：用 `python-pptx`（`python -m pip install python-pptx`，标准库无依赖问题）；用 `python-pptx` 打开给定模板（master/layout），按占位符填标题、正文、图表与备注。
- **确定性助手脚本**：本 Skill 安装在 `/skills/weekly-skill/`，脚本绝对路径 `/skills/weekly-skill/scripts/deck.py`。在 Bash 里用 `python` 或 `python3` 实际执行：

```bash
cd /app/work
python /skills/weekly-skill/scripts/deck.py validate outline.json          # 大纲校验
python /skills/weekly-skill/scripts/deck.py evidence outline.json --paper paper.json   # 证据映射核对
python /skills/weekly-skill/scripts/deck.py check outline.json             # 图表编号一致性
python /skills/weekly-skill/scripts/deck.py build outline.json --template t.pptx --out /app/output   # 生成 PPTX
```

**必须实际执行脚本/代码生成 PPTX**（`/app/output/` 下要有可打开的 .pptx），不能用文字描述替代。
- **渲染检查**：用 `office-renderer` 把成品导出 PDF/PNG 检查版面（字体、溢出、图表位置）。
- 脚本失败就跳过，用推理完成并写证据；但成品与证据映射必须真实生成到 `/app/output/`，且无论成败都写 `/app/output/result.json`。

## 何时使用

- 任务要求论文/研究材料转学术 PPT、演示文稿、页级证据映射或讲稿备注。
- 输入有 `/input/case.json`、`/input/task.md`，材料含论文 PDF/全文、模板 PPTX、可能还有起始 deck。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`（含听众/时长/页数上限）。
- `/input/task.md`：任务说明。
- 材料：论文（PDF 或全文）、模板 PPTX、可选的起始 deck。
- 工作目录 `/app/work`，最终产物 `/app/output/`（可编辑 PPTX + 导出 PDF/PNG 预览 + 证据映射 + `result.json`）。

**先读 `case.json`、`task.md`、论文、模板，再动手。** 论文与模板是唯一事实依据；不依据错误的领域标签补造内容。

## 核心流程（按序执行）

1. **读边界**：读 `case.json`/`task.md`，确定论文路径、模板路径、听众/时长/页数上限、`output_contract`。
2. **读论文**：PDF 用 `pdf-text-tool` 提取文本；定位标题、摘要、引言、方法、结果、图、表、结论、局限的章节/页码。
3. **提取主线**：按「叙事骨架」提炼研究问题→核心做法→关键证据→结论→局限；区分主结论与支撑细节。
4. **设计页结构**：把主线拆成页级主张（一页一个主张），控制信息密度，决定图表引用与讲解顺序。
5. **证据映射**：为每页标注来源（论文的图/表/章节/页码），核对图表编号与正文引用一致。
6. **写讲稿备注**：为每页写过渡、强调点与被问时的补充证据（**不重复页面文字**）。
7. **按模板生成**：用 `python-pptx` 打开模板，按占位符/字号层级/配色/页脚规则填内容；长标题、多图、大表格按模板规则适配。
8. **渲染检查**：`office-renderer` 导出 PDF/PNG，检查字体、溢出、项目符号、图表位置；修到不崩版。
9. **产出**：可编辑 PPTX + 导出件 + 页级证据映射 + `/app/output/result.json`。

## 叙事骨架（主线提取）

- **研究问题**：论文要回答什么（一段话，不是抄摘要）。
- **核心做法**：方法的关键思路与创新点，一句或两句话。
- **关键证据**：支撑结论的主要图/表/实验（编号 + 一句话结论）。
- **结论**：论文自己的结论（不拔高、不改写）。
- **局限**：论文明说的局限与适用边界。

**主线与论文贡献一致**：不按段落顺序搬运；不把示意图当实验数据；不把他人结果当本文结果。

## 页结构与信息分层

- **一页一个主张**：页标题是主张，不是"结果""方法"这种空泛词。
- **信息密度**：单页要点 ≤ 5 条，每条是短语不是长句；长段落改写成可讲述短语。
- **层级**：标题→要点→子要点，最多三层；图表配一句结论。
- **页数**：按听众/时长/页数上限控制，主线必需页齐全（背景/问题/方法/结果×N/结论/局限）。

## 图表引用与证据保留

- **编号一致**：页里引用的"图 3""表 2"必须与论文中实际存在的图表编号一一对应，不得张冠李戴。
- **单位与数值**：搬运时数值、单位、方法名、结论表述逐字核对，不改写。
- **来源定位**：每页写清来源（图/表/章节/页码），证据映射表逐页可回溯。
- **区分证据类型**：示意图/流程图为示意，不当作实验数据展示；他人结果明确标注出处。

## 讲稿备注（不重复页面文字）

- **过渡**：这页与上页怎么衔接。
- **强调点**：这一页听众最该记住的一点。
- **补充证据**：被问到时的备用数据/文献，页面没放下的细节。
- **禁止**：把页面文字原样复制到备注；备注是"怎么讲"，不是"写什么"。

## 模板约束与版面适配

- **占位符**：用模板的标题/正文/图片占位符，不新建文本框破坏母版。
- **字号层级**：按模板标题/正文/注释层级，不擅自改配色与页脚。
- **适配**：长标题换行或精简（保留术语）；多图并列控制尺寸；大表格精简列或拆分。
- **页脚/页码**：保留模板页脚与配色，交付可套用统一版式。

## 导出渲染与可编辑性

- **可编辑**：源 PPTX 每页可逐页编辑（不把整页渲染成图片）。
- **渲染**：`office-renderer` 导出 PDF/PNG 预览，检查字体替换、文字溢出、项目符号错乱、图表错位。
- **字体**：用模板指定字体；缺失时标 `uncertainty`，不擅自换字体导致崩版。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "narrative": {"question": "...", "method": "...", "evidence": ["图3: ..."], "conclusion": "...", "limitations": "..."},
  "outline": [{"page": 1, "title": "主张", "points": ["..."], "figure_refs": ["图1"], "source": {"type": "figure", "ref": "图1", "page": 3}}],
  "deck": {"path": "/app/output/deck.pptx", "slide_count": 10, "editable": true},
  "export": {"path": "/app/output/deck.pdf", "render_ok": true},
  "evidence_map": [{"page": 1, "source": "图1, p.3", "verified": true}],
  "speaker_notes": {"provided": true, "style": "transition+emphasis+backup"},
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **可编辑 PPTX 与导出件真实存在**于 `/app/output/`；证据映射逐页可回溯。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 异常处理

| 情况 | 处置 |
|---|---|
| PDF 加密/无法提取 | `status=unable_to_judge`，说明缺什么，不猜 |
| 公式为图片 | 标 `uncertainty`，引用其图号而非重排公式 |
| 图表无法提取 | 标 `unreported`，写来源页码，不伪造图 |
| 模板占位符不足 | 用最接近的布局，写 `change_log`，不破坏母版 |
| 字体缺失 | 用模板字体或标 `uncertainty`，不擅自换字体 |
| 页数超限 | 合并支撑页、精简要点，写 `change_log` |
| 渲染崩版 | 逐页排查（溢出/字体/图表），修到可读 |
| 脚本/库缺失 | pip 安装 python-pptx；失败则用推理完成，标 `uncertainty` |

## 输出前硬门（缺一即 partial）

1. **主线成立**：研究问题/方法/证据/结论/局限齐全，与论文贡献一致，非段落搬运。
2. **页级主张**：一页一个主张，标题是主张而非空泛词，信息密度合理。
3. **证据映射**：每页可回溯到论文图/表/章节/页码，图表编号与引用一致，无张冠李戴。
4. **讲稿备注**：过渡/强调/补充证据齐全，不重复页面文字。
5. **模板合规**：占位符/字号层级/配色/页脚符合模板，成品可套用统一版式。
6. **可编辑可渲染**：源 PPTX 可逐页编辑，导出 PDF/PNG 不崩版。
7. **诚实**：字段与 `output_contract` 一致，失败/缺失不静默。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、论文、模板，听众/时长/页数上限清楚。
- [ ] 叙事主线与论文贡献一致，区分主结论与支撑细节。
- [ ] 每页一个主张，图表引用与编号一致，无示意图当数据。
- [ ] 数值/单位/方法名/结论与论文逐字一致，未改写。
- [ ] 证据映射逐页可回溯，讲稿备注不重复页面文字。
- [ ] 模板占位符/字号/配色/页脚合规，成品可编辑。
- [ ] 导出渲染不崩版，字体/图表/项目符号正常。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
