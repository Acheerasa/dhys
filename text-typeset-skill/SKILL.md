---
name: figure-text-correction-typeset
description: >-
  修正科研图中的文字标签并完成中英双语排版：按给定的准确文字或中英对照表核对并替换
  错字、科学符号与单位写法，严格遵循案例要求的语言版本（中文/英文/双语，不擅自翻译、
  不删限定语、不因提问语言切换语种），合理安排换行/字号/位置/间距避免重叠遮挡，
  并保持非目标图形、颜色与指示关系不变。当任务需要图内文字修正、科学符号与单位规范、
  中英双语标签排版或标签核对时使用。
---

# 科研绘图·文字修正与中英双语排版（figure-text-correction-typeset）

把科研图中的文字标签改到**准确、完整、易读**，同时**只改目标文字，不动其他图形**。判断做没做对，看四点：文字/数字/单位/符号是否准确；语言版本是否严格符合要求；排版是否清楚易读；不该改的图形与关系是否保持原样。

## 三条红线（违反即失分，务必牢记）

1. **不擅自翻译**：科学术语只用题目给定的准确文本或中英对照表，不自行决定翻译。
2. **不删限定语**：不得为缩短文字长度删掉科学限定语（如"在 25°C 下""经校正后"）。
3. **不擅自换语种**：不能仅因任务提示词是中文，就把要求保持英文的图稿改成中文；语言版本以**案例要求**为准，不以提问语言为准。

## 运行时工具（主路径，必读）

运行时提供生图模型、`scientific-python`（matplotlib，可精确排版文字并导出 SVG+PNG）、`font-discovery`（定位中英文字体）、`browser-automation`（渲染 SVG→PNG）。

- **文字修正与排版首选确定性方式**（matplotlib/手写 SVG）：可精确控制每个字符、单位符号、字号、位置与换行，保证准确与可复核；生图模型用于复杂背景，但文字务必按给定文本逐字核对。
- 脚本失败就跳过，用推理完成并写证据；更新后的图与核对结果必须真实生成到 `/app/output/`。

## 何时使用

