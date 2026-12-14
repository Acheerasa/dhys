# 多步骤分析参考资源

本参考描述 `scripts/pipeline.py` 的最小真实 run/resume 能力，不把未实现功能当已完成。

## 1. 五阶段与产物

| 阶段 | 主要产物 | 当前行为 |
|---|---|---|
| import | raw_snapshot、aligned.json、field_map.json | CSV/TSV/JSON，原样快照，类型/缺失/唯一值 |
| clean | clean.json、cleaning.json | 标缺失和重复但保留行，不插补/去重/剔异常 |
| stats | stats.json | 描述统计、成对 complete-case Pearson r |
| visualize | PNG、PDF、绘图源码、figure_spec、图注、调用记录 | 按字段类型选一张真实图 |
| report | report.md | 从中间 JSON 生成，无占位符残留 |
| 最后 finalize | result.json | 合同、case_id、产物、图、报告、五阶段校验并写后重读 |

run/resume 不支持数据库 runner、多表 join、领域清洗或自动推断统计。独立 read-data 的简单 SQLite 查询不扩展 runner 能力边界。

## 2. 字段与清洗

- 数值可解析→numeric；日期格式→datetime；有限唯一值→categorical；其余→text。单位未知必须查字典。
- 只识别明确文本缺失 token；`-999` 等数值不能脱离字典自动视为缺失。
- 每步写 `rows_before/rows_after/rows_removed/rule/reason`。默认保留重复和所有观测，前后行数一致。
- 空表、重复表头、不等长 JSON 列直接失败，不猜修复。

## 3. 统计口径

- 描述统计：n、missing、mean、sample SD、min/q1/median/q3/max；n<2 的 SD=null。
- Pearson r：每对字段使用两列共同非缺失行，写 `complete_case_n`；零方差或 n<2 返回 null + 原因。
- 不自动做 Shapiro/Levene/t/ANOVA/非参数检验，不自动给 p、效应量、CI 或因果结论。需要推断统计时另行明确设计和假设并真实实现。

## 4. 可视化选择

- ≥2 数值列：前两列散点，pairwise complete-case。
- 1 数值列 + 分类列：箱线，最多 12 类。
- 仅数值：首列直方图。
- 仅分类：首列计数条图，最多 30 类，零基线。
- 不自动拟合、误差线或显著性。PNG 从 IHDR/pHYs 实测 dims/DPI；PDF 检查文件头/EOF；保存实际源码与调用命令。

## 5. 检查点与 resume

每阶段记录 `status`、输入/输出绝对路径、SHA256、bytes、数据行数，以及阶段 `n_rows/rows_before/rows_after`。manifest 另记录 running/success/failed。

resume 仅在以下全部成立时跳过：

1. 检查点 `status=complete`。
2. 本次输入路径和hash与检查点一致（case、数据、上游产物、当前源码等）。
3. 所有声明输出仍存在、非空且重算hash一致。

否则重跑该阶段；后续阶段根据新输入hash独立判断。失败写 failed 并停止，不沿用旧 success。

## 6. 报告回填

`report` 必须显式给 `--template --data --out`。精确 dotted key 优先，唯一 leaf 可简写。以下均 `filled:false/status:partial` 并非零退出：

- key 未解析；
- leaf 有多个候选，存在歧义；
- 未闭合或替换后仍残留 `{{...}}`。

输出保留可见问题，方便修复；绝不以 `filled:true` 隐藏残留。

## 7. finalize 硬门

- case_id 非空、草稿同值同 JSON 类型；显式状态，非 success 有 status_reason。
- 可识别 output_contract 必填字段和类型通过。
- 所有引用产物存在非空，图形声明与真实 PNG/PDF 一致。
- success 必须有真实图、无占位符的报告和五个 complete 阶段。
- 失败一律 partial + 具体原因；只有 finalize 写 result.json，写后重读验证。
