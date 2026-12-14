---
name: statistical-analysis
description: >-
  对科研数据做规范、可复核的统计分析与结果解读：先读数据字典与字段口径，
  处理缺失/异常/重复记录，再做描述统计、正态性与方差齐性等假设检验，据此选择
  匹配研究设计的推断方法（t/Welch/Mann-Whitney/ANOVA/Kruskal-Wallis/卡方等），
  给出效应量、置信区间与多重比较校正，最后把结论翻译成区分统计显著与实际意义的
  解读。当任务需要描述统计、假设检验、组间比较、效应量、置信区间、统计图表或
  运行平台给定的统计分析案例时使用。
---

# 统计分析与结果解读（statistical-analysis）

把一份科研数据变成**数字正确、方法匹配、可复核、可写进报告**的统计结论。本 Skill 围绕五个目标工作：

- **描述统计**：正确给出样本量、中心位置（均值/中位数）、离散程度（SD/IQR）、分位数与分布形态（偏度/峰度/正态性），并说明每个统计量的**口径与单位**。
- **推断统计**：先做正态性、方差齐性等**假设检验**，再根据数据分布、样本量和设计结构（配对/独立、两组/多组）选择检验方法；处理多重比较与配对结构，避免方法误用。
- **效应量**：给出与设计匹配的效应量（均值差的标准化效应量、方差分析的解释比例、分类数据的关联强度），说明口径、方向与置信区间。
- **置信区间**：为关键估计给出区间并说明含义；保证区间与检验结论、样本量和不确定性水平一致；不把区间误读为个体取值范围。
- **结果解释**：把统计结论翻译成科研人员能判断的表述；区分统计显著与实际意义；标注不适用条件、剩余不确定性和需要人工确认的环节。

判断做没做对，看三件事：**统计量数值是否对**、**检验方法是否与分布/样本/设计匹配**、**他人能否用同一数据同一代码复跑出同一组数字**。

## 运行时工具优先（主路径，必读）

优先运行 `scripts/stats.py`。有 SciPy 时用 SciPy 做 Shapiro-Wilk、Levene 与相应检验；无 SciPy 时，t/F/卡方尾概率用不完全 beta 与上尾 regularized gamma Q 计算，**不用双侧正态近似冒充卡方 p 值**。Shapiro/Levene 不可用时状态为 `unavailable`，不会据此宣称非正态并自动切换非参数检验。

诊断子命令只向 stdout 或显式 `/app/work` 文件写中间结果，**不会自动创建或覆盖 `/app/output/result.json`**；输入错误、计算不可用或校验失败时 CLI 非零。最终只能由以下命令写 `result.json`：

```bash
python scripts/stats.py finalize --case /input/case.json --draft /app/work/result_draft.json --output /app/output/result.json
```

`finalize` 严格复制 `case_id`，草稿必须显式提供合法 `status`：`success`/`partial`/`unable_to_judge`/`refused`；缺失或非法时写 `partial` 与具体 `status_reason`，绝不默认成功。它检查可识别契约中的必填顶层字段、空值及显式必需产物；`uncertainty`/`unreported`/`conflicts`/`change_log`/`warnings`/`limitations` 等诊断字段可用 `[]` 或 `{}` 明确表示无发现，其他核心结果字段仍不得为 `null`、空串、空数组或空对象。其他校验问题写 `partial` 与 `status_reason`，未知形态写 `unmapped`/`uncertainty`，写后重读核验。可识别字段声明为字符串数组，或对象的 `required`/`required_fields`/`fields`（也支持 JSON Schema `properties`）；必需产物用 `required_artifacts`/`artifacts` 路径数组显式声明，相对路径以最终 `result.json` 所在目录解析。其他形态不猜测。

## 何时使用

- 任务要求描述统计、假设检验、组间比较、效应量、置信区间、统计图表或结果解读。
- 输入中有 `/input/case.json`、`/input/task.md`，材料给出数据表、SQLite 数据库或数据字典。

## 输入约定（Harbor runtime）

