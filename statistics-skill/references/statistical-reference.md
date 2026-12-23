# 统计口径与交付参考

本参考与 `scripts/stats.py` 同版。优先保证设计、口径和交付一致，不以增加检验数量为目标。

## 1. 设计与假设

| 设计 | 条件 | 主方法 | 主效应量 |
|---|---|---|---|
| 两组独立 | 正态 + 方差齐 | Student t | Hedges' g；另报均值差 |
| 两组独立 | 正态 + 方差不齐/齐性不可用 | Welch t | Hedges' g；另报均值差 |
| 两组独立 | 至少一组拒绝正态 | Mann–Whitney U | **rank-biserial correlation** |
| 两组配对 | 配对差值正态 | paired t | Cohen's dz |
| 两组配对 | 配对差值拒绝正态 | Wilcoxon signed-rank | matched-pairs rank-biserial |
| ≥3 组独立 | 正态 + 方差齐 | one-way ANOVA | eta-squared |
| ≥3 组独立 | 正态 + 方差不齐/齐性不可用 | Welch ANOVA | eta-squared（普通方差分解口径） |
| ≥3 组独立 | 至少一组拒绝正态 | Kruskal–Wallis | **epsilon-squared** |
| 分类×分类 | 期望频数充分 | Pearson χ²；稀疏 2×2 可 Fisher | Cramér's V |

SciPy 可用时正态性用 Shapiro–Wilk（3≤n≤5000），方差齐性用 Levene 中位数中心。状态分 `supports/rejects/unavailable`；只有 rejects 才触发非参数路径。unavailable 不是非正态证据，主检验和 posthoc 都不可硬算。

独立组不能按行号假装配对。配对必须有 pair_id，每个 ID 在两条件各唯一一次，检验的是差值分布。重复测量设计未获支持时标 manual_review，不拆成独立样本。

相关分析 auto 对两个边际分别做正态筛查：均 supports 用 Pearson，否则均可用且至少一个 rejects 用 Spearman；unavailable 则选择不可用。边际检验不能证明双变量正态，必须结合散点图检查线性和影响点。

## 2. 效应量与区间公式

- 独立均值差：Cohen's d = `(m1-m2)/s_pooled`，小样本主报 Hedges' g。g 的 CI 为所报 g 的正态近似，不把 d 的区间改名给 g；均值差按 Student/Welch 实际 df 的 t 逆 CDF 计算。
- Mann–Whitney：`rank_biserial = 2*U1/(n1*n2)-1`。U1 必须是第一组 U，不能取 min(U1,U2) 后丢掉方向。正值表示 A 的观测倾向较大。**不得把 Hedges g 作为 Mann–Whitney 的主效应量。**
- Kruskal–Wallis：`epsilon_squared = (H-k+1)/(N-k)`。**不得把 ANOVA eta² 作为 Kruskal 的主效应量。** 小样本估计可能略小于 0，应如实解释而不是伪称强效应。
- paired t：`dz=mean(diff)/SD(diff)`；Wilcoxon 用非零差值的 `(W+-W-)/(W++W-)` 作为 matched-pairs rank-biserial，可保留 dz 作补充。
- 分类：`V=sqrt(chi2/(n*min(r-1,c-1)))`，χ² 始终来自未 Yates 校正 Pearson 表；即使主报 Fisher，也不把 odds ratio 当 V。
- 相关：r/ρ 的 CI 用 Fisher z 正态近似；n≤3 或完全相关时不可给有限区间，应明确说明。
- 秩效应量和 epsilon² 的 CI 用固定 seed=20250308、1000 次 percentile bootstrap；独立组在组内重抽样，配对按 pair 整体重抽样，并报告有效重复数。

阈值只是启发式：d/rank-biserial/eta²/epsilon² 的量纲不同，不能混用同一公式。实际意义需结合领域阈值。CI 表示估计量的不确定性，不是个体取值范围。

## 3. 主检验绑定事后比较

| 主检验 | 允许的主路径 | 禁止 |
|---|---|---|
| one-way ANOVA | Tukey HSD；依赖不可用时 auto 记录原因后 Holm | 因 p 值不好看而换方法 |
| Welch ANOVA | 两两 Welch t + Holm/Bonferroni | **Welch ANOVA + Tukey** |
| Kruskal–Wallis | 两两 Mann–Whitney + Holm/Bonferroni + rank-biserial | Tukey，或把两两检验改成 Welch t |
| 两组检验 | not_applicable | 无意义地制造第二组 p 值 |
| unavailable/p=null/non-finite | unavailable，results=[]，不调用两两计算 | **任何 posthoc p 值** |

Holm/Bonferroni 校正可用 pairwise p 的集合，报告校正族数量、原始 p 和调整后 p；非有限 p 从校正中排除并标注。Tukey 的 p 已是其多重比较口径，不再次 Holm 校正。

## 4. Complete-case、质量审计与描述统计

- 比较按 outcome+group、相关按 x+y、分类按 col1+col2 的原始行联合 complete-case；记录保留/排除行、source row 和数量。不能两列分别删缺失后 zip。
- 配对排除必须排除整个 pair，不能只删一边后错位。
- describe 同时保留输入 n、有限数值 n、缺失、不可解析/非有限数、均值、SD、中位数、Q1/Q3、IQR、min/max、偏度、峰度、单位和口径。SD 用 n−1；分位数用线性 type-7；偏度为 adjusted Fisher–Pearson（SciPy bias=False 等价），峰度为校正后的 excess kurtosis（fisher=True,bias=False 等价）。
- 1.5×IQR 只生成异常候选；完全相同的行只生成重复候选。无字典/主键/领域依据时默认不删除、不插补，不能静默把缺失变 0。
- 数值型哨兵由字典决定；源文件哈希、字段类型和实际 SQL 是来源证据，科研单位仍以数据字典为准。

## 5. 图表与来源必须真实交付

- 分组×连续：boxplot，记录组别、结局和选择理由。
- 连续×连续：scatterplot，使用联合完整行，记录变量和选择理由。
- 图表记录必须含真实 `path`、非空 PNG、bytes、SHA-256、来源和版本；finalize 会重读校验。只有“建议画箱线图”的 JSON 不算交付。
- SQLite 记录来源路径/哈希、表、原 query、实际 SQL、SQLite 版本、declared/inferred/storage types。多表不能任意选第一张表，查询字段重复要 alias。
- 每个主数字都应定位到 `scripts/stats.py` 命令或中间 JSON。运行记录 Python/SciPy/SQLite 版本和随机种子。

## 6. 收束和解释

普通诊断只写中间结果；`run` 只写草稿；`execute` 是 run+finalize；分步流程最后必须执行：

```bash
STATS=/skills/weekly-skill/scripts/stats.py
python "$STATS" finalize --case /input/case.json \
  --draft /app/work/result_draft.json --output /app/output/result.json
```

finalize 强制复制 case_id，检查 output_contract、真实产物、状态、图表及上述统计口径。问题写 partial/status_reason，不能默认 success。返回码：0=success，2=已写 partial，1=执行/写入失败。

报告用“拒绝/不拒绝原假设”，不写“证明有效/证明相等”；同时给效应方向、大小、CI、假设、排除数、多重校正、实际意义和剩余不确定性。p 小不等于实际重要，p 大也不证明等效。
