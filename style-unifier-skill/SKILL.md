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
- 脚本失败就跳过，用推理完成并写证据；图与配置必须真实生成到 `/app/output/`。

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
3. **建素材映射**：对象 → 素材/图元 一一对应（`asset_map`）；同一对象在整个系列只用同一素材、同一颜色、同一尺寸；素材缺的标 `uncertainty`。
4. **逐图生成/改绘**：对每张图，读取其**科学内容、布局朝向、节点数量**并原样保留；只替换/统一画法、图标、配色、字体，不增删对象、不改结构。
5. **导出**：可编辑 SVG + PNG 预览（每张图都出）；SVG 里字体用 `font-family` 指定，颜色用样式配置的 hex。
6. **一致性检查**：逐图核对——同对象同素材、配色 hex 与字体与配置一致、节点数量与原图一致、内容未篡改（见「一致性检查表」）。
7. **产出**：系列图 SVG/PNG + `style.json` + `asset_map` + `/app/output/result.json`。

## 样式配置结构（唯一事实来源）

```json
{
  "style_id": "G01-basic",
  "source": "从 case 输入与参考图提炼",
  "palette": {
    "background": "#FFFFFF",
    "text": "#000000",
    "series": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"]
  },
  "font": {"family": "Arial", "title_pt": 12, "label_pt": 10, "tick_pt": 8},
  "stroke": {"width": 1.5, "corner": "round", "dash": []},
  "node": {"shape": "circle", "fill": "#0072B2", "stroke": "#000000", "size": 8},
  "asset_map": {"对象A": "assets/icon-A.svg", "对象B": "assets/icon-B.svg"},
  "rules": [
    "同一对象 → 同一素材、同一颜色、同一尺寸，贯穿全系列",
    "字体统一：标题 12pt / 标注 10pt / 刻度 8pt，family Arial",
    "描边 1.5、圆角；连续量色标用感知均匀色（避免彩虹色）",
    "配色色盲安全（Okabe-Ito 或等价）并做灰度检查",
    "保留每张图原科学内容、布局朝向与节点数量，不增删"
  ]
}
```

- **palette 必须用 hex**（可精确比对），不写「蓝色/深蓝」等模糊词。
- **font 必须指定 family 与字号**；中文/特殊符号用 `font-discovery` 定位可用字体。
- **asset_map 必须一一对应**：同一对象绝不用两个素材；同一素材可被多个对象用。
- `rules` 是可执行的检查点，不是空话；每条能逐图核对。

## 素材映射规则

- 素材来源：优先用 case 提供的素材；若 Skill 包内提供模板图元（`.svg`，纯文本合法），写明路径。
- **对象 → 素材** 一一对应；颜色、尺寸、线型随对象固定，跨图不变。
- 素材复用：同一对象在系列中出现 N 次，都用同一个素材文件/图元标识，不用近似替代。
- 素材缺失或对象无对应素材：标 `uncertainty`，不自行创造新对象或猜测科学含义。

## 内容保留规则（不可篡改）

- **节点数量**：每张图的节点/对象数量与原图一致，不增不减。
- **布局朝向**：方位、方向、相对位置保留，不镜像、不旋转、不重排。
- **科学内容**：标签、数值、连接关系、图例含义原样保留；只允许统一画法/配色/字体/图标。
- 任何增删改动写进 `change_log`，并说明理由（如「纠正了图例配色，未改动数据」）。

## 一致性检查表（出图前逐图核对）

- [ ] 同对象 → 同素材（asset_map 一一对应，无近似替代）。
- [ ] 同对象 → 同颜色（hex 逐位一致，无近似色）。
- [ ] 字体 family + 字号与 `font` 一致。
- [ ] 描边宽度/圆角/线型与 `stroke` 一致。
- [ ] 节点数量、布局朝向、连接关系与原图一致。
- [ ] 色盲安全 + 灰度可辨（`scientific-python` 做灰度检查）。
- [ ] SVG 可编辑（文本格式，`font-family` 与 hex 可检索）。

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "style_config": {"path": "/app/output/style.json", "style_id": "G01-basic"},
  "asset_map": [{"object": "对象A", "asset": "assets/icon-A.svg", "color": "#0072B2"}],
  "figures": [
    {"id": "fig1", "svg": "/app/output/fig1.svg", "png": "/app/output/fig1.png", "nodes": 5, "orientation": "horizontal"}
  ],
  "consistency": {"checked": true, "palette_match": true, "font_match": true, "asset_match": true, "node_count_match": true},
  "evidence": [{"claim": "fig1 与 fig2 同对象同素材同色", "source": "style.json + asset_map 逐图核对"}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **图与配置真实存在**于 `/app/output/`；`figures` 写路径、节点数、朝向。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 异常处理

| 情况 | 处置 |
|---|---|
| 素材缺失/无对应图标 | 标 `uncertainty`，不自行创造对象或猜测含义 |
| 参考样式不明确 | 用色盲安全默认（Okabe-Ito）+ 写 `source` 说明，不写模糊色名 |
| 生图模型输出与配置不一致 | 做一致性检查，不一致的重新生成或改用确定性 SVG |
| 中文字体缺失 | `font-discovery` 定位，找不到就统一英文字体 + `uncertainty` |
| SVG→PNG 失败 | 用 `browser-automation` 或 matplotlib 另路渲染，标 `partial` |
| 节点数量/布局不一致 | 停止改绘，先核对原图，写 `conflicts` |
| 脚本失败 | 跳过脚本，用推理完成，标 `uncertainty`，不空输出 |

## 输出前硬门（缺一即 partial）

1. **样式配置唯一**：`style.json` 存在且配色为 hex、字体有 family/字号、有 asset_map 与 rules。
2. **素材用对**：指定对象用了指定素材，一一对应，无近似替代。
3. **风格统一**：系列图配色/字体/描边/图标与 `style.json` 一致（逐图核对）。
4. **内容保留**：节点数量、布局朝向、科学内容未篡改。
5. **图件交付**：每张图有可编辑 SVG + PNG 预览。
6. **配置可复用**：新图/替换图能按 `style.json` + `asset_map` 继续沿用。
7. **诚实**：字段与 `output_contract` 一致，失败/缺失不静默。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、素材与参考图，对象科学含义与素材清单清楚。
- [ ] `style.json` 配色为 hex、字体明确、asset_map 一一对应、rules 可执行。
- [ ] 同对象同素材同色同尺寸，贯穿全系列。
- [ ] 节点数量、布局朝向、科学内容与原图一致。
- [ ] 每张图有可编辑 SVG + PNG 预览。
- [ ] 色盲安全 + 灰度可辨；中文/特殊符号字体已定位。
- [ ] 一致性检查通过，证据写清「图 ↔ 配置」对应关系。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
