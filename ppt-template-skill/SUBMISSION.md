# SUBMISSION

## 好任务

PPT 模板适配的核心是把真实内容写入目标模板的实际版式，并保留 master/layout/theme 继承关系。只粘贴文本、固定使用某个布局索引、拉伸图片或仅检查封面，都不能证明整册适配完成。交付还需真实重开 PPTX，并核对 PDF/PNG 渲染产物。

## 好作品

**Skill：`academic-ppt-template-fit`**

- `inspect` 读取目标模板和输出 deck 的 slide→layout→master 关系、placeholder 几何及模板 part hash。
- `adapt` 以目标模板为包基底，从源 deck 或 outline 写入标题、正文、图片和 notes；按真实 layout 名称/partname 映射，缺槽位时在页内版心补 shape 并记录 deviation。
- 图片支持 `contain` 完整保留和 `fill` 等比填满、对称裁切，均返回缩放、偏移、留白或裁切参数。
- `consistency` 按相同 `layout + role` 分组检查页脚、页码、标题位置和字号；空页、缺字段和非法类型会失败。
- `verify-artifacts` 检查 PPTX ZIP/重开、源内容、PDF 实际页数和 PNG 数量；页数匹配不冒充逐像素或视觉一致。
- 只有 `finalize` 写 `result.json`，核对 `case_id`、显式状态、可识别契约和真实产物，并执行完整写后重读；它本身不替代独立的 `verify-artifacts`。

## 好效果

本地回归测试共 16 项：15 项通过，1 项因当前环境未安装 `python-pptx` 而跳过。已验证 contain/fill 几何、分组一致性、真实 PDF/PNG 基础结构、缺字段/缺产物/`case_id` 不符的失败收束，以及 finalize 的两次完整重读。真实 `adapt` 和模板继承集成仍需在具备 `python-pptx` 的运行时执行。

本说明只记录本地验证，不代表平台固定案例成绩。
