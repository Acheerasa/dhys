---
name: multistep-data-analysis
description: >-
  用可恢复的五阶段流水线把 CSV/TSV/JSON 或 SQLite 原始数据推进到统计、真实 PNG+PDF 和 Markdown 报告：
  原样快照与字段对齐、非破坏清洗、描述统计与 complete-case 相关、显式独立组推断、按类型绘图、同源报告。
  每阶段记录路径/SHA256/行数/状态及 table/query/analysis 参数，resume 仅在完全匹配时跳过，最后显式 finalize result.json。
---

# 多步骤数据分析（multistep-data-analysis）

核心是可重跑的证据链，而不是只生成一个结论或停在 profile/checkpoint。`run/resume` 顺序执行 import、clean、stats、visualize、report；任一阶段失败即停止并写 failed，后续阶段不能伪报完成。只有 `finalize` 写 `result.json`。

## 已实现能力边界

### 输入与快照

- CSV/TSV/JSON；JSON 为行对象、`{"records":[...]}`、`{"data":[...]}` 或等长列数组。
- SQLite `.db/.sqlite/.sqlite3`：用 `--table` 选择一个用户表，或用 `--query` 执行**一条只读 SELECT/WITH**；两者互斥。未给参数时，只有恰好一个用户表才自动选择，系统表（如 `sqlite_sequence`）不计入。
- S1 先复制原文件到 `work/raw_snapshot/`，再从快照读取。SQLite 使用 URI `mode=ro` 并启用 `PRAGMA query_only=ON`；写语句、多语句和返回重复/空列名的查询失败。
- 不自动做多表 join，不猜测表关系。`--query` 用于明确的只读提取，不表示 runner 提供任意多表建模能力。

### 清洗、描述与相关

- 原样快照、字段类型/缺失/唯一值对齐；不猜单位。
- 非破坏清洗：标记文本缺失和重复，保留所有行，不自动插补、去重或异常剔除。
- 数值描述统计（n、缺失、均值、样本 SD、分位数、范围）和成对 complete-case Pearson r；相关不自动给 p 值。

### 显式独立组推断

只有同时给出 `--outcome COLUMN --group COLUMN` 才执行；两个参数缺一个即失败。当前仅支持**独立两组或多组**，不支持也不推断配对/重复测量设计。`--paired`、`--pair-id` 或 `--design paired/repeated-measures` 会明确失败。

- 按原始行对 outcome/group 做联合 complete-case；group 缺失或 outcome 缺失、非有限、不可解析的行排除，并记录零基 `row_index`、原值和原因。
- 每组报告 n、mean、样本 SD、双侧 95% 均值 CI（Student t 逆 CDF）。
- 有 SciPy 时执行 Shapiro-Wilk 和 median-centered Levene；无 SciPy、样本量不适用或计算失败时为 `status=unavailable`，绝不当作“假设通过”或“非正态”。
- 两组正态性均未拒绝：方差齐性未拒绝用 Student t，否则用 Welch t；方差齐性 unavailable 时不假定等方差，使用 Welch t。任一组拒绝正态：有 SciPy 时用双侧 Mann-Whitney U，无 SciPy 时检验 unavailable。
- 多组正态性均未拒绝：方差齐性未拒绝用 one-way ANOVA，否则用 Welch ANOVA；任一组拒绝正态：有 SciPy 时用 Kruskal-Wallis，无 SciPy 时检验 unavailable。
- 正态性 unavailable 时不自动选择检验，检验状态、null p 和原因均如实记录。描述统计和两组描述均值差仍保留，但不指定误导性的主效应类型，`effect_size.value=null` 并给原因。
- Student/Welch t 报 Hedges' g 及近似 95% CI；Mann-Whitney 报由 SciPy U1 计算的 rank-biserial correlation `2U/(n1*n2)-1`（first>second 为正），CI=null 并注明未实现。one-way/Welch ANOVA 报 eta-squared；Kruskal-Wallis 报 epsilon-squared `(H-k+1)/(N-k)`。检验报 statistic、df（Mann-Whitney 为 null）和 p；不把不显著解释为等效，不作因果结论。
- 多组默认 `--posthoc holm`，`none` 关闭，两组始终为 null。主检验 unavailable 时 posthoc 直接 unavailable+reason，不生成任何 p 值。Kruskal 后的 Holm/Bonferroni 对各对双侧 Mann-Whitney U 的原始 p 校正；one-way/Welch ANOVA 后的 Holm/Bonferroni 可用各对 Welch t。Tukey 只适用于普通 one-way ANOVA，且仅在当前 SciPy 提供 `scipy.stats.tukey_hsd` 时执行；Kruskal 或 Welch ANOVA 后明确 unavailable，不冒充 Games-Howell。

