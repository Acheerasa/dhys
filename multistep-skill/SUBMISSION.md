# SUBMISSION

## 好任务

多步骤科研分析要求导入、字段对齐、清洗、统计、绘图和报告共享同一数据口径。实际题面还可能是 SQLite，并明确要求统计假设、方法、效应量和 CI；仅交付结论或截图无法复核，检查点若忽略 query/table 或分析参数也会错误恢复。本作品把这条链路实现为可实际执行、可恢复、可显式收束的五阶段流水线。

## 好作品

**Skill：`multistep-data-analysis`**

- 首选 `execute` 一键完成五阶段和 finalize，减少 900 秒 Agent 漏写 result.json；`run/resume/finalize` 原接口保留。支持 CSV/TSV/JSON 和 `.db/.sqlite/.sqlite3`。SQLite 可选 `--table` 或一条只读 `--query`，仅一个用户表时可自动选；S1 先快照原 DB，再以 `mode=ro + query_only` 从快照读取。不自动扩展为多表 join。
- 检查点把 `table/query` 和 `design/outcome/group/posthoc` 纳入输入 options；即使 DB 字节不变，提取或分析参数变化也会重跑。每阶段记录路径、SHA256、bytes、行数和状态，完全匹配才跳过。
- S2 标记文本缺失与重复但保留行；S3 生成描述统计和成对 complete-case Pearson r。未指定 `--outcome/--group` 时不自动推断，成功也不强制要求推断。
- 两个参数成对出现时执行独立两组/多组分析：联合 complete-case、排除行、各组 n/mean/样本 SD/均值 95% CI；有 SciPy 时 Shapiro/Levene，无则 unavailable。按假设选择 Student/Welch t、ANOVA/Welch ANOVA，非正态时依赖 SciPy Mann-Whitney/Kruskal；t 用 Hedges g+CI，Mann-Whitney 用 U1 定向的 rank-biserial correlation（CI 未实现则 null），ANOVA 用 eta²，Kruskal 用 epsilon²。主检验 unavailable 时不指定误导性效应类型。配对/重复测量明确拒绝。
- 多组支持 Holm/Bonferroni，按主检验选用 pairwise Welch t 或 Mann-Whitney；前者报 Hedges' g，后者报 U1 定向 rank-biserial effect，主检验 unavailable 时不生成 posthoc p。Tukey 仅普通 one-way ANOVA 且 SciPy 实现存在时运行，Kruskal/Welch ANOVA 后明确不适用，不冒充 Games-Howell。统计核心为本 Skill 自包含 `stats_core.py`，复用同工作区 statistics-skill 已测分布函数，而非重写不稳定近似。
- S4 生成真实 PNG 300dpi、PDF、pipeline/stats_core 源码和图注；显式 outcome/group 时画联合 complete-case 分组箱线图。S5 从同一 stats.json 写方法、口径、排除行、效应量、CI 和不确定性。
- 只有 `finalize`（含 execute 内部调用）写 result.json。finalize 重算五阶段全部输入/输出哈希，绑定 stats.json、草稿统计、report、figure_spec 和真实图；显式推断的图 n 与逐组 n 必须等于 joint complete-case。任意数字篡改、占位符、不可用推断假 p 或缺失推断都会 partial。无推断请求时不强制推断，依赖不可用须诚实写原因。

## 好效果

本地实际运行 **25 项测试：24 项通过、1 项跳过**（`Ran 25 tests ... OK (skipped=1)`）。真实 SQLite 测试覆盖 execute 一键 run+finalize、失败后覆盖旧 success、resume 的 query/outcome/output 目录关联重跑、报告与图及 joint complete-case n 一致；故障注入覆盖 stats/report 任意数字篡改、占位符、缺失推断和 unavailable 假 p。mocked 分支核对 U1 rank-biserial 主检验与 posthoc effect、Kruskal epsilon²、Holm/Bonferroni 校正和 Welch ANOVA+Tukey 不适用。真实 SciPy 的 U1/H 用例在当前无 SciPy 环境如实跳过，不伪报通过。原 CSV/JSON/SQLite 五阶段、PNG/PDF/report/checkpoints、统计参考值与失败收束回归均保留；未安装任何依赖。

本说明只记录本地验证，不代表平台固定案例成绩。