- `/input/case.json`：案例标识（`case_id`）、材料路径、任务要求与 `output_contract`。
- `/input/task.md`：任务说明。
- 材料（以实际路径为准，不要假设文件名）通常包含：数据表（CSV/JSON）或 **SQLite 数据库**、数据字典（字段名 → 语义、类型、单位、分类水平）。
- 工作目录 `/app/work`，最终产物写入 `/app/output/`。

**先读 `case.json`、`task.md`、数据字典，再动数据。** 实际输入文件与字典是唯一事实依据；不依据错误的领域标签补造数据。

## 核心流程（按序执行，可回退重跑）

1. **读边界与语义**：读 `case.json`/`task.md`，确定数据路径、字典路径、`output_contract`。**先读字典**：逐字段记录名称、语义、类型（数值/分类/日期）、单位、分类水平、缺失哨兵。
2. **读数据**：SQLite 用 `sqlite3` 查询（`scripts/stats.py read-db`），CSV/JSON 用 `scripts/stats.py read-table`；记录来源、版本、行数列数、字段类型（数值被存成文本是常见故障，先修）。
3. **原样快照**：原始数据复制到 `/app/work/raw_snapshot/`，任何处理只作用于副本，不覆盖原文件。
4. **数据准备（不静默）**：
   - 缺失值：按字典区分哨兵（空/-999/NA/<LOD/未检出），只**标注**，不均值填充、不整行删除；整行删除必须在报告写明"删了几行、按什么规则"。
   - 异常值：物理上下限 + 分布诊断标注；不静默剔除，剔除要写理由与影响。
   - 重复记录：主键 + 近似归一去重，保留依据写明。
   - 字段口径：数值/文本类型修复、单位换算留映射。
5. **描述统计**：`scripts/stats.py describe` 输出 n、缺失数、均值/中位数、SD/IQR、min/max、四分位数、偏度、峰度；每个统计量标口径（如"均值，含/不含缺失，单位"）。
6. **假设检验（选方法前必做）**：连续结局的每组做 **Shapiro-Wilk 正态性**（3≤n≤5000）；方差齐性用 **Levene**；状态只能是 `supports`/`rejects`/`unavailable`，并记录 p。`unavailable` 不等于拒绝正态。
7. **选方法与推断**：按「检验方法选择表」选；算出统计量、自由度、p 值、方向。相关分析必须按原始行做 x/y **联合 complete-case**，记录排除行，不能分别删缺失后截断。配对比较必须提供并校验 `pair_id`。
8. **效应量与置信区间**：按设计算 Cohen's d / Hedges' g / η² / Cramér's V，给 CI 与大小判定；CI 必须对应所报效应量。
9. **多重比较校正**：多组两两比较用 Tukey HSD（方差分析后）或 Holm/Bonferroni；写清校正方法与校正后 p。可执行 `python scripts/stats.py posthoc /app/work/data.json --outcome y --group group --method holm -o /app/work/posthoc.json`；`--method tukey` 仅在 SciPy/statsmodels 可用时给结果，否则明确 `unavailable`。
10. **结果解释与图表**：把结论翻译成科研表述；按数据选图（连续-连续散点、分组-连续箱线/小提琴、分类-分类堆叠条形）；图与统计数字一致。
11. **草稿与最终落盘**：先写 `/app/work/result_draft.json`，再执行上面的精确 `finalize` 命令；这是唯一写 `/app/output/result.json` 的步骤。

## 检验方法选择表（选错即失分，务必照此）

| 设计 | 结局类型 | 条件 | 用哪个 |
|---|---|---|---|
| 两组独立 | 连续 | 正态 + 方差齐 | 两样本 Student's t |
| 两组独立 | 连续 | 正态 + 方差不齐 | Welch's t |
| 两组独立 | 连续 | 非正态 | Mann-Whitney U |
| 两组配对 | 连续 | 差正态 | 配对 t |
| 两组配对 | 连续 | 差非正态 | Wilcoxon 符号秩 |
| 三组及以上独立 | 连续 | 正态 + 方差齐 | 单因素 ANOVA（报告 df1/df2） |
| 三组及以上独立 | 连续 | 正态 + 方差不齐 | Welch ANOVA（报告 df1/df2） |
| 三组及以上独立 | 连续 | 非正态 | Kruskal-Wallis |
| 三组及以上重复测量 | 连续 | 正态/球形 | 重复测量 ANOVA（球形不成立用校正） |
| 三组及以上重复测量 | 连续 | 非正态 | Friedman |
| 两分类 | 分类 | 期望频数 ≥5 | Pearson 卡方 |
| 两分类 | 分类 | 期望频数 <5 | Fisher 精确检验 |
| 相关性 | 连续-连续 | 正态 | Pearson r |
| 相关性 | 连续-连续/序数 | 非正态 | Spearman ρ |

