# SUBMISSION

## 好任务

一篇论文或一套研究汇报往往含多张科研插图，不同图稿里同类对象画法不同、配色不统一、字体不一致；新增或替换一张图又得重调视觉细节，很难让整套图保持一致。现有 AI 生图的典型失败是：每张图独立生成导致风格漂移、同一对象用了不同素材或近似色、改绘时篡改科学内容或重排布局、只给「建议统一配色」的空话而不交付可复用的配置与图稿。

本作品面向「系列图的素材与风格统一」：把散落的视觉要求固化成一份可复用的样式配置（配色 hex、字体、描边、对象→素材映射、绘制规则），据此逐图生成或改绘系列图，让同对象跨图默认复用素材、语义角色、颜色与尺寸；确有合法阶段变化时以精确 stage exception 表达，并始终保留原科学内容、布局朝向与节点数量。新增或替换图稿时按同一配置继续沿用。典型输入是一组图稿 + 对象说明 + 可用素材 + 参考样式，期望产出是统一后的系列图（可编辑 SVG + PNG 预览）+ 可复用的样式配置与素材对应关系。不处理：创造科学内容、实验设计、统计方法创新；不以「顶刊风格」「去 AI 味」为唯一标准。

## 好作品

**Skill：`figure-series-style-unifier`**

- **入口与分工**：`SKILL.md`（主流程与规则）+ `scripts/style.py`（CLI：init/validate/check/grayscale/audit/execute）+ `scripts/contract.py`（标准库文件与合同审计、一键收束）+ `references/style-reference.md`（配置与审计标记参考）+ `references/consistency-schema.json`（角色、默认映射与逐 stage exception 的 canonical schema）+ `tests/`（文本 SVG fixture 与无安装测试）。
- **关键流程**：读边界 → 提炼 `style.json`（唯一事实来源）→ 建独立 `asset_map.json`（对象→真实素材→stage/数量）→ 逐图生成/改绘 → 导出带审计元数据的可编辑 SVG + PNG → 实际读图填 `visual_review` → `execute` 产出 result.json 与 contract_audit.json。
- **方法学保证**：配色用 hex、字体指定 family+字号、同对象默认素材绑定；`palette.roles`/`font.roles` 提供可复用语义角色，SVG 的 `data-palette-role`/`data-font-role` 与实际 fill/字体值可交叉核验。`mapping[].exceptions[]` 只允许按 stage 覆盖 asset/roles 且必须写理由，不能改对象数量、节点数或朝向。内容保留规则明确（节点数/朝向/连接关系/标签不篡改）。SVG 根元素绑定 figure/style/orientation，唯一 `data-node-id` 与 `data-object`/`data-asset` 让计数和引用可复核；这些标记不改变科学内容。
- **机器硬门**：检查文件存在且非空、SVG XML 与可编辑矢量、PNG chunk/CRC/zlib/scanline、素材文件与 fragment、本地 href、style↔mapping 一致、语义角色引用/实际值与逐 stage 默认或 exception、case 基线节点数/朝向、指定对象/stage 数量、case_id 与 output_contract 必填字段/artifacts。冲突错误定位到 figure/object/occurrence；`execute` 无论成败都落盘，失败返回非零并标 `partial`；`audit` 可独立复查。
- **边界**：脚本不判断科学语义或视觉美感，也不自动把视觉复核置为通过；五项 `visual_review` 必须由 Agent 实际读图后填写。新图/替换图沿用相同 style 与 asset-to-stage mapping。

## 好效果

在本包实际执行 `python -m unittest discover -s tests -v`：**12 项测试全部通过**（纯标准库，无安装）。测试使用包内文本 `figure.svg`/`asset.svg`，并在临时目录生成真实 RGB PNG 二进制（非占位文本）；正式提交包不保存 PNG 或测试产物。

- **正常端到端**：通过真实 CLI `execute` 处理一张含 2 个标记节点、2 次指定素材的图；真实 SVG/PNG、style/mapping、case 基线与 output_contract 全部通过，返回 0，落盘 `status=success`，回填 nodes=2、orientation=horizontal 及 baseline 证据。
- **缺失与合同失败**：删除真实 PNG、错写 case_id、删除 required 字段时，审计同时报 `png_missing`、`case_id_mismatch`、`required_field_missing`、`required_artifact_missing`，不判成功。
- **内容结构证据失败**：把 SVG 改为 vertical 并删去一个节点，同时删除素材文件时，能报节点数不符、朝向不符、case 对象计数不符、素材引用失败及 stage 数量不符。
- **格式失败**：篡改 PNG 的 IHDR 字节会触发 CRC 错误；只含栅格 image、没有矢量/文本元素的 SVG 会被拒绝为不可编辑交付。
- **收束兜底**：manifest 为损坏 JSON 时，`execute` 仍写出正确 case_id 的 partial result 和 contract_audit，并记录失败原因。
- **两图一致性成功**：fig1/fig2 复用同对象默认素材及 primary/label 角色，实际 fill、font-family、font-size 均匹配；同时保持各自 nodes=2/1 与 horizontal/vertical，最终 `status=success`。
- **同 object+stage 冲突失败**：fig1 内 objectA 的两个实例使用不同真实素材与 palette role 时，报 `asset_stage_conflict`、`semantic_role_stage_conflict` 与角色不匹配，结果收束为 `partial`，`status_reason` 含 fig1/objectA 定位。
- **显式 exception 成功**：仅 fig2 使用真实 alternate SVG 与 secondary 角色，并填写 stage/reason 后通过；fig1 默认素材不变，两图对象数量、node count 与 orientation 基线不变。
- **非触发回归**：两图未提供可选 roles/exceptions 时仍通过，不产生 semantic_role 误报。
- **仅 SVG 角色的跨图冲突**：即使 mapping 未给默认 role，fig1=primary、fig2=secondary 且无 exception 也报 `cross_figure_role_conflict`，消息同时定位两图实例。
- **引用和值冲突定位**：未知 palette role、style/mapping 角色冲突、role 对应 fill 不符及 font-size 不符均被检出，字体错误定位到具体 figure/object/occurrence。
- **旧脚本回归**：确认 `check` 不再漏放非 hex 的 `red`，并能发现 nodes=3/source_nodes=2 与 vertical/horizontal 的基线不一致。

**限制**：以上是自备结构/fixture 测试，不是平台生图质量分，也未声称完成真实科研案例的视觉评测。生图模型输出仍须逐图读图复核科学标签、数值、连接、风格与指定对象；素材缺失或参考样式不明确时标 `uncertainty`，不擅自创造对象。
