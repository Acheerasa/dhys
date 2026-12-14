---
name: multistep-data-analysis
description: >-
  用可恢复的五阶段流水线把 CSV/TSV/JSON 原始表推进到统计、真实 PNG+PDF 和 Markdown 报告：
  原样快照与字段对齐、非破坏清洗、描述统计与 complete-case 相关、按类型绘图、同源报告。
  每阶段记录路径/SHA256/行数/状态，resume 仅跳过哈希匹配阶段，最后显式 finalize result.json。
---

# 多步骤数据分析（multistep-data-analysis）

核心是可重跑的证据链，而不是只生成一个结论或停在 profile/checkpoint。脚本提供**最小但真实的 run/resume**：五阶段顺序执行，任一阶段失败即停止并写 failed，后续阶段不能伪报完成。

## 已实现能力边界（必须如实说明）

`run/resume` 当前只支持：

- CSV/TSV/JSON；JSON 为行对象、`{"records":[...]}` 或等长列数组。
- 原样快照、字段类型/缺失/唯一值对齐；不猜单位，不自动多表连接。
- 非破坏清洗：标记文本缺失和重复，保留所有行，不自动插补、去重或异常剔除。
- 数值描述统计（n、缺失、均值、样本 SD、分位数、范围）和成对 complete-case Pearson r。
- 按数据类型自动选一张图：两个及以上数值列→前两列散点；一数值+分类→箱线；仅数值→直方图；仅分类→零基线计数条图。
- 真实 PNG 300dpi + PDF、实际执行源码副本、图注、调用记录、Markdown 报告和检查点。

**未实现**：runner 的数据库读取/连接、多表 join、领域规则清洗、自动 Shapiro/Levene/t/ANOVA/非参数检验、效应量或 CI、因果结论。独立 `read-data` 可做简单 SQLite 只读查询，但这不等于五阶段 runner 支持数据库。需要复杂统计时必须另行明确假设、实现并验证，不能把本 runner 描述成已完成这些功能。相关分析不自动检验、不自动给 p 值。

## 主路径：run/resume，最后 finalize

脚本：`/skills/weekly-skill/scripts/pipeline.py`。

```bash
python /skills/weekly-skill/scripts/pipeline.py run \
  --case /input/case.json --data /input/data.csv \
  --work /app/work --output /app/output

# 数据、case、源码或任一输入输出哈希变化时，只重跑受影响阶段；全部匹配才跳过。
python /skills/weekly-skill/scripts/pipeline.py resume \
  --case /input/case.json --data /input/data.csv \
  --work /app/work --output /app/output

# 所有阶段和人工补充完成后，finalize 必须最后执行；run/resume 不写 result.json。
python /skills/weekly-skill/scripts/pipeline.py finalize \
  --case /input/case.json \
  --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

`--output` 是产物目录，不是 result 文件。`run` 重新执行五阶段；`resume` 逐阶段比较本次输入与检查点输入的绝对路径和 SHA256，并重算所有声明输出的 SHA256。**只有检查点 status=complete 且输入、输出哈希全部一致才跳过**；缺文件、篡改、源码变化或输入变化都会重跑。失败检查点写 `status=failed` 和原因，run/resume 返回非零并生成 partial 草稿。

普通 `read-data/field-align/profile/checkpoint/report` 也只写其明确指定产物，**不自动覆盖 `/app/output/result.json`**。

## 五阶段实际产物

```text
S1 import    raw_snapshot/<原文件>, aligned.json, field_map.json
S2 clean     clean.json, cleaning.json
S3 stats     stats.json
S4 visualize output/analysis_figure.{png,pdf,py}, figure_spec.json, caption, invocation
S5 report    output/report.md
             checkpoints/{import,clean,stats,visualize,report}.json
             checkpoints/manifest.json, work/result_draft.json