**禁止**：三组数据塞进两样本 t 检验；非正态小样本套参数方法；多重比较不校正；只报 p 值不报效应量与 CI；把 `unavailable` 当作“已证明非正态”。方差齐性不可用但各组正态性支持时，采用不假定等方差的 Welch 方法并注明；正态性不可用时自动推断状态也为 `unavailable`，CLI 非零。

配对命令必须写 `--pair-id`，例如 `python scripts/stats.py compare /app/work/data.json --outcome y --group time --paired --pair-id subject_id -o /app/work/paired.json`。每个 `pair_id` 必须在两组各出现一次；重复、缺组、缺 `pair_id` 都报错，不能按筛选后的数组 `zip`。

## 效应量与置信区间（必须给，判定阈值）

- **独立两组均值差**：Cohen's d = (m1−m2)/s_pooled；|d|：0.2 小 / 0.5 中 / 0.8 大；小样本用 Hedges' g（去偏）。脚本主报 Hedges' g，其 CI 也是 **g 的正态近似区间** `g ± z·sqrt((n1+n2)/(n1·n2)+g²/(2(n1+n2)))`，不是非中心 t 区间；不得把 d 的 CI 错配给 g。
- **配对**：Cohen's dz = mean(diff)/SD(diff)。
- **ANOVA**：η² = SS_between/SS_total（0.01 小 / 0.06 中 / 0.14 大），更推荐 ω²（去偏）。
- **分类关联**：行类别和列类别分别取各自观测值，列联表可为 r×c 非方阵。Cramér's V 始终由未作 Yates 校正的 Pearson χ² 计算：sqrt(χ²/(n·min(r−1,c−1)))；即使主报 Fisher，也绝不拿 odds ratio 代入。V=0 标 negligible，不标 large。
- **置信区间**：均值 CI = mean ± t_{1−α/2,df}·SE，t 临界值由实际自由度的逆 CDF 求取，不用最近自由度查表或在大样本直接换成 1.96；关键估计都配区间，并说明"区间是估计的不确定范围，不是个体取值范围"。

## 结果解释（区分统计显著与实际意义）

- p < α：说"在 α 水平下拒绝原假设、数据提供了组间差异的证据"，**不说"证明有效/证明相等"**。
- 同时报告效应量大小 + CI：p 小但 d 很小 → 统计显著但实际意义小，照实说。
- 假设检验的结论要写明：正态性/方差齐性是否满足、若不满足改用了什么方法、多重比较是否校正。
- 剩余不确定性、样本量不足、组内方差为零、字段口径不明等，进 `uncertainty` 或 `manual_review`。

## 输出契约（result.json）

