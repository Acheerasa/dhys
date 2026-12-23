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

把源论文、起始 deck 或输入大纲**真正套进指定模板**，而不是把段落粘进默认模板。判断是否做对，看三件事：指定模板是否真实保留（master、layout、theme 与每页继承关系可重开检查）；标题、正文、真实表格、图片、备注是否与源内容一致；PDF/PNG 是否由真实渲染产生并完成数量核对。推理、计划或自报字段不能替代二进制产物。

## 运行时工具与依赖边界

运行时可能提供 `office-renderer`（PPTX→PDF/PNG）、`scientific-python`、`pdf-text-tool`、`pdf-render-tool`、`font-discovery`。

- **PPTX 读写**：使用 `python-pptx`。脚本自身不自动安装依赖；缺少依赖时，Agent 可按题面环境执行 `python -m pip install python-pptx` 后重试。安装/网络失败或重试后依赖仍不可用，才以依赖原因记 `partial + status_reason`。源文件不可读或渲染失败同样必须 partial，不能声称已生成/验证 PPTX。
- **确定性助手**：本 Skill 安装在 `/skills/weekly-skill/`，脚本为 `/skills/weekly-skill/scripts/template.py`。
- **只有 `finalize` 写最终 `result.json`**（`execute` 内部也是调用它）。`font-scale`、`fit-figure`、`consistency`、`inspect`、`adapt`、`verify-artifacts` 不隐式创建或覆盖 `/app/output/result.json`；中间报告写 `/app/work/` 或显式报告路径。

## 最短可执行主路径（优先照做）

先用 `inspect` 看真实 layout 名称，写一个最小 mapping；不需要复杂 pages 配置：

```json
{"layouts":{"default":"Title and Content"}}
```

把上面 `Title and Content` 换成目标模板实际存在的名称，保存为 `/app/work/layout_mapping.json`。随后只需同一条 `execute` 命令包接渲染前后；它会自动完成 `adapt → verify-artifacts → 写 result_draft → finalize`，并显式提供 mapping/source/template/adaptation_report：

```bash
python /skills/weekly-skill/scripts/template.py inspect /input/template.pptx

python /skills/weekly-skill/scripts/template.py execute \
  --source /input/source.pptx --template /input/template.pptx \
  --mapping /app/work/layout_mapping.json \
  --pdf /app/output/deck.pdf --png-dir /app/output/png
# 首次运行已生成 deck.pptx、adaptation report、draft；导出件尚未存在时 result 为预期 partial。
# 用环境提供的 office-renderer 将 /app/output/deck.pptx 真实导出为上述 PDF 和逐页 PNG。

# 渲染后原样重跑同一条 execute；它会重新适配并独立复验，最后写 /app/output/result.json。
```

有整理好的大纲时在两次命令中都加 `--outline /app/work/outline.json`；任务固定页数与源页数不同时，在两次命令中都加 `--expected-slides N`，不能用 source 页数覆盖任务约束。若 finalize 只因 `output_contract` 的额外 required_fields 而 partial，应编辑 `/app/work/result_draft.json` 补真实字段后单独运行下方 `finalize`，不要重跑 execute 覆盖草稿，更不要编造字段。

`execute` 不调用或猜测渲染器命令，不伪造 PDF/PNG；其默认路径为 deck=`/app/output/deck.pptx`、report=`/app/work/deck.adaptation.json`、verification=`/app/work/verification.json`、draft=`/app/work/result_draft.json`、result=`/app/output/result.json`。原有 `adapt`/`finalize` 命令保持兼容。

### 分离命令（需要逐步干预时使用）

