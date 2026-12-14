# SUBMISSION

## 好任务

科研可视化需要交付真实图件，而非仅给绘图建议。图型必须与变量结构和分析目的匹配；柱图的长度编码需要零基线，散点、折线、箱线和热图则不应机械设零。误差线、显著性、图注、灰度辨识、PNG 尺寸/DPI 和 PDF 可读性都必须由实际产物支持。

## 好作品

**Skill：`scientific-data-visualization`**

- `chart --purpose ... --structure ...` 只推荐图型；`chart --data ... --type ... --out ...` 实际读取 CSV/JSON/只读 SQLite 并绘图。
- 已实现 histogram、boxplot、bar、line、scatter、heatmap；保存原始数据快照、实际 complete-case 绘图数据、执行源码副本、调用参数和图注。
- 柱图可按请求绘制 SD/SEM/95% CI，95% CI 使用实际自由度的 t 临界值；不自动为散点或直方图补造误差线和显著性。
- 分类系列使用 Okabe-Ito，并在灰度颜色碰撞时实际增加 marker、linestyle 或 hatch；热图采用连续色标，不套分类规则。
- PNG/PDF 均重读检查，记录实测像素、DPI、字节数和 SHA256；只有最后的 `finalize` 写 `result.json`，并核对契约、产物、图形声明和灰度状态。
- 新增显式 `chart --append`：同 case 多图累积 figures/evidence，并以 `chart_runs` 分别保存每次选型、编码、标注、图注、数据摘要和可读性；默认仍覆盖。跨 case 或重复路径在出图前失败且不改旧草稿，多段图注带图名，灰度任一失败不会聚合成 pass，finalize 可校验合法累积结构。
- Matplotlib 或输入数据不可用时不以纯文本建议冒充完成；无法出图须保留 `partial` 和具体原因。

## 好效果

本地 9 项回归测试全部通过（`python -m unittest discover -s tests -v`，Ran 9 tests，OK）。测试实际生成并回读六类图形的 PNG/PDF，覆盖 CSV 与 SQLite、300dpi 和像素尺寸、代码/数据/图注落盘、t 临界值，以及 `case_id` 不符、缺产物和灰度状态矛盾时的失败收束；新增同 case 两次不同图追加后四份 PNG/PDF 图件与两套代码/快照均保留且 finalize 成功、跨 case/重复路径追加非零且旧草稿不变、默认覆盖行为不变。

本说明只记录本地验证，不代表平台固定案例成绩。
