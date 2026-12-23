---
name: statistical-analysis
description: >-
  对科研数据做规范、可复核的统计分析与结果解读：先读数据字典和字段单位，审计缺失、
  异常与重复记录，按独立/配对设计和统计假设选择检验，交付描述统计、效应量、CI、
  多重比较、真实图表、SQLite 查询与来源证据，并生成符合 output_contract 的 result.json。
  适用于 CSV/JSON/SQLite 的描述统计、组间比较、相关/分类分析、统计图表和科研统计案例。
---

# 统计分析与结果解读

目标不是多算几种检验，而是让每个结论都能回答：**数据从哪里来、哪些行进入计算、为什么选这个方法、差异多大且多不确定、最终文件是否真的落盘。**

## 启动与收束硬要求

1. 先读 `/input/case.json`、`/input/task.md`、实际数据字典和材料清单。字段语义、类型、单位、分类水平、缺失哨兵与主键只能以真实材料为依据；不能根据 Concrete/Iris/Wine 等名称补造答案。
2. 在 `/app/work` 保留原始文件快照或规范化快照、来源 SHA-256、查询 SQL、中间 JSON 和命令；最终可编辑结果及图表放 `/app/output`。
3. **不能只运行 describe/compare 就结束。** 这些诊断命令不会生成最终 `result.json`。
4. 最稳妥的主路径是一键 `execute`（等价于 `run` 后立刻 `finalize`）。若必须分步，最后一条分析命令之后仍要显式执行 `finalize`。
5. `finalize` 返回 0 表示 success；返回 2 表示已写出 partial 结果，必须读 `status_reason`；返回 1 表示写入/读取等失败。返回 2 不等于没有结果。

## 一键主路径

Harbor 中 Skill 安装在 `/skills/weekly-skill`，工作目录是 `/app/work`，所以不要依赖相对脚本路径：

```bash
STATS=/skills/weekly-skill/scripts/stats.py
```

本地检出仓库测试时可等价使用 `scripts/stats.py`。以下命令均使用上面的 `$STATS`：

```bash
python "$STATS" execute /实际路径/data.csv \
  --outcome 实际结局列 --group 实际分组列 \
  --draft /app/work/result_draft.json \
  --case /input/case.json --output /app/output/result.json
```

- SQLite 将第一个参数换成实际 `.db/.sqlite/.sqlite3`，并加 `--table 实际表名`，或加 `--query '实际 SELECT ...'`；二者互斥。多表数据库不能靠默认猜表。
- 配对设计加 `--paired --pair-id 实际配对ID列`。没有可靠配对身份时不得把独立数据或行顺序当作配对。
- 相关分析用 `--x 列1 --y 列2`，默认 `--correlation-method auto`；也可显式 `pearson|spearman`。
- 多组时默认 `--posthoc auto`：标准 ANOVA 后尝试 Tukey，Welch ANOVA 后用 Welch+Holm，Kruskal–Wallis 后用 Mann–Whitney+Holm。主检验不可用则只记录 unavailable，**不产生任何 posthoc p 值**。
- 有比较/相关任务时默认生成真实 `chart.png`；execute 默认放最终输出目录。可用 `--chart /app/output/含义明确.png` 指定路径；仅确无图表要求时用 `--no-chart`。
- 可重复执行同一命令。新运行会重算状态，不保留上次 partial 状态或同路径旧图表记录；运行失败会清除本次草稿中可能误导的旧计算字段，再诚实 finalize 为 partial。
- 自动生成的草稿仍需对照 `output_contract` 检查。题目另要求的数据库字段、业务解释、人工单位映射等必须补齐；不可用占位符冒充完成。

### 最小输入与示意输出

以下仅是最小接口示例，**不是正式案例结果**。`tiny.csv`：

```csv
x,y
1,2
2,4
3,5
4,8
```

```bash
python "$STATS" execute tiny.csv --x x --y y \
  --correlation-method pearson --draft work/draft.json \
  --case case.json --output output/result.json
```

示意输出节选（字段会随实际契约与版本增加）：

```json
{
  "case_id": "demo",
  "status": "success",
  "data_summary": {"source": "tiny.csv", "n_rows": 4, "n_cols": 2},
  "inference": {
    "method": "pearson", "n": 4, "n_excluded": 0,
    "missing_policy": "joint complete-case by original row",
    "r": 0.981156, "p": 0.018844
  },
  "effect_size": {
    "type": "Pearson r", "value": 0.981156,
    "ci": [0.351904, 0.999623], "ci_method": "Fisher z normal approximation"
  },
  "charts": [{"status": "success", "type": "scatterplot", "path": "output/chart.png"}]
}
```

示意图表记录代表真实文件；实际记录还含 `bytes`、`sha256`、选择理由和 matplotlib 版本，finalize 会重新读取并校验文件，而不是只接受一段“建议画散点图”的文字。

## 分步兼容路径

已有流程不必改写为 execute：

