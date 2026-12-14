# SUBMISSION

## 好任务

统计分析的错误常来自口径与设计，而不只是计算：相关变量分别删缺失会造成行错位，配对数据按数组顺序 `zip` 会配错样本，三组比较误用两样本检验，非方矩阵被强行压成方阵，效应量与置信区间口径不一致。可复核的 Skill 必须同时给出方法选择依据、统计量、效应量、区间和排除记录。

## 好作品

**Skill：`statistical-analysis`**

- 输入：数据表或 SQLite、数据字典、`case.json` 与 `task.md`；先确定字段语义、单位和研究设计。
- 描述与推断：输出 n、缺失、中心位置、离散程度、分位数和分布形态；正态性与方差齐性状态区分 `supports/rejects/unavailable`，不可用不解释为拒绝正态。
- 设计匹配：支持 Student/Welch t、配对 t/Wilcoxon、ANOVA/Welch ANOVA、Kruskal-Wallis、Pearson/Spearman 和分类检验；配对命令必须提供并校验 `pair_id`，相关分析使用联合 complete-case。
- 效应量与区间：报告 Hedges' g、Cohen's dz、η²、Cramér's V 及相应区间；t 临界值按实际自由度计算，卡方与 F 使用正确上尾分布。
- 多重比较：提供 Tukey HSD（依赖可用时）及 Holm/Bonferroni；不可用比较保留 `null`，不伪造数值。
- 收束：普通诊断只写中间结果；只有 `finalize` 根据草稿、契约和真实产物写 `result.json`，状态必须显式且合法。

## 好效果

本地回归测试共 16 项：14 项通过，2 项因当前环境无 SciPy 而跳过。已用公开参考值核验卡方上尾、F 上尾和 t 临界值，并覆盖联合 complete-case、配对身份、Welch ANOVA、非方列联表、Cramér's V、Holm/Bonferroni、契约与状态校验。SciPy 参考对照和 Tukey 集成仍需在具备相应依赖的运行时执行。

本说明只记录本地验证，不代表平台固定案例成绩。
