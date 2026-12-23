---
name: multistep-data-analysis
description: >-
  用可恢复五阶段流水线把 CSV/TSV/JSON 或 SQLite 原始数据推进到统计、真实 PNG+PDF 和 Markdown 报告。
  execute 一键 run+finalize；run/resume 保留显式 finalize。输入哈希和 table/query/outcome/group/posthoc
  关联到各阶段，报告、统计、图和 joint complete-case 在 finalize 时重新核对，不可用推断不生成假 p。
---

# 多步骤数据分析

目标是把原始数据可靠推进到 `/app/output/result.json`，而不是停在 profile、图或草稿。五阶段依次为 **import → clean → stats → visualize → report**；失败即停止并保留 partial 原因。

## 主命令：execute 一次完成运行和 finalize

先读 `/input/case.json`、`task.md` 和数据字典，使用实际发现的数据路径。以下是平台安装路径；本地从 Skill 根目录运行时把脚本路径换成 `scripts/pipeline.py`。

**CSV/TSV/JSON 主命令（描述统计，不自动做组间推断）：**

```bash
python /skills/weekly-skill/scripts/pipeline.py execute \
  --case /input/case.json --data /input/data.csv \
  --work /app/work --output /app/output
```

**SQLite 主命令（多表数据库明确选择一个用户表）：**

```bash
python /skills/weekly-skill/scripts/pipeline.py execute \
  --case /input/case.json --data /input/study.sqlite3 --table measurements \
  --work /app/work --output /app/output
```

SQLite 只有一个用户表时可省略 `--table`。需要明确提取时，用一条只读 `--query 'SELECT ...'` 替代 `--table`，不要同时给两者。数据库先复制到 `work/raw_snapshot/`，再从快照以 `mode=ro + query_only` 读取。

`execute` 等价于完整 `run` 后校验并写 `/app/output/result.json`，避免漏掉 finalize。成功退出码为 0；失败会尽量写 `status=partial` 和具体 `status_reason`，不会保留旧 success 冒充本次结果。

### 何时显式 outcome/group

**只有题目要求独立组比较，且已确认结果列、分组列及独立设计时，才在上述任一主命令末尾同时加入：**

```bash
--outcome score --group treatment --posthoc holm
```

- 两参数必须成对；缺失列、同列、只给一个、paired/repeated-measures 均明确失败。
- 未给时不自动做 Shapiro/Levene/t/ANOVA/非参数检验，`inference=null`，这仍是合法成功结果。
- 多组默认 Holm，`--posthoc none` 关闭；也可选 Bonferroni 或适用时的 Tukey。两组无 posthoc。
- 推断和显式分组箱线图共用原始行的 **joint complete-case**：排除 group 缺失或 outcome 非有限/不可解析的行，记录零基 row_index、原值和原因。
- 不自动插补、去重、剔异常，不支持自动多表 join、配对/重复测量或因果结论。

若 `output_contract` 另有草稿中没有的必填字段，先在 `/app/work/result_draft.json` 补入真实内容，再执行下面的 `finalize`；不要编造字段值。

## 兼容命令：run / resume / finalize

```bash
# run 只生成五阶段产物和 result_draft.json，不写 result.json。
python /skills/weekly-skill/scripts/pipeline.py run \
  --case /input/case.json --data /input/study.sqlite3 --table measurements \
  --outcome score --group treatment --posthoc holm \
  --work /app/work --output /app/output

# resume 必须重复相同数据选择和分析参数；只跳过完全匹配的阶段。
python /skills/weekly-skill/scripts/pipeline.py resume \
  --case /input/case.json --data /input/study.sqlite3 --table measurements \
  --outcome score --group treatment --posthoc holm \
  --work /app/work --output /app/output

# run/resume 后必须显式 finalize。
python /skills/weekly-skill/scripts/pipeline.py finalize \
  --case /input/case.json --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

## 五阶段产物与统计边界

| 阶段 | 实际产物与行为 |
|---|---|
| import | 原文件快照、`aligned.json`、`field_map.json`；字段类型/缺失/唯一值，不猜单位 |
| clean | `clean.json`、`cleaning.json`；标记文本缺失和重复但保留所有行，逐步记录行数 |
| stats | `stats.json`；数值描述、成对 complete-case Pearson r（不自动给 p），可选独立组推断 |
| visualize | `analysis_figure.png` 300dpi、PDF、实际源码、图注、invocation 和 `figure_spec.json` |
| report | `report.md` 直接读取中间 JSON；最后由 finalize 生成 `result.json` |

显式独立组分析给出各组 n/mean/样本 SD/均值 95% CI、假设状态、检验 statistic/df/p 和效应量。无 SciPy 或样本量不适用时假设为 `unavailable`，不当作通过；无法选择或执行检验时 `p=null` 且给原因，posthoc 不生成 p。

Student/Welch t 用 Hedges' g 及近似 CI；Mann-Whitney 用 `2*U1/(n1*n2)-1` 的 rank-biserial correlation（CI 未实现则 null）；ANOVA 用 eta²，Kruskal-Wallis 用 epsilon²。Kruskal 后 Holm/Bonferroni 对 pairwise Mann-Whitney 校正并报告同样的 rank-biserial effect；普通/Welch ANOVA 后 pairwise Welch t 报 Hedges' g。Tukey 仅用于普通 one-way ANOVA，绝不冒充 Welch 后的 Games-Howell。

## resume 与 finalize 的硬校验

- 每阶段记录输入/输出绝对路径、SHA256、bytes、行数和状态。import 将 `format/table/query` 关联到数据输入；stats/visualize/report 将 `design/outcome/group/posthoc` 关联到分析输入；visualize/report 还绑定 case/data 实际依赖和 output 目录，换输出目录不会复用旧图或报告。
- resume 只有检查点 complete、所有输入和 options 匹配、所有声明输出重算 SHA256 一致才跳过。数据字节相同但 query/table 或 outcome/group 改变也会重跑下游。
- finalize 重读五个 checkpoint 和 manifest，重算输入/输出哈希；绑定草稿统计到 `report.numbers_from` 的 stats.json，绑定报告、图和 figure_spec 到对应阶段输出。
- 显式推断必须满足：图 `n_plotted == inference.n_complete`，图各组顺序/n 与统计一致；`n_input=n_complete+n_excluded`，排除数与排除行一致。
- output_contract 必填字段/类型、case_id 同值同 JSON 类型、PNG/PDF 实测、报告无 `{{...}}` 均校验。任意 stats/report/图篡改、假 p、占位符或缺阶段会转 partial 并非零退出。

更多字段规则、独立回填命令和方法说明见 `references/pipeline-reference.md`。

## 本地验证

```bash
python -m unittest discover -s tests -v
```

当前实测 **25 项：24 通过、1 跳过**；跳过项需要真实 SciPy，mocked 非参数分支已测试。覆盖真实 SQLite 五阶段、execute 一键 finalize、resume 参数及输出目录关联、报告/图/joint n 一致、任意数字篡改与占位符失败、不可用推断无假 p、非参数 posthoc effect 和统计参考值。无安装步骤。
