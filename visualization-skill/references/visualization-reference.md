# 可视化参考资源

与 `scripts/plot.py` 当前真实 CLI 对齐的稳定规则。实际执行与最后 finalize 命令见 `SKILL.md`。

## 1. 图表选择与基线

| 目的 | 结构 | 推荐 | 不推荐及原因 |
|---|---|---|---|
| 分布 | 单连续 | 直方图/密度/箱线 | 饼图、聚合条图丢分布形状 |
| 比较 | 分类×连续 | 箱线/小提琴/点图；按需误差线 | 饼图角度不可靠 |
| 比较 | 少量组均值 | 柱图（零基线）；可选误差线 | 截断柱图夸大差异 |
| 趋势 | 有序时间 | 折线 | 无序点连线 |
| 相关 | 两连续 | 散点；有依据才拟合 | 自动连线/拟合 |
| 相关 | 多连续 | 散点矩阵/相关热图 | 单图堆叠多系列 |
| 构成 | 占比 | 少量类堆叠条 | 多类饼图 |
| 多变量 | 连续×连续×类 | 分面/分组散点 | 过多编码 |

**零基线只强制用于长度编码的柱/条图。** 散点、折线、箱线、直方图、热图不机械从零开始。位置/长度给关键量，颜色给少量类别；面积和角度不用于编码数值；对数轴必须明确标注。

## 2. 实际绘图数据口径

- 支持 CSV、JSON（行对象/records/等长列）和只读 SQLite；SQLite 多表时必须明确 table 或 SELECT/WITH query。
- 仅对当前图形变量做 complete-case；保存原始快照和实际进入图形的记录，报告源行数与 plotted n。
- 热图是选中数值列的**共同 complete-case Pearson 矩阵**；零方差或 n<2 显示 n/a，不自动检验。
- 柱图聚合均值；其他图不自动聚合、拟合、插补、显著性检验或异常剔除。

## 3. 色盲与灰度

Okabe-Ito 感知亮度（约）：blue 0.370、orange 0.638、green 0.476、red 0.441、purple 0.560、yellow 0.888、gray 0.600。

亮度差 `<0.05` 是颜色单独灰度编码碰撞，例如 green/red。碰撞时必须在真实图形中加冗余编码并写入图例：

- 折线：每组唯一 linestyle，辅以 marker。
- 散点：每组唯一 marker。
- 柱/直方图/箱线：每组唯一 hatch。

`grayscale.distinguishable=false` 或 `grayscale_check=failed_color_only` 时不得同时 `overall=pass`。已实际补充编码写 `overall=redundant_encoding_applied`；没有补充则 finalize 必须 partial。连续热图用 viridis、固定色标与数值注释，不套分类规则。

## 4. 误差线与 95% CI

| 类型 | 计算 | 用途 |
|---|---|---|
| SD | sqrt(Σ(x−mean)²/(n−1)) | 离散程度 |
| SEM | SD/√n | 均值标准误 |
| 均值双侧 95% CI | t(0.975,df=n−1)·SD/√n | 区间估计 |

t 临界值优先 `scipy.stats.t.ppf`；无 SciPy 用正则化不完全 beta 的 t CDF 反函数加二分求根。不能给未知 df 一律用 1.96；计算失败返回 unavailable/null。n<2 不计算。

**误差线和显著性只有实际绘制时才是硬要求。** 未请求时不为散点、直方图等补造。实际画显著性时必须有检验设计、方法、校正和图注；本 CLI 不自动做显著性。

## 5. 真实导出与复核

- PNG + PDF，默认 PNG 300dpi；PDF 使用 `pdf.fonttype=42`。
- 保存实际执行源码、原始数据快照、 plotted complete-case JSON、调用参数和图注。
- 从 PNG IHDR/pHYs 实测 `dims/width_px/height_px/dpi`，并记录 bytes/SHA256；PIL 可用时再 verify。PDF 检查 `%PDF-` 和 EOF。
- 图注写变量、分组、源行数、实际 n、已知单位；未画误差线/显著性就明确未画。单位未知不猜。
- finalize 重读所有声明图，路径/格式/dims/DPI 任一不一致即 partial。
- 同一 case 需要多图时，第二次起显式传 `--append` 并使用不同输出 basename；不传时保持覆盖草稿的默认行为。
- 追加前校验已有成功草稿的 case_id（同值且同 JSON 类型）和全部计划产物路径。case 冲突或路径重复均非零失败，旧草稿不被改写，不能静默去重。
- 每次追加仍真实生成 PNG/PDF、执行源码、原始快照、complete-case 数据、调用参数和图注。`chart_runs` 以图名和序号保留每次选型、编码、标注、图注、数据摘要与可读性；顶层常用字段继续可用，figures/evidence 累积全部实际产物。
- 多图顶层图注按 PNG 图名分段。灰度可读性按“任一失败即整体不得 pass”聚合；每个碰撞图均实际补充冗余编码时才可写 `redundant_encoding_applied`。finalize 校验所有累积图件，不把合法多图当成错误。

## 6. 常见失败

1. CLI 只输出推荐或计划，却没有真实 PNG/PDF。
2. 普通子命令自动覆盖 result.json，或 finalize 不是最后一步。
3. case_id 不匹配、合同必填字段缺失、引用文件不存在仍 success。
4. 计划 dpi 当实测 dpi，声明 dims 与 IHDR 不一致。
5. 任意图都强制零基线，或柱图截断基线。
6. 所有 df 的 95% CI 都用 1.96。
7. 未绘制误差线/显著性却编造定义、p 值或星号。
8. 灰度失败同时 overall pass，或声称加 marker/linestyle 但图中没有。
9. 相关矩阵混用 pairwise 与共同 complete-case 而不标 n。
10. 缺代码、数据快照、图注，无法从图回溯到源数据。
11. 多图反复覆盖同一草稿，只保留最后一张；或追加时混 case、复用路径、静默去重，以及任一图灰度失败却把聚合 overall 写成 pass。
