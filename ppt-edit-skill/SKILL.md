---
name: academic-ppt-generate-edit
description: >-
  生成并迭代编辑学术 PPT：从论文提取主线并按叙事角色规划页序，支持按指令压缩/扩写/
  换受众（导师/评审/同行）/换语言地改写页面并保持术语符号与论文一致，从论文图表还原
  图件（明确哪些可重绘、哪些只能引用原图，保留编号/单位/图注），在多轮修改中做逐页
  diff、记录改动与回退，在模板占位符/字号/配色/页脚规范下成稿并校验导出渲染。当任务
  需要学术 PPT 生成、页面内容编辑、图表插入、演示稿迭代或模板导出时使用。
---

# 学术 PPT 生成与编辑（academic-ppt-generate-edit）

把论文"翻译"成幻灯片，并能在多轮修改中**改得动、改得对、改得回去**。判断做没做对，看四件事：交付的稿子能打开、页数页序和叙事角色对得上；数字/图表/图注/引用编号与论文一致（不编造、不取整）；每页有证据定位；源文件 + 逐页 diff + 版本记录能支撑复跑与回退。

## 运行时工具（主路径，必读）

运行时提供 `office-renderer`（docx/pptx→PDF/PNG）、`scientific-python`、`pdf-text-tool`、`pdf-render-tool`、`latex-compiler`。

- **生成/编辑 PPTX**：`python-pptx`（`python -m pip install python-pptx`）；打开模板/母版，按槽位填内容、插图、写备注；局部编辑不改坏母版。
- **确定性助手脚本**：本 Skill 安装在 `/skills/weekly-skill/`，脚本绝对路径 `/skills/weekly-skill/scripts/deckedit.py`。在 Bash 里用 `python` 或 `python3` 实际执行：

```bash
cd /app/work
python /skills/weekly-skill/scripts/deckedit.py validate outline.json
python /skills/weekly-skill/scripts/deckedit.py evidence outline.json --paper paper.json
python /skills/weekly-skill/scripts/deckedit.py figure-plan outline.json --figures figs.json
python /skills/weekly-skill/scripts/deckedit.py diff v1.json v2.json
python /skills/weekly-skill/scripts/deckedit.py version-log versions.json --version v2 --changes ch.json --prev v1
```

**必须实际执行脚本/代码生成可编辑 PPTX**（`/app/output/` 下要有可打开的 .pptx + 导出 PDF/PNG），不能用文字描述替代。
- **图表重绘**：可重绘的图用 `scientific-python`（matplotlib）还原；只能引用的原图用 `pdf-render-tool` 截取并注明。
- **渲染检查**：`office-renderer` 导出 PDF/PNG 检查版面。
- 脚本失败就跳过，用推理完成并写证据；成品、证据映射、diff 与版本记录必须真实生成到 `/app/output/`，且无论成败都写 `/app/output/result.json`。

## 何时使用