```bash
cd /app/work

# 纯计算/诊断：只写 stdout；consistency 失败返回非零。
python /skills/weekly-skill/scripts/template.py font-scale \
  --text "长标题" --width-cm 12 --base-pt 20 --min-pt 12
python /skills/weekly-skill/scripts/template.py fit-figure \
  --img-w 1200 --img-h 800 --box-w 10 --box-h 6 --unit cm --mode contain
python /skills/weekly-skill/scripts/template.py consistency /app/work/pages.json

# 目标模板结构 + 输出 deck 的真实继承/part hash；报告不是 result.json。
python /skills/weekly-skill/scripts/template.py inspect /input/template.pptx \
  --deck /app/output/deck.pptx --output /app/work/inspect.json

# 无 outline 时，从 source 每页读取标题、正文、表格结构/逐格文本、图片与备注。
python /skills/weekly-skill/scripts/template.py adapt \
  --source /input/source.pptx \
  --template /input/template.pptx \
  --mapping /app/work/layout_mapping.json \
  --out /app/output/deck.pptx \
  --report /app/work/deck.adaptation.json

# 有输入大纲时增加 --outline；图片路径相对于 outline JSON。
# python /skills/weekly-skill/scripts/template.py adapt \
#   --source /input/source.pptx --template /input/template.pptx \
#   --mapping /app/work/layout_mapping.json --outline /app/work/outline.json \
#   --out /app/output/deck.pptx --report /app/work/deck.adaptation.json

# 重开 PPTX + zip + 源内容/表格 + 逐页 shape 边界/图片纵横比 + PDF/PNG 数量核对。
python /skills/weekly-skill/scripts/template.py verify-artifacts \
  --pptx /app/output/deck.pptx --source /input/source.pptx \
  --expectations /app/work/deck.adaptation.json --expected-slides 10 \
  --template /input/template.pptx --pdf /app/output/deck.pdf \
  --png-dir /app/output/png --output /app/work/verification.json

# 最后一步才生成正式结果；case_id、契约、字段与产物缺任一项都会 partial。
python /skills/weekly-skill/scripts/template.py finalize \
  --case /input/case.json \
  --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

`adapt` 同时生成 `deck.pptx`、适配报告、`template_map.json` 和 `deviations.json`，保存后重开核对页数、文本、表格、图片、备注及继承关系。标题/正文明确启用 word wrap 与 OOXML `normAutofit`，避免长文本沿用 `noAutofit` 静默溢出；这不等于已证明可读字号，仍须渲染视觉复核，不用字符数启发式把合理页面误判 partial。源表格不再压平进正文：逐页保留 rows/columns/cells，并用 `add_table` 真实重建；源 left/top/width/height 按源 slide 归一化后仿射映射到目标分配区域，重开后逐格核对文本、行列数及目标 box（2 EMU 容差）。有表格时所有自动图片与表格共享网格，不再把图片写进可能与表格交叠的 PICTURE 槽位；生成页的实质表格/图片交叠会失败，独立盘点原 deck 时不猜测 intentional overlay。表格无法读取、结构不一致或无法放置会明确失败，绝不静默遗漏。缺槽位时只在该页版心内增加 shape 并记录 deviation；不硬编码 `layout[1]` 或 placeholder `idx=1`，不丢未映射内容。映射找不到、内容写不全或重开验证失败即失败，不能写成 success。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`。
- `/input/task.md`：任务说明。
- 材料：论文、目标模板 PPTX、源/起始 deck，或单独整理的输入大纲与图片。
- 工作目录 `/app/work`；最终产物 `/app/output/`。

**先读 `case.json`、`task.md`、源材料和模板，再动手。** 源材料与模板是内容/结构的事实依据。

### mapping 与 outline 最小格式

`layout_mapping.json` 按页面角色映射到**目标模板中实际存在的 layout 名称或 partname**：

```json
{"layouts":{"default":"Title and Content"}}
```

只有需要区分页面角色时才增加 `"title":"Title Slide"`、`"section":"Section Header"` 等映射和 `pages: [{"page":1,"role":"title"}]`。也可将某页 `layout` 直接写在 `pages` 项；跨 master 重名时用 `{"layout": "Title Slide", "master": "Master1"}`。显式整数 `index` 仅作为用户明确指定的映射值支持，不是脚本默认回退。

可选 `outline.json`：

```json
{
  "pages": [
    {
      "page": 1,
      "role": "title",
      "title": "真实标题",
      "body": ["要点一", "要点二"],
      "images": [{"path": "figure1.png", "fit": "contain"}],
      "notes": "真实演讲备注"
    }
  ]
}
```

图片 `fit` 为 `contain`（完整保留、报告留白）或 `fill`（等比填满、对称裁切）。可用 `box: {"left": 1, "top": 8, "width": 10, "height": 6, "unit": "cm"}` 指定页内位置；未指定时优先使用实际 PICTURE 槽位，槽位不足则在版心网格补 shape。