`scripts/stats_core.py` 是 Skill 自包含的精简适配版，分布尾概率、t 临界值、Welch df/ANOVA 和多重校正来自同工作区 `statistics-skill/scripts/stats.py` 的已测实现。t/F 分布和均值 CI 有标准库后备；Shapiro、Levene、Mann-Whitney、Kruskal 和 Tukey 的依赖边界如上。

### 图与报告

- 未指定 outcome/group 时：两个及以上数值列→前两列散点；一数值+分类→箱线；仅数值→直方图；仅分类→零基线计数条图。
- 指定 outcome/group 时：按请求画联合 complete-case 分组箱线图，最多 12 个观测组。
- 真实 PNG 300dpi + PDF、实际执行源码及 `stats_core.py` 副本、图注、调用记录、Markdown 报告和检查点。
- `stats.json` 与 `report.md` 同源。显式推断报告包含方法选择、假设状态、df/p、效应量、CI、联合 complete-case 口径、排除行、多重比较和不确定性。

**仍未实现**：自动多表 join、领域规则清洗、配对/重复测量检验、因果结论。未指定 outcome/group 时不自动做 Shapiro/Levene/t/ANOVA/非参数检验，成功结果也不强制包含推断。

## 精确命令：run/resume，最后 finalize

以下从 Skill 根目录执行；安装环境中的等价脚本路径为 `/skills/multistep-skill/scripts/pipeline.py`。

```bash
# CSV/TSV/JSON：描述统计，不自动推断。
python scripts/pipeline.py run \
  --case /input/case.json --data /input/data.csv \
  --work /app/work --output /app/output

# SQLite 单一用户表可自动选；多表时明确 --table。
python scripts/pipeline.py run \
  --case /input/case.json --data /input/study.sqlite3 --table measurements \
  --work /app/work --output /app/output

# 或一条只读查询；SELECT/WITH、单语句、mode=ro + query_only。
python scripts/pipeline.py run \
  --case /input/case.json --data /input/study.db \
  --query 'SELECT outcome, "group" FROM measurements WHERE outcome IS NOT NULL' \
  --work /app/work --output /app/output

# 显式独立组推断；--outcome/--group 必须成对。多组默认 Holm。
python scripts/pipeline.py run \
  --case /input/case.json --data /input/study.db --table measurements \
  --outcome score --group treatment --posthoc holm \
  --work /app/work --output /app/output

# resume 必须重复相同的数据选择和分析参数；参数变化会重跑而非错误跳过。
python scripts/pipeline.py resume \
  --case /input/case.json --data /input/study.db --table measurements \
  --outcome score --group treatment --posthoc holm \
  --work /app/work --output /app/output

# 最后显式 finalize；run/resume 不写 result.json。
python scripts/pipeline.py finalize \
  --case /input/case.json \
  --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

`--output` 是产物目录，不是 result 文件。`run` 重新执行五阶段；`resume` 比较输入路径、SHA256 和附加 options，并重算所有声明输出 SHA256。**只有检查点 status=complete 且输入、table/query、outcome/group/posthoc/design、输出哈希全部一致才跳过**。缺文件、篡改、源码或 `stats_core.py` 变化都会重跑。失败检查点写 `status=failed` 和原因，run/resume 返回非零并生成 partial 草稿。

普通 `read-data/field-align/profile/checkpoint/report` 也只写明确指定产物，不自动覆盖 `result.json`。独立 SQLite 读取示例：

```bash
python scripts/pipeline.py read-data /input/study.db --table measurements -o /app/work/data.json
python scripts/pipeline.py read-data /input/study.db --query 'SELECT * FROM measurements' -o /app/work/data.json
```

## 五阶段实际产物

```text
S1 import    raw_snapshot/<原文件>, aligned.json, field_map.json
S2 clean     clean.json, cleaning.json
S3 stats     stats.json（含 inference/inferential_tests；未请求时 inference=null）
S4 visualize output/analysis_figure.{png,pdf,py}, output/stats_core.py,
              figure_spec.json, caption, invocation
S5 report    output/report.md
              checkpoints/{import,clean,stats,visualize,report}.json
              checkpoints/manifest.json, work/result_draft.json
