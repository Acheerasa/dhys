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

## 运行时工具与确定性闭环（主路径，必读）

### 最短主路径（不得停在 build/apply）

先读输入并准备 `outline.json`（**每页非空 notes**）与 `result_draft.json`（**evidence_map 覆盖每个 1 基页码且每页有非空 source**）。然后只做一次 build 或 apply，再完成快照/diff、实际渲染、核验，**最后无论成功或 partial 都执行 finalize**；不要用计划、诊断报告或 stdout 代替最终 `result.json`。

```bash
# 二选一：无起始 deck 用 build；有起始 deck 先 inspect-pptx 再用 apply。
python /skills/weekly-skill/scripts/deckedit.py build --outline /app/work/outline.json --out /app/output/deck.pptx --template /input/template.pptx --report /app/work/build.json
# python /skills/weekly-skill/scripts/deckedit.py apply --deck /input/start.pptx --operations /app/work/operations.json --out /app/output/deck.pptx --report /app/work/apply.json
python /skills/weekly-skill/scripts/deckedit.py snapshot --deck /app/output/deck.pptx --to /app/work/versions/v1 --delivery
python /skills/weekly-skill/scripts/deckedit.py diff-pptx /app/work/versions/v1/deck.pptx /app/output/deck.pptx --json-out /app/output/diff.json --md-out /app/output/diff.md
# 此处必须用 office-renderer 实际生成 deck.pdf 和独立 png/ 目录，并逐页目检。
python /skills/weekly-skill/scripts/deckedit.py verify-artifacts --deck /app/output/deck.pptx --pdf /app/output/deck.pdf --png-dir /app/output/png --expected-slides 10 --require-pdf --require-png --require-notes --out /app/output/verification.json
python /skills/weekly-skill/scripts/deckedit.py finalize --case /input/case.json --draft /app/work/result_draft.json --output /app/output/result.json
```

`--expected-slides 10` 必须替换成当前案例真实页数。快照应在修改前保留基线；上块仅展示最短命令顺序，具体迭代顺序见下文。build/apply/verify 返回 1 或 2 时先保留错误报告，再以诚实 draft 收束 partial；只有 finalize 写最终结果。

运行时可使用 `office-renderer`（PPTX→PDF/PNG）、`scientific-python`、`pdf-text-tool`、`pdf-render-tool`、`latex-compiler`。工具是否存在以本次环境实测为准；**不得用推理或计划替代二进制产物**。如果运行时缺少 `python-pptx`，Agent 可按题面环境权限执行 `python -m pip install python-pptx` 后重试；脚本自身绝不自动安装。安装或网络失败才将相应 PPTX 集成标为 `partial`。本仓库本地测试环境实测未安装 `python-pptx`，因此本地集成测试按条件 skip，这不是运行时的绝对安装禁令。

- **生成/编辑 PPTX**：优先使用起始 deck + 本助手的 `apply`；没有起始 deck 时，用下述 `build` 从 `pages` 大纲生成真实可编辑稿。`python-pptx` 不可用时，`inspect-pptx`/`build`/`apply`/`diff-pptx` 会明确失败，不能声称已生成或修改 PPTX。
- **能力边界**：`apply` 只允许 `set_text`、`set_notes` 和 guarded `replace_image`。文本/备注按 `slide_id`、必要的 `shape_id` 及 `expected_old_text`/`expected_old_notes` 精确前置校验；图片按 `slide_id + shape_id + expected_old_sha256` 定位现有顶层图片，`new_image` 必须真实存在且能被 python-pptx 解析。全部操作（含新图读取）通过后才修改，保存后重开核对目标内容/图片 hash/几何并检查非目标页。任一操作失败都不替换 `--out`。它不是任意 PPT 自动化接口；`replace_image` 不支持 group 内或不可读链接图片，也不承诺保留裁剪、特效、动画等复杂属性。slide-level shape/placeholder 补槽位只是修改该页实例，**不等于也不允许借此改 layout/master**。
- **诊断不碰最终结果**：`validate`、`evidence`、`figure-plan`、`diff`、`inspect-pptx`、`build`、`apply`、`snapshot`、`diff-pptx`、`rollback`、`verify-artifacts` 只输出自己的报告，均不会隐式覆盖 `/app/output/result.json`，也绝不默认 `success`；`build` 只写指定 deck 和可选 build report。`build`/`apply`/`verify-artifacts` 已生成明确 `ok=false` 的报告时仍正常输出/落盘该报告，但 CLI 返回 1；参数、依赖或操作异常返回 2。`finalize` 语义不变，交付草稿为 `partial` 本身不触发上述诊断命令退出码规则。
- 本 Skill 安装在 `/skills/weekly-skill/`，脚本为 `/skills/weekly-skill/scripts/deckedit.py`。在 Bash 中实际执行：