- 任务要求图内文字修正、科学符号/单位规范、中英双语标签排版、标签核对。
- 输入有 `/input/case.json`、`/input/task.md`，材料含原图、目标标签及位置/对象、准确替换文字或中英对照表、字体要求。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`。
- `/input/task.md`：任务说明（目标标签、准确文字/对照表、语言版本、字体要求）。
- 材料：原图、目标标签及其所在位置或对应对象、准确替换文字或已确认中英对照表、字体要求。
- 工作目录 `/app/work`，最终产物 `/app/output/`。

**先读 `case.json`、`task.md`、对照表与字体要求，再动手。** 需替换的准确文本、中英对照写法、目标语言版本均由输入给定，是唯一事实依据。

## 核心流程（按序执行）

1. **读边界**：读 `case.json`/`task.md`，列出目标标签、位置/对象、准确替换文字或对照表、语言版本、字体要求、`output_contract`。
2. **建标签修正表**：`label_map`（原标签 → 正确文字，含语言版本、字体、位置），从给定文本逐条录入，不自行翻译。
3. **核对文字与符号**：逐标签检查拼写、数字、单位写法、科学符号（下标/上标、希腊字母、°C、×10⁻⁶ 等），按「文字与符号规范」修正。
4. **语言版本校验**：逐标签确认语言版本符合案例要求（中/英/双语）；不做要求外的语言版本；不因提问语言切换语种。
5. **排版**：对长标签换行、调整字号与位置；保证不重叠、不拥挤、不遮挡关键图形（按「排版规则」）。
6. **只改目标文字**：非目标图形结构、颜色、指示关系保持不变；任何改动写 `change_log`。
7. **导出 + 核对 + 最终审计**：更新后的图（对应语言版本）+ 标签核对结果 + `result.json`；按「最终交付审计」检查文件与字段，再由 Agent 检查实际图面。

## 文字与符号规范

- **拼写**：逐字符对照给定正确文字，不近似、不缩写（除非给定文本本身是缩写）。
- **科学符号**：下标/上标正确（如 H₂O、CO₂、m²、10⁻⁶）；希腊字母用正体（μ、α、β）；度号 °C 不写成"度 C"。
- **单位写法**：SI 规范（μg 不写 ug，µm 不写 um，m/s² 不写 m/s2，mol·L⁻¹ 不写 mol/L 混用）；数字与单位间留空格（"25 °C"）。
- **限定语保留**：原标签里的科学限定语（条件、方法、校正说明）一律保留，不因过长而删。

## 语言版本规则

- 以 `case.json`/`task.md` 指定的语言版本为准（中文 / 英文 / 中英双语）。
- 准确文本已给定：**逐字使用给定文本**，不自行翻译、不改写。
- 中英对照：按对照表逐条对应，不张冠李戴。
- 只生成要求的语言版本，不额外生成未要求的版本。

## 排版规则（清楚易读）

- **字号**：标签可读最小字号，主标签与图注区分；缩放后仍可读（正文 8–10pt 基准）。
- **换行**：长标签按语义在合适处换行，不截断单词/词组；中英双语用两行或上下并列，不混排挤一行。
- **位置与间距**：标签靠近对应对象但不遮挡；标签间留间距；不压数据点、不遮图例、不遮关键图形。
- **字体**：中文用可用中文字体、西文用给定/匹配字体；`font-discovery` 定位；双语混排统一字号与基线。

## 标签核对清单（出图前逐标签核对）

- [ ] 拼写/数字/单位/符号与给定正确文字逐字一致。
- [ ] 下标/上标/希腊字母/度号正确。
- [ ] 科学限定语完整保留，未删减。
- [ ] 语言版本符合案例要求（中/英/双语），未擅自切换。
- [ ] 长标签换行合理，无截断、无重叠、无遮挡。
- [ ] 非目标图形/颜色/指示关系未变。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "language_version": "zh | en | bilingual",
  "label_map": [{"id": "label1", "original": "ug/ml", "corrected": "μg/mL", "lang": "en", "changed": "unit_notation"}],
  "figures": [{"path": "/app/output/fig1.svg", "format": "SVG"}, {"path": "/app/output/fig1.png", "format": "PNG"}],
  "verification": {"accuracy": true, "language_match": true, "typeset_ok": true, "non_target_unchanged": true},
  "evidence": [
    {"type": "label", "claim": "label1 单位改为 μg/mL", "source": "给定对照表"},
    {"type": "language", "claim": "只交付案例要求的英文版", "source": "case.json/task.md 的语言要求"},
    {"type": "non_target", "claim": "仅目标文字变化，非目标结构、颜色、指示关系未变", "source": "Agent 对照原图与实际输出图检查"}
  ],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **更新后的图真实存在**于 `/app/output/`；`label_map` 写清每条标签的修正内容与依据。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 最终交付审计（轻量，不替代视觉检查）

先从给定文本逐字建立 `/app/work/expected_labels.json`，不要从待审的 `result.json` 反向复制：

```json
{"labels": [{"id": "label1", "corrected": "μg/mL", "lang": "en"}]}
```

写图和 `result.json` 后运行（`--target` 原样取案例要求）：

```bash
python /skills/weekly-skill/scripts/finalize_audit.py \
  --case /input/case.json --expected /app/work/expected_labels.json \
  --result /app/output/result.json --output-dir /app/output \
  --target en --report /app/output/finalize_audit.json
```

脚本仅用标准库检查：`case_id` 与常见 `output_contract` 必填字段；标签 id 无缺失/多余/重复，`corrected` 与给定文本逐字一致；目标语言及逐标签 `lang`；有来源的语言/非目标证据；`figures` 指向输出目录内实际存在、非空且格式与扩展名一致的图文件。失败时按报告修正；契约表示不被脚本识别时，仍须按原 `output_contract` 人工逐项核对并记录审计限制，不得删改契约字段迎合脚本。

**可选但实际的 SVG 源码文字核验**：交付 SVG 时，优先在目标 `<text>`/`<tspan>` 上写与 `label_map` 一致的 `data-label-id`。最小示例：

```xml
<svg xmlns="http://www.w3.org/2000/svg" width="120" height="40">
  <text data-label-id="label1" x="4" y="24">μg/mL</text>
