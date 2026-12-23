# SUBMISSION

## 好任务

科研可视化需要交付真实图件，而非仅给绘图建议。图型必须与变量结构和分析目的匹配；柱图的长度编码需要零基线，散点、折线、箱线和热图则不应机械设零。误差线、显著性、图注、灰度辨识、PNG 尺寸/DPI 和 PDF 可读性都必须由实际产物支持。

## 好作品

**Skill：`scientific-data-visualization`**

- 默认 `execute --case ... --data ... --type ... --out ... --draft ... --output ...` 一键完成单图和 finalize，减少漏写 result.json；`chart` 保留推荐与分步绘图入口。
- 实际读取 CSV/JSON/只读 SQLite；绘图失败或最终校验失败会保留带原因的 partial 结果，不以文字建议冒充图件。
- 已实现 histogram、boxplot、bar、line、scatter、heatmap；保存原始数据快照、实际 complete-case 绘图数据、执行源码副本、调用参数和图注。
- 柱图可按请求绘制 SD/SEM/95% CI，95% CI 使用实际自由度的 t 临界值；不自动为散点或直方图补造误差线和显著性。
- 分类系列使用 Okabe-Ito，并在灰度颜色碰撞时实际增加 marker、linestyle 或 hatch；热图采用连续色标，不套分类规则。
- PNG/PDF 均重读检查，记录实测像素、DPI、字节数和 SHA256；finalize 核对契约、全部声明产物的存在性与已声明 hash/bytes、图形声明和灰度状态，写后重读 result.json。
- Matplotlib 或输入数据不可用时不以纯文本建议冒充完成；无法出图须保留 `partial` 和具体原因。

## 好效果

本地 7 项回归测试全部通过（`python -m unittest discover -s tests -v`，Ran 7 tests，OK）。测试对真实 CSV、JSON、SQLite 分别执行六类图，共 18 组 PNG/PDF 与 finalize；逐组回读图像、图注、原始/绘图数据快照、代码、调用参数、300dpi、像素尺寸和 SHA256。另实测柱图零基线而非散点零基线、灰度碰撞后的冗余编码、一键 execute 成功/失败均生成最终 JSON，以及 case_id 不符、缺产物、灰度矛盾和快照篡改后的 partial 收束；还核对实际自由度的 t 临界值。

本说明只记录本地验证，不代表平台固定案例成绩。