```bash
cd /app/work
python /skills/weekly-skill/scripts/deckedit.py validate outline.json
python /skills/weekly-skill/scripts/deckedit.py evidence outline.json --paper paper.json
python /skills/weekly-skill/scripts/deckedit.py figure-plan outline.json --figures figs.json
python /skills/weekly-skill/scripts/deckedit.py diff v1.json v2.json
python /skills/weekly-skill/scripts/deckedit.py version-log versions.json --version v2 --changes ch.json --prev v1 --delivery
```

### 无起始 deck：build → 快照/diff → 渲染核验 → finalize

精确命令（`--template` 与 `--report` 均可省略）：

```bash
python /skills/weekly-skill/scripts/deckedit.py build \
  --outline /app/work/outline.json \
  --out /app/output/deck.pptx \
  --template /input/template.pptx \
  --report /app/work/build.json
```

`/app/work/outline.json` 最小示例（图片路径相对此 outline 文件）：

```json
{
  "pages": [
    {
      "page": 1,
      "title": "方法降低误差",
      "points": ["误差下降 12%", "保留全部对照组"],
      "notes": "结果见论文图3。",
      "images": ["assets/figure3.png"],
      "layout": "Title and Content"
    }
  ]
}
```

正文用 `points` 字符串数组或 `body` 字符串/字符串数组，二选一；build 语法允许省略 `notes`、`images`，但最终 success 每页必须有非空 notes。布局可用真实 `layout` 名称，或明确的零基整数 `layout_index`，二选一。未指定时扫描真实布局的标题/正文占位符择优，选择依据写入 report，**不假定 `layout[1]`**。有模板时删除模板示例页但保留 layouts/masters；缺标题/正文槽位时在该页补文本框。只有真实存在的图片才插入并 contain 等比缩放；缺图记入 `deviations` 且 `ok=false`。只要本页请求图片，无论正文是 placeholder 还是 fallback，都会把其实际 `left/top/width/height` 调整到左侧内容区并将旋转置 0，图片放入右侧网格；调整记录于 `geometry_fixes` 和正文 `geometry_fix`。保存后重开逐页核对页数、标题、正文、图片数、notes 及正文—图片轴对齐包围盒；重叠、旋转或几何缺失记入 `deviations`（如 `body_image_overlap`），成功的预防性 fix 本身不令 `ok=false`，任何未修复遗漏都不得报 `ok`。

```bash
# 生成后立刻保留真实基线；后续 apply 等修改均与它做语义 diff。
python /skills/weekly-skill/scripts/deckedit.py snapshot \
  --deck /app/output/deck.pptx --to /app/work/versions/v1
python /skills/weekly-skill/scripts/deckedit.py diff-pptx \
  /app/work/versions/v1/deck.pptx /app/output/deck.pptx \
  --json-out /app/output/diff.json --md-out /app/output/diff.md
# 再执行下方 verify-artifacts 并逐页视觉检查，最后只用 finalize 写 result.json。
```

### 有起始 deck：检查 → 应用 → 快照 → 语义 diff → 核验

先提取稳定身份和真实内容，再写 operations。`inspect-pptx` 包括 `slide_id`/`partname`/`shape_id`、文本、EMU 几何、layout/master、notes 和图片 SHA256。

