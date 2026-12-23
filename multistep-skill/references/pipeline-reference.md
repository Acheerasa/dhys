# 多步骤分析参考

本参考对应 `scripts/pipeline.py` 与自包含 `scripts/stats_core.py` 的实际能力，不把未实现功能当已完成。

首选 `execute` 一次完成五阶段和 finalize，参数与 `run` 相同；`run/resume` 仍不写 result.json，需最后显式 `finalize`。平台脚本路径为 `/skills/weekly-skill/scripts/pipeline.py`，本地示例从 Skill 根目录运行。

```bash
python scripts/pipeline.py execute --case /input/case.json --data /input/study.db \
  --table measurements --work /app/work --output /app/output
# 仅在明确独立组比较时追加：--outcome score --group treatment --posthoc holm
```

## 1. 五阶段与产物

| 阶段 | 主要产物 | 当前行为 |
|---|---|---|
| import | raw_snapshot、aligned.json、field_map.json | CSV/TSV/JSON/SQLite；先快照再读取，类型/缺失/唯一值 |
| clean | clean.json、cleaning.json | 标缺失和重复但保留行，不插补/去重/剔异常 |
| stats | stats.json | 描述统计、成对 complete-case Pearson r；显式 outcome/group 时做独立组推断 |
| visualize | PNG、PDF、pipeline/stats_core 源码、figure_spec、图注、调用记录 | 按字段类型或显式 outcome/group 选一张真实图 |
| report | report.md | 从中间 JSON 生成，方法/排除行/不确定性与统计同源 |
| 最后 finalize | result.json | 合同、case_id、产物、图、报告、五阶段和显式推断完整性校验 |

不支持自动多表 join、领域清洗、配对或重复测量分析、因果推断。SQLite query 是调用者明确给出的只读提取，不是 runner 自动表关系推断。

## 2. SQLite 输入与安全

支持 `.db/.sqlite/.sqlite3`：

```bash
python scripts/pipeline.py run --case case.json --data study.db \
  --table measurements --work work --output output

python scripts/pipeline.py run --case case.json --data study.sqlite3 \
  --query 'SELECT outcome, "group" FROM measurements' \
  --work work --output output
```

- `--table` 与 `--query` 互斥；无参数且仅一个用户表时自动选表。`sqlite_%` 系统表不计数。
- S1 复制原 DB 到 `work/raw_snapshot/` 后，从快照读取；`aligned.json.meta` 同时记录原 source、snapshot、table/query。
- URI 使用 `mode=ro`，连接启用 `PRAGMA query_only=ON`。query 必须以 SELECT/WITH 开始，只能一条语句；DELETE/UPDATE/DDL、多语句及 CTE 包装写操作失败。
- 结果列名必须非空且唯一。未知表、空结果和不可读取 DB 非零失败。

## 3. 字段与清洗

- 数值可解析→numeric；日期格式→datetime；有限唯一值→categorical；其余→text。单位未知必须查字典。
- 只识别明确文本缺失 token；`-999` 等数值不能脱离字典自动视为缺失。
- 每步写 `rows_before/rows_after/rows_removed/rule/reason`。默认保留重复和所有观测，前后行数一致。
- 推断的 complete-case 排除只影响该分析，不改写 clean 数据，并单列排除行。

## 4. 统计口径

### 始终执行的描述与相关

- 描述统计：n、missing、mean、sample SD、min/q1/median/q3/max；n<2 的 SD=null。
- Pearson r：每对字段使用两列共同非缺失行，写 `complete_case_n`；零方差或 n<2 返回 null + 原因；不自动给相关 p。
- 未显式给 outcome/group：`inference=null`、`inferential_tests=[]`。成功不强制有推断。

### 显式独立组分析

```bash
python scripts/pipeline.py run --case case.json --data study.db --table measurements \
  --outcome score --group treatment --posthoc holm --work work --output output
```

`--outcome` 与 `--group` 必须成对且都存在，不能是同列。只接受独立组；`--paired`、`--pair-id`、`--design paired` 和 `--design repeated-measures` 明确拒绝。

1. **联合 complete-case**：同一原始行的 group 非缺失且 outcome 可解析为有限数值才保留。记录 n_input/n_complete/n_excluded 和每个排除行的零基 row_index、原值、原因。
2. **组内摘要**：每组 n/mean/sample SD/双侧 95% 均值 CI；CI 用 Student t 逆 CDF。
3. **假设**：SciPy 可用时 Shapiro-Wilk（各组）与 median-centered Levene；不可用、样本量不适用或失败时 `unavailable`，不假装通过。
4. **两组选择**：正态性均未拒绝且方差齐性未拒绝→Student t；正态性均未拒绝但方差齐性拒绝或 unavailable→Welch t；任一正态性拒绝→SciPy Mann-Whitney U；正态性 unavailable→不自动选检验。
5. **多组选择**：正态性均未拒绝且方差齐性未拒绝→one-way ANOVA；正态性均未拒绝但方差齐性拒绝或 unavailable→Welch ANOVA；任一正态性拒绝→SciPy Kruskal-Wallis；正态性 unavailable→不自动选检验。
6. **依赖失败**：无 SciPy 时 Mann-Whitney/Kruskal 为 unavailable，保留 null p 和原因；Tukey 只在普通 one-way ANOVA 后且 `scipy.stats.tukey_hsd` 存在时运行。
7. **结果**：检验 statistic/df/p；Student/Welch t 用 Hedges' g + 正态近似 95% CI，Mann-Whitney 用 `2U1/(n1*n2)-1` 的 rank-biserial correlation（first>second 为正，CI=null 且注明未实现）；one-way/Welch ANOVA 用 eta-squared，Kruskal-Wallis 用 epsilon-squared `(H-k+1)/(N-k)`。Mann-Whitney 的 df=null。主检验不可用时不指定效应类型，value=null 并给原因；两组仍保留描述均值差，不伪报 p。
8. **多重比较**：两组为 null；多组默认 Holm，可选 Bonferroni 或 none。主检验 unavailable 时 posthoc unavailable+reason 且无 p 值。Kruskal 后对 pairwise Mann-Whitney U 的原始 p 做 Holm/Bonferroni，每对同时报 `2U1/(n1*n2)-1` rank-biserial effect（CI=null）及描述均值差；one-way/Welch ANOVA 后可对 pairwise Welch t 校正并报 Hedges' g+近似 CI。Tukey 仅普通 one-way ANOVA 可用，Kruskal/Welch ANOVA 后明确不适用；Welch 后不把 Tukey 冒充 Games-Howell。多重比较不暗示因果或等效。

