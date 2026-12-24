# 系列图风格统一参考资源（可复用）

`figure-series-style-unifier` Skill 的稳定参考：样式配置结构、素材映射规则、内容保留规则、一致性检查表、常见失败。

## 1. 样式配置结构（唯一事实来源）

```json
{
  "style_id": "G01-basic",
  "source": "case 输入与参考图",
  "palette": {"background": "#FFFFFF", "text": "#000000", "series": ["#0072B2", "#E69F00", "#009E73", "#D55E00", "#CC79A7"], "roles": {"primary": "#0072B2", "secondary": "#E69F00"}},
  "font": {"family": "Arial", "title_pt": 12, "label_pt": 10, "tick_pt": 8, "roles": {"label": {"family": "Arial", "size_pt": 10}}},
  "stroke": {"width": 1.5, "corner": "round", "dash": []},
  "node": {"shape": "circle", "fill": "#0072B2", "stroke": "#000000", "size": 8},
  "asset_map": {"对象A": {"asset": "assets/icon-A.svg#icon", "roles": {"palette": "primary", "font": "label"}}, "对象B": "assets/icon-B.svg"},
  "rules": ["同一对象默认复用素材/角色/颜色/尺寸，阶段变化写显式 exception", "字体统一", "保留内容/布局/节点数"]
}
```

- 配色必须 hex（可精确比对），不写模糊色名。
- 字体必须 family + 字号；中文/特殊符号用 `font-discovery` 定位。
- asset_map 默认一一对应；同一素材可被多对象用。合法阶段变化只在独立 asset_map.json 的该 object/stage 写 `exceptions`，不能另建冲突 object。
- `palette.roles` 的值必须为真实 hex，`font.roles` 必须为真实 `family` + 正数 `size_pt`；对象声明 roles 后，SVG 用 `data-palette-role`/`data-font-role` 和直接 `fill`/`font-family`/`font-size` 提供证据。完整 canonical 字段见 `consistency-schema.json`。

## 2. 素材映射规则

- 素材优先用 case 提供；Skill 包内可提供模板图元（`.svg` 纯文本合法）。
- 对象 → 默认素材一一对应；颜色/尺寸/线型随对象固定，跨图不变。exception 必须含已存在的 `stage` 与非空 `reason`，只覆盖该阶段的 `asset`/`roles`，不得覆盖对象数量、node count 或 orientation。
- 素材缺失标 `uncertainty`，不自行创造对象或猜测科学含义。

## 3. 内容保留规则（不可篡改）

- 节点数量：每张图节点/对象数与原图一致，不增不减。
- 布局朝向：方位/方向/相对位置保留，不镜像、不旋转、不重排。
- 科学内容：标签、数值、连接关系、图例含义原样保留；只允许统一画法/配色/字体/图标。

## 4. 可审计交付标记与收束

- 独立 `asset_map.json` 使用 `mapping[].stages` 记录对象在每张图中的数量；`style_config` 指向同一份 `style.json`。默认素材与 `#fragment` 必须真实存在，且与 `style.asset_map` 不冲突；`mapping[].exceptions[]` 是可选的逐 stage 素材/角色覆盖，未提供 roles/exceptions 时角色检查不误报。
- 输出 SVG 根元素写 `data-figure-id`、`data-style-id`、`data-orientation`；科学节点使用唯一 `data-node-id`；指定对象使用 `data-object` 和 `data-asset`。标记用于审计，不得借此增删或修改科学元素。
- 每图 `baseline.case_pointer` 指向 case 中的原图规格，或由源 SVG/明确 evidence 提供节点数与朝向；`visual_review` 必须在实际读图后填写，机器不能代替科学和视觉判断。
- 最后运行 `python /skills/weekly-skill/scripts/style.py execute --case /input/case.json --manifest /app/work/delivery.json --output-dir /app/output`。它总是写 `result.json` 与 `contract_audit.json`；失败为 `partial`，不能手工伪装成 success。
- 只复查现有结果用 `audit --case ... --result ... --output-dir ...`。机器范围包括 SVG/PNG 可解析、真实文件与引用、节点/朝向/对象计数、case_id 和 output_contract，不包括自动审美或科学真伪判断。

## 5. 一致性检查表（逐图）

- [ ] 同对象 → 默认同素材；阶段替代有精确 exception（无近似替代）
- [ ] 同对象 → 默认同角色/颜色（hex 逐位一致；角色引用和实际字体值真实）
- [ ] 字体 family + 字号一致
- [ ] 描边宽度/圆角/线型一致
- [ ] 节点数量/布局朝向/连接关系与原图一致
- [ ] 色盲安全 + 灰度可辨
- [ ] SVG 可编辑（文本格式，font-family 与 hex 可检索）

## 6. 色盲安全配色（Okabe-Ito）

| 名称 | HEX | 感知亮度 |
|---|---|---|
| blue | #0072B2 | 0.37 |
| orange | #E69F00 | 0.64 |
| green | #009E73 | 0.48 |
| red | #D55E00 | 0.44 |
| purple | #CC79A7 | 0.56 |

绿(0.48)与红(0.44)在灰度下偏近，同图同用时加形状/线型区分。

## 7. 常见失败（必须避免）

1. 配色写「蓝色/深蓝」等模糊词，无法精确复用。
2. 同一对象在不同图里无显式 stage exception 就用了不同素材/角色/近似色，或 exception 误改科学数量与布局。
3. 字体不统一（family/字号混用）。
4. 改绘时增删节点、镜像旋转、重排布局。
5. 篡改科学内容（标签/数值/连接关系）。
6. 只给「建议用统一配色」的文字，不给实际图稿与配置。
7. 交付 PNG 而无可编辑 SVG。
8. 样式配置不可复用，新图无法沿用。
9. 色盲/灰度不可辨。
10. 素材缺失时擅自创造对象或猜测含义。
11. 只写草稿而漏掉 `execute`，或 result/审计声称成功但 PNG、SVG、素材引用、节点/朝向基线实际不存在。