字段名以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "data_summary": {"source": "...", "n_rows": 150, "n_cols": 5, "field_types": {"sepal_length": "numeric", "species": "categorical"}},
  "data_preparation": {"missing": [...], "outliers": [...], "duplicates_removed": 0, "rows_removed": 0, "change_log": [...]},
  "descriptive_stats": {"sepal_length": {"n": 150, "missing": 0, "mean": 5.84, "sd": 0.83, "median": 5.80, "q1": 5.1, "q3": 6.4, "min": 4.3, "max": 7.9, "unit": "cm", "note": "口径说明"}},
  "assumption_checks": {"normality": {"method": "Shapiro-Wilk", "group": "...", "W": 0.976, "p": 0.12, "conclusion": "不拒绝正态"}, "variance_homogeneity": {"method": "Levene", "stat": 1.2, "p": 0.28, "conclusion": "方差齐"}},
  "inference": {"test": "Welch's t", "statistic": 1.96, "df": 98.3, "p": 0.05, "direction": "A > B", "groups_compared": ["A", "B"]},
  "effect_size": {"type": "Cohen's d", "value": 0.42, "ci": [0.02, 0.82], "magnitude": "medium"},
  "confidence_intervals": [{"estimate": "mean A - mean B", "value": 0.35, "ci": [0.01, 0.69], "level": 0.95, "interpretation": "..."}],
  "multiple_comparison": {"method": "Tukey HSD", "adjusted_p": [...]},
  "interpretation": {"conclusion": "科研表述", "significance": "statistically significant", "practical_importance": "medium", "caveats": [...]},
  "charts": [{"type": "boxplot", "variables": ["species", "sepal_length"], "reason": "分组连续变量比较"}],
  "evidence": [{"item": "统计量", "source": "代码 stats.py describe", "value": "..."}],
  "uncertainty": [...], "unreported": [...], "conflicts": [...],
  "change_log": [...]
}
```

- **每个数字都能由代码复算**：统计量、p 值、效应量、CI 的来源写进 `evidence`，随机种子/版本记录在 `change_log`。
- **不做样本量估算、不写论文**（超出本课题，不重复计入）；材料缺失/无法判断/运行失败分别说明。
- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 异常处理

| 情况 | 识别 | 处置 |
|---|---|---|
| 数值存成文本 | 读入后字段类型为 str | 先解析数值，失败标 `parse_error`，不猜值 |
| 缺失/异常/重复 | 哨兵/物理边界/主键重复 | 只标注或写明删除依据，不静默 |
| 组内方差为 0 | SD=0 | 不做参数检验，标 `degenerate`，说明 |
| 样本量不足 | 组内 n 太小 | 用精确/非参数方法，标 `uncertainty` |
| 正态性不满足 | Shapiro-Wilk p<0.05 | 改非参数或对数变换，写清 |
| 方差齐不满足 | Levene p<0.05 | 用 Welch 校正，写清 |
| 多重比较 | 多组两两比较 | Tukey HSD / Holm / Bonferroni，写清 |
| 数据库连接失败/表缺失 | sqlite3 报错 | `status=unable_to_judge`，说明缺什么，不猜 |
| 字段单位不明 | 字典无单位 | 标 `uncertainty`，不擅自换算 |
| 脚本失败 | stats.py 报错 | 跳过脚本，用推理完成，标 `uncertainty` |

## 输出前硬门（写完 result.json 必查，缺一即 partial）

1. **逐字段核验**：`output_contract` 必填顶层字段不得缺失；`uncertainty`/`unreported`/`conflicts`/`change_log`/`warnings`/`limitations` 等诊断字段可用 `[]` 或 `{}` 表示无发现，其他核心结果字段不得为 `null`、空串、空数组或空对象。无法提供时由 `finalize` 写 `partial` 与原因，不能用占位符冒充成功。
2. **假设先行**：连续结局的组间比较前，已做并记录正态性 + 方差齐性检验。
3. **方法匹配**：检验方法与分布、组数、配对/独立、方差齐性匹配（见选择表）。
4. **效应量 + CI**：关键结论有效应量、大小判定、置信区间，不止 p 值。
5. **多重比较校正**：多组两两比较已校正并写明方法。
6. **口径与证据**：每个统计量有单位/口径说明，能由代码复算。
7. **诚实解释**：区分统计显著与实际意义；缺失/异常/重复/失败不静默。
8. **脚本失败不阻塞**：脚本不可用时用推理完成，绝不空输出。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、数据字典，用的是真实数据路径。
- [ ] 缺失/异常/重复已识别并记录，无静默删除或插补。
- [ ] 描述统计含 n、中心、离散、分位数、形态，标口径与单位。
- [ ] 正态性、方差齐性假设已检验并记录 p 值。
- [ ] 检验方法与设计匹配；三组没用 t 检验；非正态小样本没套参数法。
- [ ] 效应量、置信区间、多重比较校正齐全。
- [ ] 结论区分统计显著与实际意义，不确定性与人工确认项写明。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