可选表格格式为 `tables: [{"rows": 2, "columns": 2, "cells": [["指标", "数值"], ["准确率", "98.6%"]]}]`；源 deck 自动提取时还带 `source_box`/`source_slide_size`。outline 表格可像图片一样给显式 `box`，未给几何时使用分配区域；`cells` 与行列声明不符会失败。

## 核心流程（按序执行）

1. **读边界**：读 `case.json`/`task.md`，确定源材料、模板路径与 `output_contract`。
2. **检查依赖**：确认 `python-pptx` 和渲染器是否真实可用；脚本不自动安装。缺少 `python-pptx` 时 Agent 可按环境用 `python -m pip install python-pptx` 安装并重试，安装/网络失败或重试后仍不可用才以依赖原因记 partial；不假写产物。
3. **读模板结构**：读取 master/layout 的 partname、placeholder 类型和几何、theme 可读的字体与颜色。
4. **提取内容**：按源页或大纲提取标题、长正文、表格结构及逐格文本、图片和备注；不静默丢弃。
5. **实际适配**：按页面角色选真实 layout，写标题/正文/图片/备注，并用真实 table shape 重建表格；缺槽位在版心补 shape 并记录。
6. **版式约束**：固定版心内定位对齐；标题/正文启用换行与 `normAutofit`。Agent 仍应优先提供简洁大纲，并在渲染后检查可读字号；自动适配不能代替视觉审查。
7. **字体颜色**：沿用主题字体色；需要回退时用 `font-discovery` 并记录，不猜主题值。
8. **图表适配**：contain/fill 均保持宽高比；fill 报告四边 crop，contain 报告留白与偏移。
9. **批量一致性**：仅在相同 `layout + role` 组内比较页脚/页码/标题位置/字号；空页和缺字段失败。
10. **重开与渲染验证**：重开 PPTX、检查 zip、逐页核对内容/表格、shape 边界和图片纵横比；真实导出 PDF/PNG 后核对页数/数量和可读性。优先用 execute 自动串接并避免漏传 evidence。
11. **最终落盘**：先写 draft，再用 `finalize` 严格核对契约、case_id 与产物；正常路径须完成首次写后重读、写入 `reread_verified=true` 及最终重读。

## 模板套用（母版/版式/占位符继承）

- **读结构**：`slide_masters` → `slide_layouts` → `placeholders`，记录名称与 partname、类型/位置/尺寸。
- **写入正确版式**：封面、章节、内容、图表页按映射选版式；以 placeholder 类型和几何选槽位，不按固定 idx。
- **保留主题**：以目标模板为 PPTX 包基底，不重建空白演示文稿；主题字体色未被显式读取时不编造。
- **缺槽位**：选最接近的已映射版式，可在该页版心内增加文本/图片 shape，并在 `deviations`/`change_log` 说明。
- **继承可查**：每页由实际 `slide.slide_layout.slide_master` 计算关系；同时比较模板与输出 master/layout/theme 的 SHA-256。XML 可解析时另做规范化 hash；两者都不可比时明确限制，`inheritance_ok` 不得自报 true。

## 版式、字体与图表

- **版心**：新增内容限制在该页安全版心或实际槽位内；多图用统一网格，不覆盖未处理的正文。
- **字号阶梯**：标题/小节/正文/注释形成一致层级；`normAutofit` 只处理框内溢出，不证明最小可读字号，需看真实渲染。
- **字体色**：中英文字体、主题色和强调色按模板；缺失字体回退要记录。
- **contain**：`min(box_w/img_w, box_h/img_h)`，完整图片居中，`crop_needed=false`，返回 padding/offset。
- **fill**：`max(...)`，返回原图 left/right/top/bottom 对称裁切比例；非正或非有限尺寸直接报错。
- **图号**：图注与正文引用一致；源图不可读时标 `unreported`/partial，不用占位图冒充。

## 批量一致性与产物校验

`pages.json` 每页必须有：

```json
{"page": 2, "layout": "Title and Content", "role": "content", "footer": true,
 "page_number": true, "title_pos": "left", "title_pt": 28, "body_pt": 18}
```

同一 layout/role 组的首页是组基线；封面不再作为所有内容页的基线。空数组、缺字段、重复页码、非正字号、非布尔 footer/page_number 都会失败。

