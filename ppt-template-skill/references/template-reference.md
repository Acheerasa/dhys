# 模板与格式适配参考资源（可复用）

`academic-ppt-template-fit` Skill 的稳定参考：模板套用、版式约束、字体颜色、图表适配、批量一致性、常见失败。

## 1. 模板套用（母版/版式/占位符）

- 读 `slide_masters` → `slide_layouts` → `placeholders`，记录每版式占位符类型/位置/尺寸。
- 按页类型选版式：封面 title、章节 section header、内容 title+content、图表 picture。
- 保留主题字体与主题色，不覆盖母版配色页脚。
- 占位符缺失时选最接近的已映射版式，可在该页版心内补充文本/图片 shape，并在 `deviations`/`change_log` 记录；不得静默丢失内容。
- 每个 slide 记录 layout/master 来源，继承关系可查。
- 表格必须保留 rows/columns/cells 并重建为真实 table shape；源框按源 slide 归一化映射到目标区域，重开后逐格核对文本、行列数和目标几何。不能把表格压平进正文后声称无遗漏。

## 2. 版式约束（版心/溢出/阶梯）

- 内容定位在固定版心，对齐统一。
- 标题/正文启用换行与 OOXML `normAutofit`，避免沿用 `noAutofit` 静默溢出；自动适配不证明可读字号，仍须检查真实渲染，不用字符数启发式误杀合理页面。
- 字号阶梯：标题/小节/正文/注释（如 28/20/16/12），全册一致。
- 多图并排均分，等宽等高，统一间距。

## 3. 字体与颜色

- 中英搭配：中文用中文字体、西文用匹配西文字体，混排统一基线。
- 字号层级全册一致。
- 主题色正文、强调色强调；连续量不用彩虹色。
- 对比度足够，色盲友好 + 灰度可辨，打印不依赖颜色。

## 4. 图表适配

- 等比缩放，不拉伸变形；超版心等比裁切或缩小。
- 缩放后坐标轴/图例/标注可读。
- 图号与正文引用一致，图注与图上标注一致。
- 矢量图可编辑格式、位图 300dpi，混排统一尺寸边框。

## 5. 批量一致性与校验

- 页脚/页码/标题位置/留白/字号层级按 `(layout, role)` 分组统一；同组首页是基线，不要求封面、章节和内容页共用同一基线，也不只修封面前三页。
- 逐页校验继承关系、字体、图号、占位符；shape 边界只检查 slide 自身顶层 shape，不混入 master/layout 装饰。边界容差 12700 EMU，负尺寸或超容差越界必须记 issue。
- 图片可读时比较声明宽高比与 crop 后原生宽高比（相对容差 1%）；适配报告的 contain/fill 记录用于标识有意 crop，疑似拉伸不能被自报字段覆盖。
- 表格与所有自动图片在有表格时共享网格；仅对适配报告描述的生成页硬查超过 12700 EMU 的表格/图片交叠，独立盘点原 deck 时不猜测 intentional overlay。
- 显式任务页数和 source/expectations 页数分别核对。PDF 无解析器的回退只数未压缩页对象字典，排除 stream；PNG 逐 chunk 核对结构、边界与 CRC。
- 导出比对 PDF/PNG 与 pptx 一致性，记录字体替换/图片丢失/备注错位。
- 最短路径使用 `execute`：自动生成含 mapping/source/template/adaptation_report 的 draft，串接 adapt/verify/finalize；渲染前缺导出件会 honest partial，真实渲染后原命令重跑。`result.json` 仍只由 finalize 写入。
- `finalize` 始终要求真实 PPTX，并直接调用 `verify-artifacts` 复验 draft 声明的 PPTX/PDF/PNG、覆盖内联 verification；正常路径先写结果并完整重读比较，一致后才写入 `finalization.reread_verified=true`，再写最终版本并再次完整重读比较。

## 6. 常见失败（必须避免）

1. 论文整段粘进默认模板，母版版式没真正继承。
2. 文本框溢出靠字号压到不可读硬塞。
3. 图表拉伸变形。
4. 图号与正文引用错位。
5. 只修封面和前三页，其余还是旧模板。
6. 导出 PDF 字体替换、图片丢失。
7. 覆盖母版配色页脚，无法套用统一版式。
8. 中英字体混排基线不统一。
9. 多图并排不等宽，间距不统一。
10. 无继承记录与偏差记录，无法复跑核对。
11. 表格只留压平文本、shape 严重越界或图片拉伸未记 issue。
12. 用 fake PPTX 字节或 draft 自报 verification 绕过 finalize 独立复验。