最后          finalize -> output/result.json
```

### S1 导入与字段对齐

- 原始文件先复制到 `/app/work/raw_snapshot/`，之后只读快照。
- 记录原始来源、行列数、字段 inferred_type、missing、unique、unit。单位未知必须标 `unknown(查字典)`。
- 空表、重复表头、不等长 JSON 列或缺字段直接失败，不猜修复。

### S2 清洗与行数影响

- 默认只标注常见文本缺失 token，不把 `-999` 等数值擅自当缺失；领域哨兵需字典依据。
- 重复行报告但保留；无任务依据不均值填充、不整行删除、不去重、不剔异常。
- `cleaning.json` 每步写 `rows_before/rows_after/rows_removed/rule/reason`；本 runner 默认前后行数相同。

### S3 描述统计与相关

- `stats.json` 的 SD 明确为样本 SD；n<2 时为 null。
- 每对 Pearson r 只用该两列均非缺失且可解析的行，写 `complete_case_n`；零方差或 n<2 时 r=null 并给原因。
- `inferential_tests=[]`，`p_value=null`。没有设计和假设就不自动检验，不把相关当因果。

### S4 真实可视化

- 图型由实际字段类型选择；散点用两列 complete-case，箱线保留组内观测分布，直方图用非缺失数值，计数条图零基线。
- 不自动添加误差线、拟合线或显著性。PNG 重读实测 dims/DPI/SHA256，PDF 检查文件头和 EOF。
- `analysis_figure.py` 是实际执行的 pipeline 源码副本，`figure_invocation.json` 保存重跑命令；图注写明 n 和未绘制的统计标注。

### S5 同源报告

- `report.md` 的字段表、描述统计、相关和图注直接由中间 JSON 生成，不手敲另一套数字。
- 报告包含数据口径、清洗影响、统计表、图件引用、能力边界和不确定性；生成后检查无 `{{...}}` 残留。

## 检查点、manifest 与恢复

每阶段 checkpoint 和 manifest 记录：

- `stage/status`：成功为 complete，异常为 failed；不写虚假完成。
- `inputs/outputs`：每项绝对路径、SHA256、字节数；数据类产物带 n_rows。
- 阶段级 `n_rows/rows_before/rows_after`；可视化阶段 n_rows 是实际绘制行数。
- manifest 的 `pipeline_status` 为 running/success/failed，能力边界随清单保存。

恢复不是“看到文件就跳过”：输入hash、输出hash和 complete 状态三者缺一不可。某阶段重跑后，后续阶段以其新产物hash决定是否可跳过。

## 独立报告数字回填

只接受三个明确路径，不搜索模板、不猜数据或输出：

```bash
python /skills/weekly-skill/scripts/pipeline.py report \
  --template /app/work/report.template.md \
  --data /app/work/stats.json \
  --out /app/output/report.md
```

优先精确 dotted key；仅当 leaf 唯一时允许简写。未解析 key、同 leaf 多候选、未闭合或残留 `{{...}}` 都会：保留可见占位符、写 `filled:false`、`status=partial`、具体 `status_reason`，进程返回非零。绝不把残留模板报告为 `filled:true`。

## result 草稿与 finalize

草稿包括 case_id、显式状态、pipeline、data_summary、field_map、cleaning、statistics、figures、report、checkpoints、manifest、evidence 和 uncertainty。成功草稿不代表已 finalize。

`finalize` 最后执行并保证：

1. case_id 非空且草稿与 case **同值、同 JSON 类型**；状态必须显式，非 success 必须有原因。
2. 校验可识别 `output_contract` 的 required/properties、required_fields、fields 或简单字段映射及已识别类型。
3. 所有 path/report/manifest/checkpoint/stats 等引用产物存在且非空；PNG/PDF 可重读，声明 dims/DPI 与实测一致。
4. success 必须有真实图、可读 report 且无残留占位符，并且 import/clean/stats/visualize/report 五阶段全部 complete。
5. 任一失败写 partial + status_reason，绝不默认 success；原子写入后重读比较，再标 `finalization.reread_verified=true`。

只有 `finalize` 写 `/app/output/result.json`。finalize 之后不要再运行会改变声明产物的普通子命令；若有改动，必须重新生成草稿并再次 finalize。

## 输出前硬门

1. 五阶段按序真实完成；manifest/checkpoint 的输入输出路径、SHA256、行数和状态可复核。
2. resume 跳过项确实全部hash匹配；任何失败没有标 complete。
3. 清洗无静默删除/插补；统计相关 complete-case n 正确，无无依据自动检验。
4. 图按数据类型选择，PNG/PDF/代码/图注真实存在，PNG 300dpi 实测一致。
5. 报告与 stats/figure 同源，无未解析或歧义占位符。
6. case_id、合同字段、产物引用与阶段状态经最后的 finalize 验证；失败诚实 partial。

## 本地测试

```bash
python -m unittest discover -s tests -v
```

测试用临时小 CSV 跑通 run 和 finalize，PIL 验证 PNG、检查 PDF/绘图代码/报告，检查五阶段路径/hash/行数；resume 全匹配跳过并在 stats 被篡改后重跑；未解析和歧义占位符均 partial；报告残留占位符使 finalize 失败。无需安装依赖。