```bash
# CSV/JSON；SQLite 用 read-db --table 或 --query
python "$STATS" read-table /实际路径/data.csv -o /app/work/data.json
python "$STATS" describe /app/work/data.json -o /app/work/describe.json
python "$STATS" compare /app/work/data.json \
  --outcome y --group group -o /app/work/compare.json

# 多组才需要；显式传入主结果。省略 --main-result 时会先内部重跑主检验。
python "$STATS" posthoc /app/work/data.json --outcome y --group group \
  --main-result /app/work/compare.json --method holm -o /app/work/posthoc.json

# 真正交付图表及其元数据
python "$STATS" chart /app/work/data.json --outcome y --group group \
  --output /app/output/y_by_group.png -o /app/work/chart.json

# 汇总草稿后必须收束
python "$STATS" finalize --case /input/case.json \
  --draft /app/work/result_draft.json --output /app/output/result.json
```

`run` 与 `execute` 使用相同参数和分析逻辑，但 run 不需要 `--case/--output`，只写草稿和 `/app/work/run_input_snapshot.json`，绝不写最终 result：

```bash
python "$STATS" run data.csv --outcome y --group group \
  --draft /app/work/result_draft.json
# 人工补充题目特有字段、单位与解释后，再执行上面的 finalize。
```

## 数据质量与来源口径

### 缺失、异常、重复

- `describe`/`run` 输出每列原始 n、有限数值 n、缺失数/率、不可解析或非有限数，以及均值、SD、中位数、Q1/Q3、IQR、min/max、偏度、峰度。SD 用 n−1，分位数用 type-7；偏度/峰度分别采用 SciPy bias=False 等价的样本校正值和 fisher=True 的超额峰度，输出中注明口径。
- 联合分析按**原始行**排除：比较要求 outcome+group 同行完整；相关要求 x+y 同行完整；分类要求两个分类字段同行完整。排除行/配对和 n_excluded 必须入报告，不能分别删缺失后截断 zip。
- 1.5×IQR 之外只标为 `outlier_candidates`，不是自动错误，更不自动删除。物理边界和领域规则优先。
- 完全相同的行只标为 `exact_duplicate_candidate_groups`。重复测量可能是合法观测，必须按字典主键/实验设计决定；默认 `duplicates_removed=0`、`rows_removed=0`。
- 缺失哨兵必须来自字典；不把 0、9999、-999 全局当缺失，不把缺失填成 0 或均值。

### SQLite/CSV 证据

`read-db` 开启 SQLite query-only，安全引用表名，记录：实际/解析后来源路径、SHA-256、可用表、所选表、原 query、实际执行 SQL、行列数、SQLite 版本、每列 declared type、observed storage classes、推断类型和缺失/数值计数。查询重复列名会报错，应显式 SQL alias；查询无表格结果、连接失败或表不存在不得猜数据。

CSV 记录编码、分隔符、 malformed rows、空行跳过数和同样的来源/字段元数据。数值存成文本会显示 storage/inferred 差异。**数据库和文件本身通常不提供科研单位**；`unit_status` 会标 unknown，必须回到数据字典补单位和来源，不能猜 μg/mg、cm/mm。

需要把字典口径送入一键流程时，先 `read-table ... -o /app/work/data.json`，再在副本的 `meta.fields.<列名>` 填入真实的 `unit`、`declared_type`/语义和字典来源，再以该 JSON 作为 execute 输入；不要改原始 CSV/DB。脚本会保留已有 fields/unit，并在描述统计标 `unit_status=reported`。

## 假设与设计驱动的方法选择

SciPy 可用时做 Shapiro–Wilk（每组或配对差值，3≤n≤5000）和 Levene(center=median)。状态只有 `supports/rejects/unavailable`；unavailable 不等于非正态，也不能触发非参数 p 值。方差齐性 unavailable 而正态性支持时，用不假定等方差的 Welch 并注明。

| 真实设计 | 条件 | 主方法 |
|---|---|---|
| 两组独立连续 | 两组正态筛查未拒绝 + 方差齐 | Student t |
| 两组独立连续 | 正态 + 方差不齐/齐性不可用 | Welch t |
| 两组独立连续 | 至少一组拒绝正态 | Mann–Whitney U |
| 两组配对连续 | **配对差值**正态 | paired t |
| 两组配对连续 | **配对差值**拒绝正态 | Wilcoxon signed-rank |
| ≥3 组独立连续 | 正态 + 方差齐 | one-way ANOVA，df1/df2 |
| ≥3 组独立连续 | 正态 + 方差不齐/齐性不可用 | Welch ANOVA，df1/df2 |
| ≥3 组独立连续 | 至少一组拒绝正态 | Kruskal–Wallis |
| 分类×分类 | 期望频数充分 | Pearson χ²；2×2 稀疏可 Fisher |
| 连续相关 auto | 两边际正态筛查未拒绝，并看散点 | Pearson r |
| 连续/序数相关 auto | 至少一边际拒绝正态 | Spearman ρ |

边际 Shapiro 不能证明双变量正态，Pearson 仍需散点图检查线性、异常点和影响点。三组重复测量/Friedman/重复测量 ANOVA 当前脚本不自动实现，不能把重复测量拆成独立组；需要额外设计与方法时标 manual_review，而不是硬套。