```bash
python /skills/weekly-skill/scripts/deckedit.py inspect-pptx /input/start.pptx --out /app/work/inspect.before.json
python /skills/weekly-skill/scripts/deckedit.py apply \
  --deck /input/start.pptx \
  --operations /app/work/operations.json \
  --out /app/output/deck.pptx \
  --report /app/work/apply.json
```

`/app/work/operations.json` 示例（旧文本必须完全相等；目标类型不对、hash 不符、新图不可读或 ID 不存在则整批拒绝）：

```json
{"operations": [
  {"op": "set_text", "slide_id": 256, "shape_id": 2,
   "expected_old_text": "旧标题", "new_text": "新标题"},
  {"op": "set_notes", "slide_id": 257,
   "expected_old_notes": "旧备注", "new_notes": "新备注"},
  {"op": "replace_image", "slide_id": 258, "shape_id": 5,
   "expected_old_sha256": "<现有图片的64位SHA256>", "new_image": "assets/replacement.png"}
]}
```

`new_image` 相对 operations 文件所在目录解析。替换采用 `add_picture` 新增、等比 contain 到旧图原始包围盒并居中、移动新 XML 到旧图 z-order、再删除旧 shape 的顺序；旧 `left/top/width/height` 是保留的 containment box，新图宽高比不同则实际 shape 会在框内缩小，而不是拉伸。原 shape_id 会变化，report 的 `image_replacements` 明确记录 old/new shape_id、hash、原始框和重开后的实际几何；rotation 保留，目标页其他 shape 和非目标页不得变化。它只处理页面顶层普通图片，不改 layout/master，也不是任意关系/媒体部件编辑器。

每轮修改前做真实快照。版本目录中含 `deck.pptx` 和 `manifest.json`，manifest 记录 SHA256、大小和 `delivery`/`delivery_version`；只有最终交付快照使用 `--delivery`。

```bash
python /skills/weekly-skill/scripts/deckedit.py snapshot \
  --deck /input/start.pptx --to /app/work/versions/v1
python /skills/weekly-skill/scripts/deckedit.py snapshot \
  --deck /app/output/deck.pptx --to /app/work/versions/v2 --delivery
python /skills/weekly-skill/scripts/deckedit.py diff-pptx \
  /app/work/versions/v1/deck.pptx /app/output/deck.pptx \
  --json-out /app/output/diff.json --md-out /app/output/diff.md
# 需要回退时，真实复制并做源/目标 SHA256 校验：
python /skills/weekly-skill/scripts/deckedit.py rollback \
  --to /app/work/versions/v1 --out /app/output/restored.pptx
```

`diff-pptx` 比较真实 PPTX 的页面身份与顺序、shape 文本/几何、notes、layout/master、图片 hash，不是页号大纲 diff。PPTX 序列化字节变化不等于语义变化，以语义 diff 和重开校验共同判断。

### 渲染与产物核验

用 `office-renderer` 实际导出 PDF 和逐页 PNG，将 PNG 放在只含本 deck 页面图的独立目录，再运行：

```bash
python /skills/weekly-skill/scripts/deckedit.py verify-artifacts \
  --deck /app/output/deck.pptx --pdf /app/output/deck.pdf \
  --png-dir /app/output/png --expected-slides 10 \
  --require-pdf --require-png --out /app/output/verification.json
```

