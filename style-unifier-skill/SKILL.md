---
name: figure-series-style-unifier
description: >-
  统一一套科研系列图的素材与视觉风格：从给定图稿、对象说明与可用素材中提炼一份
  可复用的样式配置（配色 hex、字体、描边、对象→素材映射、绘制规则），据此逐图生成
  或改绘系列图，保证同类对象画法/图标/配色/字体一致，并保留原科学内容、布局朝向与
  节点数量；交付可编辑 SVG + PNG 预览 + 样式配置 + 素材对应关系。当任务要求系列图
  素材复用、风格统一、图稿新增或替换并沿用既有样式时使用。
---

# 科研绘图·系列图素材与风格统一（figure-series-style-unifier）

把一套科研系列图统一到同一套视觉规则：**样式配置是唯一事实来源**，系列里每一张图、以后新增或替换的每一张图，都从这份配置取配色、字体、描边和素材映射，保证一致、可复用、可复核。

判断做没做对，看四点：指定对象和素材是否用对；系列图画法/配色/字体是否统一；原科学内容是否完整保留未被篡改；交付的图稿与配置是否符合要求。

## 运行时工具（主路径，必读）

运行时提供生图模型（用于生成/改绘图稿）、`scientific-python`（matplotlib 可导出 SVG+PNG）、`browser-automation`（可渲染 SVG→PNG）、`office-renderer`、`font-discovery`（定位字体）。

- **首选确定性 SVG**：系列图要求「逐元素一致」，用 `scientific-python`/手写 SVG 按样式配置生成，可保证配色 hex、字体、素材一一对应；同时导出 PNG 预览。
- **生图模型用于**：内容复杂、无法用矢量模板表达的图稿；**必须**把样式配置转成明确 prompt（hex、字体、对象→素材、画法规则）再调用，生成后做一致性检查。

**确定性助手脚本**：本 Skill 安装在 `/skills/weekly-skill/`，脚本绝对路径 `/skills/weekly-skill/scripts/style.py`。在 Bash 里用 `python` 或 `python3` 实际执行：

```bash
cd /app/work
python /skills/weekly-skill/scripts/style.py init --id G01 -o style.json          # 生成默认样式配置
python /skills/weekly-skill/scripts/style.py validate style.json                   # 校验配置（hex/字体/映射/规则）
python /skills/weekly-skill/scripts/style.py check style.json --figures figures.json   # 逐图元数据核对
python /skills/weekly-skill/scripts/style.py grayscale --colors "#0072B2" "#E69F00"   # 灰度可辨检查
# 图件、style.json、asset_map.json 与 delivery.json 准备好后，必须一键审计+收束：
python /skills/weekly-skill/scripts/style.py execute \
  --case /input/case.json --manifest /app/work/delivery.json --output-dir /app/output
# 已有 result.json 时只复查（不改文件）：
python /skills/weekly-skill/scripts/style.py audit \
  --case /input/case.json --result /app/output/result.json --output-dir /app/output
```

**必须实际生成图件**（`/app/output/` 下要有可编辑 SVG + PNG 预览 + style.json + asset_map.json），不能用文字描述替代。`execute` 是最后硬门：无论成功失败都写 `result.json` 与 `contract_audit.json`，失败返回非零并把状态收束为 `partial`，不能跳过 finalize。它只检查文件、结构和显式证据，**不代替读图的科学/视觉判断**。

## 何时使用