</svg>
```

脚本优先关联 `data-label-id`，其次关联 `text`/`tspan` 的 `id`。没有这些 id 时不要猜顺序；只有映射确实已知时，才在对应 `figures` 项显式添加 `"svg_text_order": ["label1"]`（按 SVG 中 `<text>` 文档顺序一一对应），或 `"svg_text_map": {"label1": "text-node-id"}`（label id → 唯一 SVG 元素 id），二者不可同用。脚本串联映射节点的 `text`/`tspan` 内容并仅去首尾空白，要求 `corrected` 逐字连续存在，且 `label_map.original` 不在该 SVG 的任何可提取文字中残留；`original` 为空、与 `corrected` 相同或为其子串时不误判，`original_absent` 记 `null`。

审计报告的 `svg_text_checked_labels` 是实际核验标签数，`svg_text_checks[]` 按图记录 `status`（`pass`/`fail`/`not_applicable`）、`labels[].matched_by`、`corrected_exact` 和 `original_absent`。通过后在 `result.json.evidence` 增加：

```json
{"type": "svg_text", "claim": "fig1.svg 的 label1 corrected 逐字存在，原错词未残留", "source": "finalize_audit.json#svg_text_checks"}
```

无明确映射或有歧义、没有可提取 `text`/`tspan`（包括合法的文字转曲 outline）时标 `not_applicable` 和具体 `reason`，不假报文字通过，也不要求把 outline 强制改回文字。PNG/JPEG/WebP 同样标 `not_applicable`，仍由 Agent 视觉/OCR 核对。`not_applicable` 本身不判图文件失败，但绝不代表文字准确通过；完成实际视觉复核后，可如实添加 `{"type":"visual_review","claim":"<实际复核结论>","source":"Agent 对照原图与实际输出图检查"}`。

**脚本只核验上述 SVG 源码文字，不读取像素，不能证明实际渲染文字正确，也不能证明视觉无重叠、拥挤或遮挡。** Agent 仍须打开实际图，对照原图与给定文本逐标签检查，并检查语言版本、排版和非目标结构/颜色/指示关系；通过后才可将相应 `verification` 字段设为 `true`。`expected_labels.json` 与 SVG 源码核验均不代替实际图面检查，`visual_check_required` 始终为 `true`。

## 异常处理

| 情况 | 处置 |
|---|---|
| 对照表缺失某标签 | 标 `uncertainty`，不自行翻译/猜测 |
| 单位/符号无法确定 | 标 `uncertainty`，保留原样并注明，不猜 |
| 长标签放不下 | 按语义换行/缩小字号到可读下限，不删限定语 |
| 中文字体缺失 | `font-discovery` 定位，找不到标 `uncertainty` |
| 语言版本与提问语言冲突 | 以案例要求为准，写 `change_log` 说明 |
| 非目标内容被误改 | 回退，写 `conflicts`，重做 |
| 导出/渲染失败 | 换路渲染（matplotlib/browser-automation），标 `partial` |
| 脚本失败 | 跳过脚本，用推理完成，标 `uncertainty`，不空输出 |

## 输出前硬门（缺一即 partial）

1. **文字准确**：每条目标标签与给定正确文字逐字一致（拼写/数字/单位/符号）。
2. **语言版本符合**：中/英/双语严格按案例要求，未擅自翻译/切换/删限定语。
3. **排版清楚**：换行/字号/位置/间距合理，无重叠、拥挤、遮挡。
4. **非目标未变**：图形结构、颜色、指示关系保持原样。
5. **图件交付**：更新后的图（对应语言版本）已生成，标签核对结果齐全。
6. **诚实**：字段与 `output_contract` 一致，不确定处标注不猜。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、对照表、字体要求，目标标签清单清楚。
- [ ] 每条标签按给定文本逐字修正，单位/符号/下标上标规范。
- [ ] 科学限定语完整保留，未删减。
- [ ] 语言版本符合案例要求，未擅自翻译或切换语种。
- [ ] 长标签排版合理，无重叠遮挡。
- [ ] 非目标图形/颜色/关系未变，改动记入 change_log。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
- [ ] 最终审计通过或已诚实记录限制；Agent 已另做实际图面检查，未把脚本通过当作视觉通过。
