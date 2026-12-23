# SUBMISSION

## 好任务

科研统计最常见的高影响错误不是“少一种方法”，而是流程断链和口径错配：Agent 算完诊断却忘记生成 result.json；主检验失败仍继续给事后 p；Mann–Whitney 错配 Hedges g、Kruskal–Wallis 错配 eta²；Welch ANOVA 后机械接 Tukey；相关变量分别删缺失造成错位；配对按数组顺序 zip；报告只有图表建议而没有文件；SQLite 数字无法追溯到表、SQL、字段类型和单位来源。

本作品针对这些系统性缺口，把数据审计、设计匹配、效应量与 CI、真实图表、来源证据和最终契约收束做成同一可运行路径。

## 好作品

**Skill：`statistical-analysis`**

- **一键完成与分步兼容**：`execute = run + finalize`，即使主分析不可用也尽量留下诚实 partial；`run/read-table/read-db/describe/compare/posthoc/correlate/categorical/chart/finalize` 仍可独立调用。
- **真实来源与质量审计**：CSV/SQLite 来源 SHA-256、字段 declared/inferred/storage 类型、实际 SQL、行列数；缺失、不可解析、IQR 异常候选和完全重复候选均保留记录，不静默删除或插补，单位回到数据字典确认。
- **设计与假设匹配**：独立/配对严格分流，配对校验 pair_id；SciPy 分支执行 Shapiro/Levene，unavailable 不解释为非正态；相关 auto 结合假设与散点图。
- **口径一致的效应量与 CI**：Mann–Whitney 主报有方向 rank-biserial，Kruskal–Wallis 主报 epsilon²；Wilcoxon 使用 matched-pairs rank-biserial；参数方法保留 Hedges g/dz、均值差及相应区间。Bootstrap 固定种子并记录重复数。
- **主检验绑定 posthoc**：主检验不可用则不产生两两 p；Welch ANOVA/Kruskal–Wallis 禁止 Tukey；Kruskal 的两两比较使用 Mann–Whitney+Holm/Bonferroni，而非 Welch t。
- **真实图表和硬门收束**：生成 PNG、bytes、SHA-256、选择理由与版本；finalize 重读校验图表、契约、状态及关键统计口径，写后再读回 result.json。

最小输入、调用和明确标注的示意输出见 `SKILL.md`；详细公式与禁忌见 `references/statistical-reference.md`。

## 好效果

本地回归共 29 项：27 项通过，2 项因当前环境没有 SciPy 而跳过真实 SciPy 数值对照；SciPy 可用时的假设选择、Welch、配对、Mann–Whitney、Kruskal 和 posthoc 分支另由 mocked 测试覆盖。测试包含已知分布尾概率/效应量数值、联合 complete-case、配对身份、主检验不可用硬门、Welch+Tukey 禁忌，以及临时小型 CSV/SQLite/PNG 的真实 CLI 和 execute+finalize 落盘验证。

这些记录只说明本地验证范围，不代表平台固定案例成绩，也不预置 Concrete/Iris/Wine 正式答案。