`stats_core.py` 复用同工作区 statistics-skill 的已测 t/F 不完全 beta 尾概率、t 逆 CDF、Welch 公式和 Holm/Bonferroni 实现，未另造一套未经校验的分布近似。无 SciPy 时 t/F 与 CI 可计算，但自动分支仍尊重假设 unavailable。

## 5. 可视化选择

- 显式 outcome/group：联合 complete-case 分组箱线图，最多 12 组；figure_spec 同时保存 `n_plotted/complete_case_n` 和保留原始组值类型的 `groups:[{name,n}]`，生成时及 finalize 均与 inference 逐组核对。
- 未显式指定时：≥2 数值列→前两列散点；1 数值+分类→箱线；仅数值→首列直方图；仅分类→首列计数条图。
- 不自动拟合、误差线或显著性。PNG 从 IHDR/pHYs 实测 dims/DPI；PDF 检查文件头/EOF。
- 保存 `analysis_figure.py` 和 `stats_core.py`，`figure_invocation.json` 包含完整 table/query/outcome/group/posthoc 命令。

## 6. 检查点与 resume

每阶段记录 `status`、输入/输出绝对路径、SHA256、bytes、数据行数，以及阶段 `n_rows/rows_before/rows_after`。manifest 另记录 running/success/failed。

resume 仅在以下全部成立时跳过：

1. 检查点 `status=complete`。
2. 本次输入路径和 hash 与检查点一致，包括 case、数据、上游产物、pipeline.py 和 stats_core.py。
3. import 数据输入的 `options.format/table/query` 一致；stats/visualize/report 的 `options.design/outcome/group/posthoc` 一致；visualize/report 另记录 case/data 实际依赖及 output 目录，换目录会重跑图和报告而非引用旧路径。
4. 所有声明输出仍存在、非空且重算 hash 一致。

否则打印 rerun 原因并重跑；后续阶段根据新输入独立判断。失败写 failed 并停止，不沿用旧 success。恢复命令必须重复完整参数，例如：

```bash
python scripts/pipeline.py resume --case case.json --data study.db --table measurements \
  --outcome score --group treatment --posthoc holm --work work --output output
```

## 7. 报告与回填

`report.md` 直接读取 clean/field_map/stats/cleaning/figure_spec。显式推断部分包括方法、假设状态、组内摘要、检验、效应量、CI、排除行、多重比较和不确定性；生成后检查无 `{{...}}`。

独立 `report` 子命令必须显式给 `--template --data --out`。精确 dotted key 优先，唯一 leaf 可简写。未知 key、歧义 leaf、未闭合或残留占位符均 `filled:false/status:partial` 并非零退出。

## 8. finalize 硬门

- case_id 非空、草稿同值同 JSON 类型；显式状态，非 success 有 status_reason。
- 可识别 output_contract 必填字段和类型通过。
- 所有引用产物存在非空，图形声明与真实 PNG/PDF 一致。
- success 重读五个 checkpoint 和 manifest，重算每阶段全部输入/输出 SHA256/bytes；stats/visualize/report 的 options 必须与 result.analysis_request 完全一致。
- result.statistics 必须逐值等于 report.numbers_from 指向的 stats-stage stats.json；report、figure_spec、PNG/PDF 必须是对应阶段声明的输出，caption/figure metadata 不得另写一套。
- 显式推断图的 n_plotted/complete_case_n 和逐组 name/n 必须等于 joint complete-case 统计；主检验或 posthoc unavailable 时出现任何 raw/adjusted p 都拒绝。
- success 必须有真实图、无占位符报告和五个 complete 阶段。
- 无显式 analysis_request 时不要求推断；有 outcome/group 时要求匹配的完整 `statistics.inference`，包括假设、检验字段、效应量、组内 CI 和 complete-case 计数。依赖导致的 unavailable 可如实保留，但必须给原因；缺失整段推断会 partial。
- 失败一律 partial + 具体原因；只有 finalize 写 result.json，写后重读验证。

## 9. 实测范围

`python -m unittest discover -s tests -v` 当前实际运行 25 项：无 SciPy 时 24 项通过、1 项真实 SciPy 用例跳过。覆盖真实 SQLite execute 一键 run+finalize、失败后覆盖旧 success、resume 改 outcome 后仅重跑关联下游、更换 output 目录取用新图/报告、报告/图/joint n 一致、stats/report 任意数字篡改失败、unavailable 假 p 拒绝，以及非参数 posthoc 的 U1 rank-biserial effect。原有 CSV/JSON/SQLite 五阶段、占位符、统计参考值和 finalize 合同测试继续保留。真实 SciPy 用例在有依赖的环境启用，不将跳过伪记为通过；无安装步骤。
