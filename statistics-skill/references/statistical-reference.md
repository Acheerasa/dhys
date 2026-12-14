# 统计参考资源（可复用）

`scientific-data` 统计 Skill 的稳定参考：检验方法选择、效应量阈值、置信区间口径、解释规范、常见误用清单。Agent 处理统计任务时直接套用，避免每次重新推导。

## 1. 检验方法选择（先做假设，后选方法）

| 设计 | 结局 | 条件 | 方法 |
|---|---|---|---|
| 两组独立 | 连续 | 正态 + 方差齐 | 两样本 Student's t |
| 两组独立 | 连续 | 正态 + 方差不齐 | Welch's t |
| 两组独立 | 连续 | 非正态 | Mann-Whitney U |
| 两组配对 | 连续 | 差正态 | 配对 t |
| 两组配对 | 连续 | 差非正态 | Wilcoxon 符号秩 |
| ≥3 组独立 | 连续 | 正态 + 方差齐 | 单因素 ANOVA（报告 df1/df2） |
| ≥3 组独立 | 连续 | 正态 + 方差不齐 | Welch ANOVA（报告 df1/df2） |
| ≥3 组独立 | 连续 | 非正态 | Kruskal-Wallis |
| ≥3 组重复测量 | 连续 | 正态 | 重复测量 ANOVA（球形不成立用 Greenhouse-Geisser 校正） |
| ≥3 组重复测量 | 连续 | 非正态 | Friedman |
| 分类×分类 | 计数 | 期望频数 ≥5 | Pearson 卡方 |
| 分类×分类 | 计数 | 期望频数 <5 | Fisher 精确检验 |
| 两连续 | 数值 | 双变量正态 | Pearson r |
| 两连续/序数 | 数值 | 非正态 | Spearman ρ |

**假设检验先做**：正态性用 Shapiro-Wilk（3≤n≤5000），方差齐性用 Levene。状态分 `supports/rejects/unavailable`；只有 `rejects` 才触发非参数路径，`unavailable` 不得解释为已证明非正态。方差齐性拒绝时用 Welch；方差齐性不可用但正态性支持时也用不假定等方差的 Welch 并注明。

相关分析按原始行做联合 complete-case；配对分析必须校验 `pair_id` 在两个组各唯一出现一次，不能仅 `zip`。

## 2. 效应量（必须给，附大小判定）

| 类型 | 公式 | 小/中/大 |
|---|---|---|
| Cohen's d（独立两组） | (m1−m2)/s_pooled | 0.2 / 0.5 / 0.8 |
| Hedges' g（小样本去偏） | d·(1 − 3/(4N−9)) | 同上 |
| Cohen's dz（配对） | mean(diff)/SD(diff) | 同上 |
| η²（ANOVA） | SS_between/SS_total | 0.01 / 0.06 / 0.14 |
| ω²（ANOVA 去偏，更推荐） | (SS_b − (k−1)MS_w)/ (SS_t + MS_w) | 同上 |
| Cramér's V（分类） | sqrt(χ²/(n·min(r−1,c−1))) | 0.1 / 0.3 / 0.5 |

## 3. 置信区间

- 均值 CI = mean ± t_{α/2,df}·(s/√n)。
- 脚本报 Hedges' g 时使用与 g 一致的正态近似 CI：se = sqrt((n1+n2)/(n1·n2) + g²/(2(n1+n2)))，不是非中心 t 法，也不把 d 的 CI 错配给 g。
- 均值 CI 的 t 临界值由实际 df 的逆 CDF 求取；不采用最近 df 查表。
- 区间含义：是**估计量的不确定范围**，不是个体取值范围；区间与检验结论一致（95% CI 不含 0 ⇔ 双侧 α=0.05 拒绝）。

## 4. 多重比较校正

- 多组两两比较：ANOVA 显著后用 **Tukey HSD**；脚本的 `posthoc --method tukey` 只有 SciPy/statsmodels 真正可用才返回数值，否则 `status=unavailable`。
- `posthoc --method holm|bonferroni` 对两两 Welch t 的可用 p 值校正，报告原始与调整后 p；不可用比较保留 `null`，不虚构。
- 报告时写清"校正方法 + 校正后 p"，不把未校正 p 当校正后 p。

## 5. 结果解释规范

- p < α：说"在 α 水平下拒绝原假设，数据提供差异证据"；**不说"证明有效/证明相等"**。
- 同时报效应量大小 + CI：p 小但 d 很小 → 统计显著但实际意义小，照实写。
- 写清：正态性/方差齐性是否满足、不满足改用了什么、多重比较是否校正、缺失/异常/重复如何处理。
- 剩余不确定性、样本量不足、组内方差为零、字段口径不明 → 进 `uncertainty` / `manual_review`。

## 6. 常见统计误用（必须避免）

1. 三组数据塞进两样本 t 检验。
2. 非正态小样本套参数方法。
3. 缺失值当 0 参与计算，或整行删除不报删除数量。
4. 异常值不识别直接进均值。
5. 重复记录不去重，样本量虚增。
6. 只报 p 值，不报效应量与置信区间。
7. p=0.04 写成"证明有效"。
8. 多重比较不校正，靠反复换方法凑显著性。
9. 正态性、方差齐性从不检验。
10. 代码换环境因包版本不同而无法复跑。
11. 分别删除 x/y 缺失后截断相关数组，造成原始行错位。
12. 用 Fisher odds ratio 代替 Pearson χ² 计算 Cramér's V，或强行构造方形列联表。
13. 用双侧正态近似冒充卡方上尾 p；卡方上尾应为 regularized gamma `Q(df/2, χ²/2)`。
14. 普通诊断命令自动覆盖最终 `result.json`。最终写入只能执行：`python scripts/stats.py finalize --case /input/case.json --draft /app/work/result_draft.json --output /app/output/result.json`。草稿必须显式提供合法 `status`（`success`/`partial`/`unable_to_judge`/`refused`）；缺失或非法时为 `partial` 并写具体 `status_reason`，不能默认 `success`。`uncertainty`/`unreported`/`conflicts`/`change_log`/`warnings`/`limitations` 等诊断字段允许用 `[]` 或 `{}` 表示无发现，其他核心结果字段不得为 `null`、空串、空数组或空对象；缺必填字段、核心结果空值或必需产物时为 `partial`，未知契约记 `unmapped`。