- 任务要求系列图素材复用、风格统一、图稿新增/替换并沿用既有样式。
- 输入有 `/input/case.json`、`/input/task.md`，材料含图稿、对象说明、可用素材、参考样式。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`。
- `/input/task.md`：任务说明（给定图稿、对象、素材、参考视觉要求）。
- 材料：一组已有/待增补图稿、对象说明、可用素材（图标/图元）、参考图或明确样式要求。
- 工作目录 `/app/work`，最终产物 `/app/output/`。

**先读 `case.json`、`task.md`、素材与参考图，再动手。** 素材的「科学含义、需用素材、参考视觉要求」由输入明确给出，是唯一事实依据。

## 核心流程（按序执行）

1. **读边界**：读 `case.json`/`task.md`，列出图稿清单、每个对象及其科学含义、可用素材清单、参考样式要求、`output_contract`。
2. **提炼样式配置**：把散落的视觉要求固化成一份 `style.json`（见「样式配置结构」），作为唯一事实来源；来源定位写进 `style.json` 的 `source`。
3. **建素材映射**：对象 → 默认素材/图元与语义角色（`asset_map`）；同一对象跨图默认复用同一素材、颜色、尺寸。只有 case 明确允许阶段变化时，才在对应 mapping entry 写 `exceptions`（精确到 stage，并写理由）；素材缺的标 `uncertainty`。
4. **逐图生成/改绘**：对每张图，读取其**科学内容、布局朝向、节点数量**并原样保留；只替换/统一画法、图标、配色、字体，不增删对象、不改结构。
5. **导出并标注**：可编辑 SVG + PNG 预览（每张图都出）；SVG 里字体用 `font-family` 指定，颜色用样式配置的 hex。根元素写 `data-figure-id`、`data-style-id`、`data-orientation`；每个科学节点用唯一 `data-node-id`，指定对象写 `data-object` 与实际 `data-asset`。这些只加机器可审计元数据，不改科学内容。
6. **读图复核 + 机器检查**：逐图读图核对科学内容、布局、指定对象/素材数量，把结果写入每图 `visual_review`；再以 `execute` 检查真实文件、SVG/PNG、素材引用、基线节点数/朝向和 output_contract。
7. **收束产出**：系列图 SVG/PNG + `style.json` + `asset_map.json` + `contract_audit.json` + `/app/output/result.json`。只有审计通过且视觉复核全部通过才是 `success`。

## 样式配置结构（唯一事实来源）

```json
{
  "style_id": "G01-basic",
  "source": "从 case 输入与参考图提炼",
  "palette": {
    "background": "#FFFFFF",
    "text": "#000000",
    "series": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"],
    "roles": {"primary": "#0072B2", "secondary": "#E69F00"}
  },
  "font": {
    "family": "Arial", "title_pt": 12, "label_pt": 10, "tick_pt": 8,
    "roles": {"label": {"family": "Arial", "size_pt": 10}}
  },
  "stroke": {"width": 1.5, "corner": "round", "dash": []},
  "node": {"shape": "circle", "fill": "#0072B2", "stroke": "#000000", "size": 8},
  "asset_map": {
    "对象A": {"asset": "assets/icon-A.svg#icon", "roles": {"palette": "primary", "font": "label"}},
    "对象B": "assets/icon-B.svg"
  },
  "rules": [
    "同一对象默认复用同一素材与语义角色；阶段变化只使用显式 exceptions",
    "字体统一：标题 12pt / 标注 10pt / 刻度 8pt，family Arial",
    "描边 1.5、圆角；连续量色标用感知均匀色（避免彩虹色）",
    "配色色盲安全（Okabe-Ito 或等价）并做灰度检查",
    "保留每张图原科学内容、布局朝向与节点数量，不增删"
  ]
}
```

- **palette 必须用 hex**（可精确比对），不写「蓝色/深蓝」等模糊词。
- **font 必须指定 family 与字号**；中文/特殊符号用 `font-discovery` 定位可用字体。
- **asset_map 默认一一对应**：同一对象默认只用一个素材；同一素材可被多个对象用。合法的阶段性替代只能写入该对象的 stage `exceptions`，不得另建同 object 的冲突 mapping。
- `palette.roles` 是语义角色名 → 真实 hex；`font.roles` 是角色名 → 真实 `family` + 正数 `size_pt`。对象在 `style.asset_map` 或独立 `asset_map.json` 声明 `roles` 后，审计会核对引用存在、跨 stage 默认一致，并核对 SVG 上的实际 `fill` / `font-family` / `font-size`。
- 机器可识别的 canonical 字段以 `references/consistency-schema.json` 为准；不要自造 role 别名或把 exception 写成全局替换。
- `rules` 是可执行的检查点，不是空话；每条能逐图核对。

## 素材映射规则

- 素材来源：优先用 case 提供的素材；若 Skill 包内提供模板图元（`.svg`，纯文本合法），写明路径。
- **对象 → 默认素材** 一一对应；颜色、尺寸、线型随对象固定，跨图不变。不同阶段确有合法变化时，只在该 stage 的 exception 覆盖明确列出的 `asset`/`roles`，其余规则继续继承默认值。
- 素材复用：同一对象在系列中出现 N 次，未列 exception 的 stage 都用同一个素材文件/图元标识，不用近似替代。
- 素材缺失或对象无对应素材：标 `uncertainty`，不自行创造新对象或猜测科学含义。

## 生图模型调用（改绘/生成系列图）

**改绘已有图（保真）**：把原图作为参考图传入，prompt 只改视觉、不改内容。prompt 必须逐项写明：

1. **保留清单**（逐字）：「保留原图所有节点、对象数量、标签文字、数值、箭头方向、连接关系、布局朝向与相对位置，不增删、不镜像、不旋转、不重排」。
2. **改动清单**（来自 style.json）：「仅统一以下视觉：配色 hex 值 ……、字体 family 与字号 ……、描边宽度 ……、图标/素材按对象映射 ……」。
3. **禁止清单**：「不得重画科学内容、不得替换对象、不得新增或删除任何元素」。

**生成新图（无原图可改）**：prompt 从 style.json + asset_map + 对象说明构造，明确对象数量、每个对象用哪个素材、配色 hex、字体、布局朝向；生成后逐项核验。

**生成后必核验**：用读图能力重读生成图，核对——节点/对象数量与原图一致、标签与数值未变、朝向未变、配色 hex 与字体与 style.json 一致。任何不一致：重新生成或用确定性 SVG 重画，写 `change_log`，绝不把不一致的图当成品交付。

## 内容保留规则（不可篡改）

- **节点数量**：每张图的节点/对象数量与原图一致，不增不减。
- **布局朝向**：方位、方向、相对位置保留，不镜像、不旋转、不重排。
- **科学内容**：标签、数值、连接关系、图例含义原样保留；只允许统一画法/配色/字体/图标。
- 任何增删改动写进 `change_log`，并说明理由（如「纠正了图例配色，未改动数据」）。

## 一致性检查表（出图前逐图核对）

- [ ] 同对象 → 默认同素材；任何不同阶段素材都有精确 stage exception 与理由，无近似替代。
- [ ] 同对象 → 默认同语义角色/颜色（hex 逐位一致）；exception 只覆盖明确声明的 stage/role。
- [ ] 字体 family + 字号与 `font` 一致。
- [ ] 描边宽度/圆角/线型与 `stroke` 一致。
- [ ] 节点数量、布局朝向、连接关系与原图一致。
- [ ] 色盲安全 + 灰度可辨（`scientific-python` 做灰度检查）。
- [ ] SVG 可编辑（文本格式，`font-family` 与 hex 可检索）。

## 可审计交付与一键收束（必须执行）

### 1. 可复用 asset-to-stage mapping

`/app/output/asset_map.json` 是独立文件，不能只把映射写在提示词里。`stages` 的键必须是 `figures[].id`，值是该对象在图中的指定数量；不知道数量时可用 stage 字符串数组，但仍须读图核对。素材路径相对本 JSON 文件解析，可用 `icon.svg#fragment`；文件与 fragment 都必须真实存在。