该命令重开 PPTX、执行 ZIP CRC、解析页数/文本/notes，拒绝零页 deck 和悬空的 notesSlide relationship；标准库 notes 提取会排除 sldNum/sldImg/页眉页脚占位符，页码不能冒充讲稿。随后核对 PDF 页数及逐页 PNG。PNG 不只读 24 字节头：标准库会完整遍历 chunk 边界、核对 CRC，要求有效 IHDR、IDAT 和末尾 IEND，截断/坏 CRC/IEND 后多余数据均失败。无 `python-pptx` 时使用标准库 ZIP/XML 后端。PDF 页数按 `pypdf → PyMuPDF(fitz) → pdfinfo` 顺序使用当前已有后端，并记录每次尝试；全部不可用时才回退到未压缩 `/Type /Page` 正则扫描，报告 `page_count_method/page_count_limitation`。该回退不能解析压缩对象流，找不到页对象会 `ok=false`，不得把 0 当作真实页数；脚本不跨 Skill 调用实现，也不自动安装 PDF 依赖。`render_ok`/`matches_pptx` 只由上述实测得出；`visual_qc` 不会被结构检查或计划自报置真，仍须逐页视觉检查。依赖、导出、渲染或视觉检查失败/未做时，最终状态必须 `partial`，写明原因。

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
4. **图表插入规划**：列出需用的图/表，分别标注 `redraw_ready / cite_original / missing_source / uncertain`；原图资产缺失不得默认 `cite_original`，字符串 `"false"` 不得当作 true。
5. **按模板生成/应用**：有起始 deck 时先 `inspect-pptx` 再 `apply`；无起始 deck 时用 `build` 从 `pages` 生成简单可编辑稿，并检查 build report 的 `ok/deviations`。只改页面实例的槽位/允许文本，不改母版；备注不重复页面文字。
6. **编辑与迭代**：每轮前 `snapshot`，每轮后 `diff-pptx` 输出 JSON + MD 并记录改动原因；最终快照 manifest 标 `delivery: true`，需要时用 `rollback` 恢复并验 hash。
7. **渲染检查**：实际导出 PDF/PNG 后运行 `verify-artifacts`，再逐页检查字体/溢出/图表位置/母版未破坏；结构核验不替代视觉 QC。
8. **产出与收束**：准备可编辑 PPTX + 导出件 + 页级证据映射 + diff + 版本记录，先写 `/app/work/result_draft.json`，再仅用下述 `finalize` 写最终结果。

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

- **可重绘 `redraw_ready`**：`has_data` 明确为 JSON `true`，数据表/可提取数值的图 → 用 matplotlib 按论文数据还原，保留编号、单位、图注。
- **引用原图 `cite_original`**：明确无可提取数值，且原图资产路径真实存在或可用性明确为 true → 用 `pdf-render-tool` 截取并标注"原图，见论文图N"。
- **缺源 `missing_source`**：图件记录或原图资产缺失；**不得默认引用原图**。
- **不确定 `uncertain`**：`has_data`/资产状态不可识别；先查源，不猜测。字符串 `"false"` 按 false 处理，其他非布尔字符串不得 truthy。
- **禁止**：放占位图、凭空生成曲线、把示意图当实验数据。
- **编号一致**：页内"图3""表2"与论文实际图表编号一一对应，图注与图上标注一致。

## 演示稿迭代（diff 与回退）

- 每轮修改前用 `snapshot --deck ... --to /app/work/versions/vN` 复制真实 PPTX 并写 manifest/SHA256。
- 改动后用 `diff-pptx` 做真实语义 diff，记录页身份、shape/notes/layout/master/图片变化及修改原因。
- 版本记录和最终版本 manifest 写清「哪一版是交付版」；交付快照必须 `--delivery`。
- 改坏时用 `rollback --to <版本目录> --out <恢复.pptx>` 真实恢复并验 SHA256，不是重新打开文件后口头声称回退。
- 不改坏母版：只在页面实例槽位内改，不删除或改写母版布局；改一页不牵连后面所有页。

## 模板约束与导出渲染

- 用模板占位符、字号层级、配色、页脚；长标题换行/精简（保留术语）。
- `office-renderer` 导出 PDF/PNG，检查字体替换、文字溢出、图片裁切、项目符号错乱。
- 源 PPTX 可逐页编辑（不把整页渲染成图片）。

## 输出契约与 finalize（唯一写 result.json 的入口）

先根据 `case.json` 的 `output_contract` 写 `/app/work/result_draft.json`。草稿可包含：

