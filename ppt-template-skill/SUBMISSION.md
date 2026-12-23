# SUBMISSION

## 好任务

PPT 模板适配的核心是把真实内容写入目标模板的实际版式，并保留 master/layout/theme 继承关系。只粘贴文本、固定使用某个布局索引、拉伸图片或仅检查封面，都不能证明整册适配完成。交付还需真实重开 PPTX，核对源内容、页内几何及 PDF/PNG 渲染产物；长正文、表格/图片交叠和页数检查失效不能被自报 success 掩盖。

## 好作品

**Skill：`academic-ppt-template-fit`**

- 最短主路径是 `inspect` 查真实 layout，写一行最小 mapping（`{"layouts":{"default":"Title and Content"}}`），运行 `execute`，用环境渲染器导出，再原样重跑 `execute`。execute 串接现有 adapt→verify-artifacts→finalize，自动生成含 mapping/source/template/adaptation_report 的 draft；缺少真实导出件时落 honest partial，适配/独立 finalize 接口保持兼容。
- `inspect` 读取目标模板和输出 deck 的 slide→layout→master 关系、placeholder 几何及模板 part hash。
- `adapt` 以目标模板为包基底，从源 deck 或 outline 写入标题、正文、表格、图片和 notes；按真实 layout 名称/partname 映射，缺槽位时在页内版心补 shape 并记录 deviation。标题/正文启用换行与 OOXML normAutofit；可读字号仍要求真实渲染复核，不用字符数启发式误杀合理适配。
- 表格以真实 table shape 重建，核验逐格文本、行列数及归一化位置映射后的目标几何。有表格时所有自动图片与表格共享网格，避免图片槽位与表格交叠；仅对生成页硬查实质表格/图片交叠，不把原 deck 的 intentional overlay 一律误判。
- 图片支持 `contain` 完整保留和 `fill` 等比填满、对称裁切，均返回缩放、偏移、留白或裁切参数。`consistency` 按相同 `layout + role` 分组检查页脚、页码、标题位置和字号。
- `verify-artifacts` 检查 PPTX ZIP/重开、源内容、逐页 slide shape 边界、图片 crop 后纵横比、PDF 实际页数和 PNG 有效数量。显式任务页数与 source/expectations 页数分别核对；PDF 二进制回退排除 stream 内伪页标记；PNG 校验完整 chunk、IHDR/IDAT/IEND 和 CRC。页数匹配不冒充逐像素或视觉一致。
- 只有 finalize 写 `result.json`（execute 也经 finalize），核对 `case_id`、显式状态、可识别契约和真实产物，独立复验显式声明的 PPTX/PDF/PNG、source、adaptation report、template 和预期页数，覆盖内联 verification，并完成两次完整写后重读。adapt 异常经 execute 也会留下失败报告与 partial 原因。

## 好效果

本地实测命令：`python -m unittest discover -s tests -v`。结果为 **33 项，28 项通过，5 项因当前环境未安装 `python-pptx` 而明确跳过**；未安装依赖，未把跳过项写成通过。

标准库测试覆盖：contain/fill 几何、分组一致性、表格提取/重建/逐格与几何核验、生成页表格/图片交叠及 12700 EMU 容差、普通原 deck 不误用交叠硬门、显式页数不被 expectations 覆盖、PDF 页对象与 stream 排除、有效 PNG 及 CRC 损坏/截断拒绝、execute 自动 evidence 与 finalize 成功路径、adapt 异常仍落 partial、缺产物/假 PPTX/case_id 不符等失败收束，以及 finalize 两次重读。测试替身只隔离外部 adapt/verify 的编排逻辑；假 PPTX 测试使用真实 ZIP/重开失败路径。

5 项条件集成测试保留真实 python-pptx 路径，覆盖表格/长正文/图片/备注 adapt、正文 word wrap 与 normAutofit、shape 越界、图片 stretch 与 fill crop、真实 PPTX finalize 重开和结果重读；当前环境未执行这些集成项，不声称本地通过。本说明只记录本地验证，不代表平台固定案例成绩。