```json
{
  "style_config": "style.json",
  "mapping": [{
    "object": "对象A",
    "asset": "assets/icon-A.svg#icon",
    "stages": {"fig1": 2, "fig2": 1},
    "roles": {"palette": "primary", "font": "label"},
    "exceptions": [{
      "stage": "fig2",
      "asset": "assets/icon-A-alternate.svg#icon",
      "roles": {"palette": "secondary"},
      "reason": "case 明确要求 fig2 使用阶段特定的替代图标"
    }]
  }]
}
```

上例同时展示了默认复用与**可选的**显式例外：没有合法阶段变化时删除整个 `exceptions` 字段；只有角色变化时可省略 exception 的 `asset`，只有素材变化时可省略其 `roles`。`stage` 必须已列入 `stages`，`reason` 必填；同一 object/stage 不得重复 exception。例外只能覆盖该 stage 的 `asset` 与 `roles`，**不能覆盖对象数量、baseline node count 或 orientation**，也不改变其他 stage。

`style.json` 的 `asset_map` 保存默认素材/角色，独立 mapping 的默认 `asset` 必须与它一致；exception 不反向篡改全局默认。mapping/style 未声明 `roles` 且 SVG 也无 role 标记时，可选角色检查不触发；一旦在配置或 SVG 中提供角色，`primary`/`label` 等引用必须真实存在于 `style.palette.roles`/`style.font.roles`，两处默认声明不得冲突。即使只在 SVG 提供角色，同对象跨 stage 的不同 role 也会被检出，合法变化仍须写 exception。canonical schema 见 `references/consistency-schema.json`。