最后          finalize -> output/result.json
```

### S1 导入与字段对齐

- 原始文件先复制，之后从快照解析；`aligned.json.meta` 记录原 source、snapshot，以及 SQLite table/query。
- 记录行列数、字段 inferred_type、missing、unique、unit；单位未知标 `unknown(查字典)`。
- 空表、重复表头、不等长 JSON 列、缺 outcome/group 列或非法 SQL 直接失败，不猜修复。

### S2 清洗与行数影响

- 只标注常见文本缺失 token，不把 `-999` 等数值擅自当缺失；领域哨兵需字典依据。
- 重复行报告但保留；无任务依据不均值填充、不整行删除、不去重、不剔异常。
- `cleaning.json` 每步写 `rows_before/rows_after/rows_removed/rule/reason`。推断阶段的联合 complete-case 排除另行写入 `stats.json`，不会伪装成全局清洗删行。

### S3 统计

- SD 为样本 SD；Pearson r 使用每对字段自己的 complete-case 并写 n。
- 无显式 outcome/group：`inference=null`、`inferential_tests=[]`，相关 `p_value=null`。
- 有显式 outcome/group：`inference` 和 `inferential_tests[0]` 包含同一独立组结果；假设 unavailable、检验 unavailable 与成功状态严格区分。

### S4/S5 图与同源报告

- PNG 重读实测 dims/DPI/SHA256，PDF 检查文件头和 EOF；调用记录保留完整 table/query/outcome/group/posthoc 参数。
- 报告直接读取中间 JSON，不手敲另一套数字；生成后检查无 `{{...}}` 残留。

## 检查点、manifest 与恢复

每阶段 checkpoint 和 manifest 记录：

- `stage/status`：成功 complete，异常 failed。
- `inputs/outputs`：绝对路径、SHA256、bytes，数据类产物带 n_rows。
- import 的数据输入另带 `options.format/table/query`；stats/visualize/report 的源码输入另带 `options.design/outcome/group/posthoc`。即使 DB 文件字节未变，table 或 query 改变也不会错误跳过。
- 阶段级 `n_rows/rows_before/rows_after`；可视化阶段 n_rows 是实际绘制行数。
- manifest 的 `pipeline_status` 为 running/success/failed，能力边界随清单保存。

某阶段重跑后，后续阶段以其新产物 hash 决定是否可跳过；失败停止，不沿用旧 success。

## 独立报告数字回填

```bash
python scripts/pipeline.py report \
  --template /app/work/report.template.md \
  --data /app/work/stats.json \
  --out /app/output/report.md
```

优先精确 dotted key；仅当 leaf 唯一时允许简写。未解析 key、同 leaf 多候选、未闭合或残留 `{{...}}` 都会保留可见占位符、写 `filled:false`、`status=partial`、具体 `status_reason`，进程返回非零。

## result 草稿与 finalize 规则

草稿包括 case_id、显式状态、pipeline、analysis_request、data_summary、field_map、cleaning、statistics、figures、report、checkpoints、manifest、evidence 和 uncertainty。成功草稿不代表已 finalize。

`finalize` 最后执行并保证：

1. case_id 非空且草稿与 case 同值、同 JSON 类型；状态显式，非 success 必须有原因。
2. 校验可识别 output_contract 的 required/properties、required_fields、fields 或简单字段映射及已识别类型。
3. 所有引用的快照、统计、报告、manifest、checkpoint、图件等存在且非空；PNG/PDF 可重读，声明 dims/DPI 与实测一致。
4. success 必须有真实图、可读 report、无残留占位符和五个 complete 阶段；**无 analysis_request 时不要求推断**。
5. 有显式 outcome/group 时，必须有匹配的 `statistics.inference`，含设计、假设、检验、df/p 字段、效应量、各组 n/mean/SD/CI 和可核对的 complete-case 计数。假设或检验因依赖不可用而 unavailable 可以保留，但必须有原因；不得缺失整段结果或把 unavailable 伪报成功。
6. 任一失败写 partial + status_reason；原子写入后重读比较，再标 `finalization.reread_verified=true`。

finalize 之后不要再运行会改变声明产物的普通子命令；若有改动，必须重新生成草稿并再次 finalize。

## 本地测试

```bash
python -m unittest discover -s tests -v
```

实际运行 **20 项测试：19 项通过、1 项跳过**（`Ran 20 tests ... OK (skipped=1)`）；原 15 项全部通过。当前运行时没有 SciPy，因此真实 SciPy 的 U1 方向/epsilon² 用例明确跳过，已知 U/H 的对应 mocked 分支均实际通过。另有真实五阶段用例实际验证 null 效应字段报告、主检验 unavailable 时 posthoc 无 p 及 finalize 不强制效应量 CI。覆盖：原 CSV/JSON/SQLite 回归、真实 PNG/PDF/report/checkpoints、resume/finalize、参数检验参考值、rank-biserial 方向、Kruskal epsilon²、Kruskal 后 Mann-Whitney 校正和 Welch+Tukey 不适用。测试使用当前已有依赖，无需安装新包。