`verify-artifacts` 的证据范围：

- PPTX：zip `testzip`、必要 part、python-pptx 重开、真实 slide 尺寸、实际页数、逐页文本/正文/备注/图片/表格盘点；提供 `--source` 或适配报告时逐项比对，否则明确“内容完整性未证明”。显式 `--expected-slides` 与 source/expectations 页数分别核对，后者不再覆盖任务页数。表格另核对表格数、rows/columns、逐单元格原始文本及适配报告中的目标 box（2 EMU 容差）；仅对适配报告描述的生成页硬查超过 12700 EMU 的表格/图片交叠。
- shape 边界：逐页只枚举 `slide.shapes` 顶层 shape，group 按整体外框；不把 layout/master 装饰算成 slide shape。left/top/right/bottom 相对真实 slide 尺寸，允许 12700 EMU（1 pt，约 0.035278 cm）的细小越界；负尺寸或超过该容差的严重越界写入 `shape_bounds.issues` 并使验证失败。
- 图片纵横比：能读取原生尺寸时，以 crop 后有效原生宽高比对比 shape 声明宽高比，相对误差容差 1%；超过即记 `stretch_suspected`/issue。适配报告既有 contain/fill 记录随图片盘点保存，fill 的非零 crop 标为 `intentional_crop`，不会把有意裁切本身误报为拉伸；不把不可读原生尺寸伪称已核验。
- PDF：优先使用已有 pypdf/PyMuPDF/pdfinfo 读取实际页数；都不可用时才扫描未压缩页对象字典并标注限制，stream 内的 `/Type /Page` 文本不计页。
- PNG：检查真实文件、完整 chunk 边界、IHDR/IDAT/IEND、尺寸及逐 chunk CRC，再比较有效 PNG 数与 PPTX 页数；截断或 CRC 损坏不能算有效导出。
- `render_ok` 只由实际导出件可读性及数量核对计算；未提供导出件时为 `null`。
- `matches_pptx=true` 仅表示 **PDF/PNG 可读且页数/数量匹配**，报告中的 `matches_scope` 不声称逐像素一致。
- `visual_qc` 在未实际逐页视觉审查时保持 `null` 并给原因；不能由计划、页数一致或文字推理改成 true。
- 显式声明的 `--source`/`--expectations` 必须真实存在且为文件；缺失时结果为 `partial` 并列出声明路径，不能回退成“仅盘点”或静默改用其他报告。独立命令缺省时仍可找同名 `.adaptation.json`；finalize 不使用这种隐式回退。

## 输出契约与 finalize

`execute` 自动生成的 draft 含 `source.path`、`template.path`、`mapping.path`、`adaptation_report.path`、`expected_slides`、deck/export/png/verification/deviations/change_log；finalize 再次独立复验，execute 自身不绕过任何硬门。adapt 抛错时也会保留失败 adaptation report 并落 partial，便于定位。

字段以 `case.json` 的 `output_contract` 为准。`finalize` 支持 `required_files`、`required_artifacts`、`artifacts`、`files`、`outputs`、`required_fields`/`required`，以及 deck/export/pptx/pdf 等 path 对象。相对产物路径以最终 `result.json` 所在目录为基准。draft 必须显式给出合法 `status`，不会默认 success。

建议 draft 结构：