输出 SVG 的每个对应元素写 `data-object`、`data-asset`；启用角色时还写 `data-palette-role`、`data-font-role` 及直接可审计的实际值（不要用脚本猜测 CSS 继承）：

```xml
<g data-node-id="n1" data-object="对象A" data-asset="assets/icon-A.svg#icon"
   data-palette-role="primary" data-font-role="label"
   fill="#0072B2" font-family="Arial" font-size="10pt">...</g>
```

审计按 object + stage 取默认/exception 期望值，核对素材文件与 fragment、角色引用、role 对应的 hex/字体/字号及实际 SVG 属性。同 object/stage 内多个值或未声明的跨图漂移会报具体 `figure/object[occurrence]` 位置并收束为 `partial`。素材实际通过 `<use href=...>` 或 `<image href=...>` 引用时，本地目标也必须存在。

### 2. delivery.json（result 草稿 + 可复核基线 + 视觉复核）

```json
{
  "case_id": "<原样复制>",
  "style_config": {"path": "style.json", "style_id": "G01-basic"},
  "asset_map": "asset_map.json",
  "figures": [{
    "id": "fig1", "svg": "fig1.svg", "png": "fig1.png",
    "baseline": {"case_pointer": "/figures/0"},
    "visual_review": {
      "reviewed": true,
      "scientific_content_preserved": true,
      "layout_preserved": true,
      "node_count_preserved": true,
      "specified_objects_and_asset_counts_match": true,
      "notes": "已对照原图逐字检查标签、数值、连接与指定数量"
    }
  }],
  "evidence": [], "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- 首选 `baseline.case_pointer`：指向 `case.json` 中含 `node_count`（或 `nodes`）与 `orientation`（或 `layout_orientation`）的图稿对象；审计会解析指针，不接受仅抄一个无法定位的数字。也支持 `source_svg`（带相同节点/朝向标记）或 `nodes` + `orientation` + 明确 `evidence` 定位。
- `case` 图稿对象若有 `object_counts`/`asset_counts`/`specified_objects`，也会与 SVG 的 `data-object` 实际计数比对。
- `visual_review` 的五项只能在**实际读图检查后**置 `true`。机器解析无法证明标签数值或科学语义正确，不能自动替填。
- `execute` 会从 SVG 标记回填 `nodes`、`orientation`、baseline 值及证据路径；不会修改 SVG 中的科学内容。

### 3. 最后执行

```bash
python /skills/weekly-skill/scripts/style.py execute \
  --case /input/case.json --manifest /app/work/delivery.json --output-dir /app/output
