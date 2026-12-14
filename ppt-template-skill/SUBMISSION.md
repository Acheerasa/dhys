# SUBMISSION

## 好任务

PPT 模板适配的核心是把真实内容写入目标模板的实际版式，并保留 master/layout/theme 继承关系。只粘贴文本、固定使用某个布局索引、拉伸图片或仅检查封面，都不能证明整册适配完成。交付还需真实重开 PPTX，并核对 PDF/PNG 渲染产物。

## 好作品

**Skill：`academic-ppt-template-fit`**

- `inspect` 读取目标模板和输出 deck 的 slide→layout→master 关系、placeholder 几何及模板 part hash。
- `adapt` 以目标模板为包基底，从源 deck 或 outline 写入标题、正文、表格、图片和 notes；按真实 layout 名称/partname 映射，缺槽位时在页内版心补 shape 并记录 deviation。表格以真实 table shape 重建，核验逐格文本、行列数及归一化位置映射后的目标几何，失败不会静默降级为正文。
- 图片支持 `contain` 完整保留和 `fill` 等比填满、对称裁切，均返回缩放、偏移、留白或裁切参数。
- `consistency` 按相同 `layout + role` 分组检查页脚、页码、标题位置和字号；空页、缺字段和非法类型会失败。
- `verify-artifacts` 检查 PPTX ZIP/重开、源内容、逐页 slide shape 边界、图片 crop 后纵横比、PDF 实际页数和 PNG 数量；边界容差 12700 EMU、图片宽高比相对容差 1%，不枚举母版装饰，页数匹配不冒充逐像素或视觉一致。
- 只有 `finalize` 写 `result.json`，核对 `case_id`、显式状态、可识别契约和真实产物，并执行完整写后重读；真实 PPTX 始终必需，finalize 直接复用 `verify-artifacts` 独立核验 draft 显式声明的 PPTX/PDF/PNG、source、adaptation report、template 和预期页数，覆盖内联 verification 并记录证据范围；不猜测路径或把 `verification.path` 当 expectations，声明的内容核验文件缺失会 partial。

## 好效果

本地回归测试共 26 项：21 项通过，5 项因当前环境未安装 `python-pptx` 而明确跳过。标准库测试已验证 contain/fill 几何、分组一致性、真实 PDF/PNG 基础结构、表格提取→重建→逐格/行列/位置核验及错误单元格失败、slide shape 超容差越界失败、缺字段/缺产物/`case_id` 不符的失败收束、有效最小 OOXML PPTX fixture、fake PPTX 强制 partial、声明 PDF/PNG 及 source/expectations/template/expected_slides 传入独立复验、顶层与 `report.adaptation_report` 声明、声明 source/expectations 缺失时独立 verify 与 finalize 均 partial，以及 finalize 的两次完整重读；成功路径的测试替身只隔离 finalize 状态逻辑，没有用于 fake PPTX。另提供 5 项条件集成测试，覆盖真实表格/长正文/图片/备注的 adapt、slide shape 越界失败且不计母版装饰、图片 stretch 与 fill crop 区分、真实 PPTX finalize 重开及结果重读；这些集成项仍需在具备 `python-pptx` 的运行时执行，未声称本地已通过。

本说明只记录本地验证，不代表平台固定案例成绩。