```json
{
  "case_id": "<与 case.json 完全一致>",
  "status": "success",
  "source": {"path": "/input/source.pptx"},
  "template": {"path": "/input/template.pptx"},
  "adaptation_report": {"path": "/app/work/deck.adaptation.json"},
  "expected_slides": 10,
  "report": {"adaptation_report": {"path": "/app/work/deck.adaptation.json"}},
  "template_map": [{"layout": "Title Slide", "master_partname": "/ppt/slideMasters/slideMaster1.xml"}],
  "deck": {"path": "/app/output/deck.pptx", "slide_count": 10, "editable": true, "inheritance_ok": true},
  "export": {"path": "/app/output/deck.pdf", "render_ok": true, "matches_pptx": true, "matches_scope": "page_count"},
  "verification": {"path": "/app/work/verification.json", "visual_qc": null},
  "deviations": [{"page": 3, "what": "added_body_textbox", "why": "目标 layout 无正文槽位"}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

draft 应显式提供 `source`、`template`、`adaptation_report` 与 `expected_slides`；`report.adaptation_report` 是顶层 `adaptation_report` 的等价写法（示例明确展示两者指向同一报告，实际至少保留一种），`deck.slide_count` 可在未写顶层 `expected_slides` 时提供预期页数。这些相对路径均以最终 `result.json` 所在目录解析。finalize 只复验这些显式声明，不猜测 source/template/report 路径，也绝不把 `verification.path` 当作 expectations；`finalize_evidence.declared_inputs` 记录本次实际传入参数，`evidence_scope`/`limitations` 记录内容、模板继承与导出件核验边界。声明的 source/expectations 缺失或不可读时必须 partial，不能静默降级为仅盘点。

`case_id` 不一致/缺失、契约不可识别、必需字段缺失、产物不存在或为空、draft 声称 success 但明确验证字段为 false，都会强制写成 `partial` 并列出 `status_reason`。真实 PPTX 始终必需：draft 必须通过 `deck.path`/`pptx` 声明它；finalize 每次直接调用现有 `verify-artifacts`，同时核验 draft 声明的 PDF/PNG，并用本次独立结果覆盖 `verification`，记录 `evidence_scope`/`finalize_evidence`。假 PPTX、缺 PPTX 声明或任一独立核验失败均会 partial，不能靠 draft 自报 `verification.ok=true` 成功。正常路径先写结果并完整重读比较，一致后才写入 `finalization.reread_verified=true`，再做一次完整重读比较；不一致会报错并形成带原因的 partial。finalize 本身成功落盘时命令返回 0；完成度只看 JSON 的 `status`。它复用独立验证实现，但不执行新的逐页人工视觉审查，`visual_qc` 仍保持 null。

## 异常处理

| 情况 | 处置 |
|---|---|
| python-pptx 不可用 | 脚本不自动安装；Agent 可按环境执行 `python -m pip install python-pptx` 后重试；安装/网络失败或重试后仍不可用才以依赖原因记 `partial + status_reason`，不生成虚假 PPTX |
| 渲染器不可用或渲染失败 | `partial + status_reason`；不生成虚假 PDF/PNG |
| 映射或 layout 不存在 | 适配失败；列出可用 layout，不随便回退到 layout[1] |
| 模板缺槽位 | 版心内增加 shape，写 deviation；内容不能遗漏 |
| 图片/备注读写失败 | 验证失败并 partial，不把缺失内容当作完成 |
| 表格读取/重建失败 | 明确报错或 partial；禁止只保留压平文本、静默丢表格 |
| shape 负尺寸/严重越界、图片疑似拉伸、生成页表格/图片实质重叠 | 记 issue、验证失败并 partial；边界/交叠仅豁免 12700 EMU 内 |
| 长标题/正文 | 启用换行与 normAutofit；Agent 用简洁大纲并检查真实渲染的可读性，不做字符数硬判 |
| PDF/PNG 未生成、不可读、页数不符、PNG chunk/CRC 损坏 | `render_ok=false` 或 null，最终 partial |
| 未做视觉检查 | `visual_qc=null` + 原因；不声称视觉一致 |
| 只完成部分页 | partial，报告实际完成页与缺失内容 |

## 输出前硬门（缺一即 partial）

1. 模板真实套用，逐页继承与 part 保留由重开/hash 证据支持。
2. 标题、正文、表格、图片、备注无静默遗漏；表格逐格/行列/位置核验通过，新增 shape 均有 deviation。
3. 标题/正文已启用 wrap/normAutofit，字体色与图表处理有依据；无未解释的 shape 严重越界、图片拉伸或生成页表格/图片交叠。可读字号仍以渲染审查为准。
4. 一致性按 layout/role 分组，无空页/缺字段被放过。
5. 真实 PPTX 重开和 zip 完整性通过；finalize 独立复验成功；PDF/PNG 来自真实渲染且数量匹配。
6. `visual_qc`、依赖失败和解析限制诚实标注，计划不等于证据。
7. `result.json` 仅由 finalize 生成，case_id、状态、契约字段与真实产物一致；success 的正常落盘结果必须有 `finalization.reread_verified=true`。