```

通过才返回 0 并写 `status=success`；任何硬门失败都返回 1、写 `status=partial` 和具体 `status_reason`。即使 manifest 损坏，也尽力留下带正确 `case_id` 的 `result.json` 和审计报告。随后可运行 `audit` 独立复查。

机器硬门包括：`case_id` 原样匹配；`output_contract.required`/`required_fields`/JSON Schema `properties`/`fields` 与 `required_artifacts`；文件真实非空且交付路径位于 output；SVG XML 可解析且含矢量/文本而非仅栅格；PNG signature/IHDR/IDAT/IEND、CRC、zlib 与 scanline 可解析；素材文件和 fragment、SVG 本地 href、style↔mapping 一致；可选语义角色引用及其真实 hex/字体值、默认跨图一致性与精确 stage exception；唯一节点标记、节点数、朝向、stage/对象数量；视觉复核声明完整。机器报告通过不等于视觉审美或科学真实性被自动证明。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准；草稿中的自定义必填字段必须保留，`execute` 不会替 Agent 猜测缺失字段。标准字段包括：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "style_config": {"path": "style.json", "style_id": "G01-basic"},
  "asset_map": "asset_map.json",
  "figures": [{"id": "fig1", "svg": "fig1.svg", "png": "fig1.png", "nodes": 5, "orientation": "horizontal"}],
  "consistency": {"machine_checked": true, "machine_passed": true},
  "evidence": [], "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **图与配置真实存在**于 `/app/output/`；路径优先写相对 output 的可移植路径。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 最小调用示例（端到端，示意输出）

```bash
# 1. 读输入，列出图稿/对象/素材/参考样式（来自 /input/case.json + task.md）
# 2. 提炼样式配置并校验：
python /skills/weekly-skill/scripts/style.py init --id G01 -o /app/output/style.json
# 再按 case 的素材映射与样式要求手工补全 style.json 的 palette/font/asset_map/rules
python /skills/weekly-skill/scripts/style.py validate /app/output/style.json   # -> {"valid": true}
# 3. 逐图改绘（保真）：原图作参考，prompt 只改配色/字体/图标，保留节点数、朝向、标签
#    输出 /app/output/fig1.svg + /app/output/fig1.png（每张图 SVG + PNG）
# 4. 元数据一致性核对（不能替代 contract execute）：
python /skills/weekly-skill/scripts/style.py check /app/output/style.json --figures /app/output/figures.json
# 5. 按上一节准备 asset_map.json 与 /app/work/delivery.json，读图并填 visual_review，最后一键收束：
python /skills/weekly-skill/scripts/style.py execute \
  --case /input/case.json --manifest /app/work/delivery.json --output-dir /app/output
```

（以上为示意，正式案例按 `/input/case.json` 的 `output_contract` 与材料路径执行。）

## 异常处理

| 情况 | 处置 |
|---|---|
| 素材缺失/无对应图标 | 标 `uncertainty`，不自行创造对象或猜测含义 |
| 参考样式不明确 | 用色盲安全默认（Okabe-Ito）+ 写 `source` 说明，不写模糊色名 |
| 生图模型输出与配置不一致 | 做一致性检查，不一致的重新生成或改用确定性 SVG |
| 中文字体缺失 | `font-discovery` 定位，找不到就统一英文字体 + `uncertainty` |
| SVG→PNG 失败 | 用 `browser-automation` 或 matplotlib 另路渲染，标 `partial` |
| 节点数量/布局不一致 | 停止改绘，先核对原图，写 `conflicts` |
| 脚本失败 | 记录错误并标 `uncertainty`；仍尽量用 `execute` 留下 partial result 与审计，不伪报通过 |

## 输出前硬门（缺一即 partial）

1. **样式配置唯一**：`style.json` 存在且配色为 hex、字体有 family/字号、有 asset_map 与 rules。
2. **素材用对**：指定对象使用默认指定素材或有理由的 stage exception，无近似替代。
3. **风格统一**：系列图配色/字体/描边/图标与 `style.json` 一致（逐图核对）。
4. **内容保留**：节点数量、布局朝向、科学内容未篡改。
5. **图件交付**：每张图有可编辑 SVG + PNG 预览。
6. **配置可复用**：新图/替换图能按 `style.json` + `asset_map.json` 继续沿用。
7. **机器收束**：`execute` 返回 0；若返回 1，不得手工把状态改成 success，先修报告中的错误。
8. **诚实**：字段与 `output_contract` 一致，失败/缺失不静默。

## 自查清单（写 delivery.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、素材与参考图，对象科学含义与素材清单清楚。
- [ ] `style.json` 配色为 hex、字体明确、asset_map 一一对应、rules 可执行。
- [ ] 同对象默认同素材/角色/颜色/尺寸；合法阶段差异均有精确 exception，数量/node count/orientation 未被 exception 改写。
- [ ] 节点数量、布局朝向、科学内容与原图一致。
- [ ] 每张图有可编辑 SVG + PNG 预览。
- [ ] 色盲安全 + 灰度可辨；中文/特殊符号字体已定位。
- [ ] 一致性检查通过，证据写清「图 ↔ 配置」对应关系。
- [ ] 已执行 `execute`；`result.json` 含正确 `case_id` 与全部 `output_contract` 字段，状态与 `contract_audit.json` 一致。