- 任务要求学术 PPT 生成、页面内容编辑、图表插入、演示稿迭代、模板导出。
- 输入有 `/input/case.json`、`/input/task.md`，材料含论文、模板 PPTX、可能的起始 deck。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`（含听众/时长/页数上限）。
- `/input/task.md`：任务说明。
- 材料：论文（PDF/全文）、模板 PPTX、可选的起始 deck。
- 工作目录 `/app/work`（版本、快照、diff），最终产物 `/app/output/`（可编辑 PPTX + 导出件 + 证据映射 + 版本记录 + `result.json`）。

**先读 `case.json`、`task.md`、论文、模板，再动手。** 论文与模板是唯一事实依据。

## 核心流程（按序执行，多轮可回退）

1. **读边界**：读 `case.json`/`task.md`，确定论文/模板路径、听众/时长/页数上限、`output_contract`。
2. **读论文 + 提取主线**：研究问题→核心做法→关键证据→结论→局限；区分主结论与支撑细节。
3. **页序规划**：给每页定叙事角色（背景/问题/方法/结果×N/结论/局限），一页一个主张，控制信息密度。
4. **图表插入规划**：列出需用的图/表，标注「可重绘 / 只能引用原图」，核对编号、单位、图注与正文引用一致。
5. **按模板生成**：`python-pptx` 打开模板，按槽位填内容、插图、写备注（不重复页面文字）。
6. **编辑与迭代**：按指令压缩/扩写/换受众/换语言，每轮改动做**逐页 diff** 并记录（改了什么、为什么、如何回退）。
7. **渲染检查**：`office-renderer` 导出 PDF/PNG，检查字体/溢出/图表位置/母版未破坏。
8. **产出**：可编辑 PPTX + 导出件 + 页级证据映射 + 版本记录 + `result.json`。

## 页面生成（页序与叙事角色）

- 每页一个叙事角色：背景 / 研究问题 / 方法 / 结果（可多页）/ 结论 / 局限；页序可讲。
- 页标题是主张（不是"结果""方法"这种空泛词）；单页要点 ≤ 5，短语不是长句。
- 内容取舍：只留支撑主线的结果，支撑细节进备注或附录页。

## 内容编辑（压缩/扩写/换受众/换语言）

- **压缩**：删重复、合并同类，保留术语与关键数字，不删科学限定语。
- **扩写**：补充背景或方法细节，不引入论文没有的内容。
- **换受众**：导师（精简、突出结论）、评审（突出创新与证据）、同行（突出方法与可复现）；只调整表述，不改结论。
- **换语言**：术语按论文/对照表逐字翻译，符号（单位、公式、希腊字母）不变。
- **红线**：关键数字、单位、方法名、结论不得改写或按印象取整；术语与符号与论文一致。

## 图表插入（重绘 vs 引用）

- **可重绘**：数据表/可提取数值的图 → 用 matplotlib 按论文数据还原，保留编号、单位、图注。
- **只能引用原图**：示意/显微/不可取数的图 → 引用原图（`pdf-render-tool` 截取），标注"原图，见论文图N"。
- **禁止**：放占位图、凭空生成曲线、把示意图当实验数据。
- **编号一致**：页内"图3""表2"与论文实际图表编号一一对应，图注与图上标注一致。

## 演示稿迭代（diff 与回退）

- 每轮修改前快照当前版，存 `/app/work/versions/`。
- 改动后做**逐页 diff**：记录页号、改了什么、为什么改。
- 版本记录写清「哪一版是交付版」；改坏可从上一版回退（`python-pptx` 重新打开上一版或从快照恢复）。
- 不改坏母版：只在槽位内改，不删除母版布局；改一页不牵连后面所有页。

## 模板约束与导出渲染

- 用模板占位符、字号层级、配色、页脚；长标题换行/精简（保留术语）。
- `office-renderer` 导出 PDF/PNG，检查字体替换、文字溢出、图片裁切、项目符号错乱。
- 源 PPTX 可逐页编辑（不把整页渲染成图片）。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "narrative": {"question": "...", "method": "...", "conclusion": "...", "limitations": "..."},
  "outline": [{"page": 1, "role": "background", "title": "主张", "points": ["..."], "figure_refs": ["图1"], "source": {"type": "figure", "ref": "图1", "page": 3}}],
  "figure_plan": [{"ref": "图1", "disposition": "redraw | cite", "reason": "..."}],
  "deck": {"path": "/app/output/deck.pptx", "slide_count": 10, "editable": true},
  "export": {"path": "/app/output/deck.pdf", "render_ok": true},
  "versions": [{"version": "v2", "changes": [{"page": 3, "what": "压缩要点", "why": "听众为导师"}], "diff": "v1..v2", "rollback_to": "v1"}],
  "evidence_map": [{"page": 1, "source": "图1, p.3", "verified": true}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **可编辑 PPTX、导出件、diff、版本记录真实存在**于 `/app/output/`。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 异常处理

| 情况 | 处置 |
|---|---|
| 论文缺图/图不可取数 | 标"引用原图"或 `unreported`，不生成占位图/凭空曲线 |
| 图片为位图无法取数 | 引用原图，标 `uncertainty`，不重绘猜数 |
| 模板槽位不足 | 用最接近布局，写 `change_log`，不破坏母版 |
| 字体缺失 | 用模板字体或标 `uncertainty` |
| 页数超限 | 合并支撑页、精简要点，写 `change_log` |
| 改坏母版/牵连后页 | 从上一版回退，写 `conflicts` |
| 导出崩版 | 逐页排查，修到可读 |
| PDF 加密/公式为图片 | `unable_to_judge` 或标 `uncertainty`，不猜 |

## 输出前硬门（缺一即 partial）

1. **可打开成稿**：页数/页序/叙事角色/备注/导出件齐备。
2. **数字一致**：关键数字、图表、图注、引用编号与论文一致，无编造、无取整。
3. **图表正确**：可重绘的按数据还原，只能引用的标原图，无占位图/凭空曲线。
4. **编辑合规**：压缩/扩写/换受众/换语言不改结论、不删限定语、术语符号一致。
5. **迭代可回退**：逐页 diff + 版本记录齐全，交付版明确，可回退。
6. **模板合规可渲染**：占位符/字号/配色/页脚符合模板，导出不崩版、母版未破坏。
7. **诚实**：字段与 `output_contract` 一致，失败/缺失不静默。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、论文、模板，听众/时长/页数上限清楚。
- [ ] 每页有叙事角色，页序可讲，标题是主张。
- [ ] 图表重绘/引用判定正确，编号/单位/图注一致，无占位图/凭空曲线。
- [ ] 数字/单位/方法名/结论与论文一致，编辑未改写事实。
- [ ] 逐页 diff 与版本记录齐全，可回退，交付版明确。
- [ ] 模板占位符/字号/配色/页脚合规，母版未破坏，导出不崩版。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