```json
{
  "case_id": "<与 case.json 完全相等>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "narrative": {"question": "...", "method": "...", "conclusion": "...", "limitations": "..."},
  "outline": [{"page": 1, "role": "background", "title": "主张", "points": ["..."], "figure_refs": ["图1"], "source": {"type": "figure", "ref": "图1", "page": 3}}],
  "figure_plan": [{"ref": "图1", "disposition": "redraw_ready | cite_original | missing_source | uncertain", "reason": "..."}],
  "deck": {"path": "/app/output/deck.pptx", "slide_count": 10, "editable": true},
  "export": {"path": "/app/output/deck.pdf", "png_dir": "/app/output/png"},
  "diff": {"path": "/app/output/diff.json"},
  "versions": [{"version": "v2", "delivery": true, "changes": [{"page": 3, "what": "压缩要点", "why": "听众为导师"}], "diff": "v1..v2", "rollback_to": "v1"}],
  "evidence_map": [{"page": 1, "source": "图1, p.3", "verified": true}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

**最后精确执行：**

```bash
python /skills/weekly-skill/scripts/deckedit.py finalize \
  --case /input/case.json \
  --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

`finalize` 严格要求 `case_id` 相等，并识别 `required_fields`/`fields`/`required`、`artifacts`/`required_artifacts`/`required_files`/`required_outputs`/`deliverables`/`outputs`/`files`、`require_pdf`/`require_png`/`require_notes`、`slide_count`/`max_pages` 等契约字段。真实 PPTX、每页非空 notes、逐页 evidence_map 始终是核心要求，不能靠契约漏写来绕过；evidence_map 可为对象数组、页码到来源的对象或对应 JSON 文件，finalize 会检查真实 PPTX 的每个 1 基页码都有一条非空 `source`/`sources`，并拒绝越界页码。契约声明的其他字段和产物也逐项检查。它独立运行产物核验、覆盖草稿中的 `verification`，缺产物/字段、契约不可识别、核验失败或草稿用 `render_ok`/`visual_qc`/`matches_pptx` 自报成功但无实测时均为 `partial + status_reason`。只有草稿显式声明 `success` 且全部检查通过才可成功；写后重读并比较完整 JSON。输入 JSON 解析等异常发生在原子写入前，不会用失败诊断覆盖已有成功结果；一次正常完成但核验失败的 finalize 则会如实写入 partial，不能保留虚假 success。

- **可编辑 PPTX、契约要求的导出件、diff、版本记录真实存在**，不是计划中的路径。
- **部分完成也用上述命令落盘**，诚实标注，再增量改进；普通诊断命令不能代替 finalize。

## 异常处理

| 情况 | 处置 |
|---|---|
| 论文缺图/原图资产缺失 | `missing_source` 或 `unreported`，不生成占位图/凭空曲线，不默认引用 |
| 图片为位图无法取数但原图存在 | `cite_original`，标 `uncertainty`，不重绘猜数 |
| `python-pptx` 不可用 | Agent 可按环境权限 `python -m pip install python-pptx` 后重试（脚本不自动安装）；安装/网络失败才 `partial` 并写明原因，不伪造产物 |
| PDF/PNG 导出或渲染失败 | 保留可核验的部分产物，最终 `partial`；推理不能替代导出件 |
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
6. **模板合规可渲染**：占位符/字号/配色/页脚符合模板，`verify-artifacts` 通过，逐页视觉 QC 已实际完成，母版未破坏。
7. **诚实**：字段与 `output_contract` 一致，`case_id` 严格相等，依赖/渲染失败或缺失不静默，最终由 `finalize` 收束。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、论文、模板，听众/时长/页数上限清楚。
- [ ] 每页有叙事角色，页序可讲，标题是主张；每页 notes 非空。
- [ ] evidence_map 覆盖真实 PPTX 每一页，页码无越界且 source/sources 非空。
- [ ] 图表重绘/引用判定正确，编号/单位/图注一致，无占位图/凭空曲线。
- [ ] 数字/单位/方法名/结论与论文一致，编辑未改写事实。
- [ ] 逐页 diff 与版本记录齐全，可回退，交付版明确。
- [ ] 模板占位符/字号/配色/页脚合规，母版未破坏，导出不崩版。
- [ ] `result.json` 由上述精确 `finalize` 命令生成并写后重读，`case_id`、契约字段和独立 `verification` 均通过；任何失败均为非 success。