配对每个 pair_id 必须在两条件各出现一次；重复 pair_id/group、缺组、缺 pair_id 都报错。仅完整配对进入检验，排除配对及 source rows 可追溯。

## 效应量、CI 与主/事后检验口径

| 主方法 | 主效应量与方向 | CI |
|---|---|---|
| Student/Welch t | Hedges' g（同时保留 Cohen's d）；另报 A−B 均值差 | g 的正态近似；均值差用实际 df 的 t 逆 CDF |
| Mann–Whitney | **rank-biserial = 2×U1/(n1×n2)−1**，正值表示 A 倾向大于 B；不得主报 Hedges g | 组内重抽样 percentile bootstrap |
| paired t | Cohen's dz = mean(diff)/SD(diff) | dz 正态近似；均值差 t CI |
| Wilcoxon | matched-pairs rank-biserial（非零差值符号秩）；保留 dz 作补充 | 按配对整体 bootstrap |
| ANOVA/Welch ANOVA | eta-squared，注明普通方差分解口径 | 组内 bootstrap |
| Kruskal–Wallis | **epsilon-squared = (H−k+1)/(N−k)**；不得主报 eta² | 组内 bootstrap |
| Pearson/Spearman | r/ρ | Fisher z 正态近似；完全相关时区间不可用须说明 |
| 分类关联 | Cramér's V，由未 Yates 校正 Pearson χ² 算 | 不把 Fisher odds ratio 当 V |

Bootstrap 固定 `seed=20250308`、默认 1000 次，输出有效重复数和 CI 方法。效应量大小阈值仅是通用启发式，实际意义还需领域阈值。CI 是估计量的不确定范围，**不是个体取值范围**；非参数检验的均值差栏为空时，不得把参数均值 CI 冒充秩检验区间。

事后检验必须与主结果绑定：

- 主检验 `test=unavailable`、p=null 或非有限：posthoc `status=unavailable`、`results=[]`，不调用两两计算。
- 仅两组：posthoc not_applicable。
- 标准 one-way ANOVA：Tukey HSD 可用；依赖不可用时 auto 可明确记录后回退 Holm，不能因显著性换方法。
- **Welch ANOVA + Tukey 不适用**；选择 Welch pairwise + Holm/Bonferroni。
- Kruskal–Wallis：选择 Mann–Whitney pairwise + Holm/Bonferroni，两两效应量仍为 rank-biserial；不得回退为 Welch t 或 Tukey。
- 输出原始 p、调整后 p、校正族数量和主检验名称；非有限 pairwise p 不进入校正。

## 结果解释与最终 JSON

字段名首先服从 `case.json.output_contract`，通常至少提供：

- `case_id`（finalize 强制从案例原样复制）、合法 `status/status_reason`；
- `data_summary`：来源、哈希、行列、字段、表和 SQL；
- `data_preparation`：缺失、候选异常/重复、排除与 change_log，区分“已执行”与“仅候选”；
- `descriptive_stats`、`assumption_checks`、`inference`、`effect_size`、`confidence_intervals`；
- `multiple_comparison`（不适用也写明原因）、`interpretation`；
- `charts`：真实 path、类型、变量、选择理由、bytes、SHA-256；
- `evidence`：每个主数字对应脚本命令/中间文件/来源；`runtime` 记录 Python、SciPy、SQLite、bootstrap seed；
- `uncertainty/unreported/conflicts/change_log`：无发现可用空数组，核心结果不能用 null/空对象敷衍。

解释应写：“在 α=0.05 下拒绝/不拒绝原假设”，不能说“证明有效”或“证明相等”。同时说明效应方向、大小、CI、假设、排除数量、多重校正与剩余不确定性；统计显著不等于实际重要，不显著也不等于等效。

## finalize 硬门与失败处理

`finalize` 检查契约必填字段、必需产物、合法状态、写后重读，并额外拒绝：

1. 主检验标 unavailable 却声称成功，或给出具体检验名却没有有限 p；
2. Mann–Whitney 主效应不是 rank-biserial，或 Kruskal–Wallis 主效应不是 epsilon²；
3. 主检验不可用却存在 posthoc p；
4. Welch ANOVA/Kruskal–Wallis 后交付 Tukey p；
5. charts 只有选择建议而没有真实路径，或文件缺失/为空/bytes/SHA-256 不匹配。

这些问题会写 `partial` 和具体 `status_reason`。样本不足、零方差、非有限结果、假设不可用、字段单位不明、查询失败分别说明，不默认 success。预算紧张时先 execute 留下诚实 partial，再补字段重跑；不得空输出或编造软件状态。

## 自查与本地验证

```bash
python -m unittest discover -s tests -v
```

测试使用临时小型 CSV/SQLite 的真实 CLI、真实 PNG、已知统计值和 mocked SciPy 假设分支；不在 Skill 中预置正式案例答案。提交运行环境以 scientific-python 实际版本为准，不安装额外包。
