# SUBMISSION

## 好任务

多步骤科研分析要求导入、字段对齐、清洗、统计、绘图和报告共享同一数据口径。实际题面还可能是 SQLite，并明确要求统计假设、方法、效应量和 CI；仅交付结论或截图无法复核，检查点若忽略 query/table 或分析参数也会错误恢复。本作品把这条链路实现为可实际执行、可恢复、可显式收束的五阶段流水线。

## 好作品

**Skill：`multistep-data-analysis`**

- `run/resume` 支持 CSV/TSV/JSON 和 `.db/.sqlite/.sqlite3`。SQLite 可选 `--table` 或一条只读 `--query`，仅一个用户表时可自动选；S1 先快照原 DB，再以 `mode=ro + query_only` 从快照读取。不自动扩展为多表 join。
- 检查点把 `table/query` 和 `design/outcome/group/posthoc` 纳入输入 options；即使 DB 字节不变，提取或分析参数变化也会重跑。每阶段记录路径、SHA256、bytes、行数和状态，完全匹配才跳过。
- S2 标记文本缺失与重复但保留行；S3 生成描述统计和成对 complete-case Pearson r。未指定 `--outcome/--group` 时不自动推断，成功也不强制要求推断。
- 两个参数成对出现时执行独立两组/多组分析：联合 complete-case、排除行、各组 n/mean/样本 SD/均值 95% CI；有 SciPy 时 Shapiro/Levene，无则 unavailable。按假设选择 Student/Welch t、ANOVA/Welch ANOVA，非正态时依赖 SciPy Mann-Whitney/Kruskal；t 用 Hedges g+CI，Mann-Whitney 用 U1 定向的 rank-biserial correlation（CI 未实现则 null），ANOVA 用 eta²，Kruskal 用 epsilon²。主检验 unavailable 时不指定误导性效应类型。配对/重复测量明确拒绝。
- 多组支持 Holm/Bonferroni，按主检验选用 pairwise Welch t 或 Mann-Whitney；主检验 unavailable 时不生成 posthoc p。Tukey 仅普通 one-way ANOVA 且 SciPy 实现存在时运行，Kruskal/Welch ANOVA 后明确不适用，不冒充 Games-Howell。统计核心为本 Skill 自包含 `stats_core.py`，复用同工作区 statistics-skill 已测分布函数，而非重写不稳定近似。
- S4 生成真实 PNG 300dpi、PDF、pipeline/stats_core 源码和图注；显式 outcome/group 时画联合 complete-case 分组箱线图。S5 从同一 stats.json 写方法、口径、排除行、效应量、CI 和不确定性。
- 只有最后的 `finalize` 写 result.json。无推断请求时按原规则验收；有显式 outcome/group 时额外要求完整且匹配的 inference，依赖不可用须诚实写原因，缺失推断会 partial。

## 好效果

本地实际运行 **20 项测试：19 项通过、1 项跳过**（`Ran 20 tests ... OK (skipped=1)`），原 15 项全部通过。新增 mocked 分支实际核对已知 U1 的 rank-biserial 正负方向、Kruskal epsilon²、主检验 unavailable 时 posthoc 无 p、Kruskal 后 pairwise Mann-Whitney 的 Holm/Bonferroni 校正，以及 Welch ANOVA+Tukey 明确不适用；真实五阶段用例实际验证 null 效应报告及 finalize 不强制效应量 CI。另保留真实 SciPy 的 U1/H 已知值测试，但当前运行时无 SciPy，故该 1 项如实跳过而非伪报通过。原 CSV/JSON/SQLite 五阶段、PNG/PDF/report/checkpoints、resume、finalize、统计参考值与失败收束回归均通过；未安装任何依赖。

本说明只记录本地验证，不代表平台固定案例成绩。
