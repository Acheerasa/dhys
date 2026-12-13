---
name: multistep-data-analysis
description: >-
  把一条科研数据分析任务从原始表推进到可交回的报告：在同一环境里串通导入与字段对齐、
  清洗与异常处理、统计分析与假设校验、可视化与图表选型、报告生成与数字回填五段，
  每段落检查点并记录行数/口径影响，保留可重跑的证据链（日志、版本、随机种子、中间产物），
  失败可从最近检查点回退续跑。当任务需要多步骤数据分析、端到端分析编排、报告生成或
  数字回填时使用。
---

# 多步骤数据分析 Agent（multistep-data-analysis）

把"一批原始表格 + 一句需求"变成"能放进组会材料的报告"，关键是**五段在同一环境里串通、每段可复算、证据链可重跑**。

科研人员交给 Agent 的不是一道干净编程题，而是：这份实验记录里缺失值和重复记录怎么处理、几个分组有没有差异、结果该画成什么图、最后给一份说明。任何一段口径走偏，后面数字和图形就整体失真；只剩一个结论和一张截图、说不清洗掉了多少行、失败只能从头再来——这样的产出进不了科研流程。

## 运行时工具优先（主路径，必读）

Harbor 运行时内置 `scientific-python`（Python + NumPy/Matplotlib/SciPy）、`pdf-text-tool`、`pdf-render-tool`、`ocr-tool`、`latex-compiler`、`office-renderer`、`font-discovery`。**主路径用 `scientific-python` 跑脚本**；脚本失败就跳过，用推理完成并写证据，绝不空输出。图与可编辑产物必须真实生成到 `/app/output/`。

## 何时使用

- 任务要求多步骤数据分析、端到端编排、清洗→统计→出图→报告，或数字回填。
- 输入有 `/input/case.json`、`/input/task.md`，材料含数据表/SQLite 数据库、数据字典。

## 输入约定（Harbor runtime）

- `/input/case.json`：`case_id`、材料路径、任务要求、`output_contract`。
- `/input/task.md`：任务说明。
- 材料：数据表（CSV/JSON）或 SQLite 数据库、数据字典。
- 工作目录 `/app/work`（中间产物、检查点、快照），最终产物 `/app/output/`（结果、图、报告、`result.json`）。

**先读 `case.json`、`task.md`、数据字典，再动数据。** 实际输入文件与字典是唯一事实依据。

## 五段流水线（按序执行，每段落检查点）

```
S0 读边界与语义 ─► S1 导入与字段对齐 ─► S2 清洗与异常 ─► S3 统计与假设 ─► S4 可视化 ─► S5 报告与数字回填
    │                 │                  │               │                │              │
  case/task/字典     field_map.json    clean.json      stats.json       figures/       report.md
                                                                                       + result.json
```

**每段产物落盘到 `/app/work/checkpoints/`**，写 `checkpoints.json` 记录：阶段名、输入、输出、规则、行数/列数变化、耗时、版本。失败时从最近检查点续跑，不从头重做。

### S1 导入与字段对齐

- 读所有相关表/库（SQLite 用 `sqlite3`，多表用主键/外键关联），记录来源、版本、行数列数。
- **字段对齐**：逐字段产出 `field_map`（原始名 → 规范名/语义/类型/单位/分类水平）；识别字段名不一致、类型混淆（数值存成文本）、单位量纲差异、跨表主键对不齐；不猜测，写 `uncertainty`。
- 原样快照到 `/app/work/raw_snapshot/`，后续只处理副本。

### S2 清洗与异常（记录行数影响，不静默）

- 缺失值：按字典区分哨兵；只标注或写明删除依据，**不均值填充、不整行删了不说**。
- 异常值：物理上下限 + 分布诊断；剔除写理由。
- 重复：主键 + 近似归一去重，保留依据。
- **每步记录 `rows_before`/`rows_after`/`rule`/`reason`**，产出清洗后的表 + 影响日志；换一份同结构数据也能照规则跑。

### S3 统计分析与假设校验

- 描述统计：n、中心、离散、分位数、形态，标口径与单位。
- **假设先行**：连续结局每组 Shapiro-Wilk 正态性（n<5000）+ Levene 方差齐性，记录 p 与结论。
- **选方法**：两组 t/Welch/Mann-Whitney，配对 t/Wilcoxon，多组 ANOVA/Kruskal-Wallis，分类卡方/Fisher，相关 Pearson/Spearman；**三组不塞 t 检验、非正态小样本不套参数法**。
- **效应量 + CI**：Cohen's d/Hedges' g/η²/Cramér's V，附大小判定与区间。
- **多重比较**：Tukey HSD / Holm / Bonferroni，写清校正。
- 产物 `stats.json`：统计量、自由度、p 值、效应量、区间、方向、假设结论、方法选择依据。

### S4 可视化与图表选型

- 按数据类型与目的选图型并写理由，**写明不推荐图型的原因**（无序分类不画饼图、时间序列不画并列柱、连续量比较基线从 0 起）。
- 编码：位置/长度给关键量、颜色给类别、**不用面积/角度编码数值**、对数轴必标注。
- 误差线写清 **SD/SEM/CI** + 样本量；显著性标方法 + 校正。
- 配色色盲安全（Okabe-Ito）+ 灰度检查；导出矢量 PDF（字体嵌入）+ PNG 300dpi，尺寸匹配栏宽。
- 图上每个元素与源数据**逐元素核对一致**。

### S5 报告生成与数字回填

- 生成 `report.md`（或按 `output_contract` 指定格式）：正文、表格、图同源，数字从 `stats.json` 回填，**不手敲**。
- 报告含：数据口径、清洗规则与影响、统计结论（p + 效应量 + CI）、图件引用、剩余不确定性与人工确认项、版本与口径说明。
- 可更新：改 `stats.json` 或图 → 报告数字/引用同步更新，保持同源。

## 证据链与可复现

- `checkpoints.json`：每段输入/输出/规则/行数变化。
- `logs/`：每段命令、脚本、随机种子、依赖版本（`python`/`scipy`/`matplotlib` 版本）。
- `raw_snapshot/`：原始数据快照。
- 结论里的每个数字都能从 `stats.json` 追溯到清洗后的表和原始快照。

## 异常处理

| 情况 | 处置 |
|---|---|
| 空表/列缺失/类型不符 | `status=unable_to_judge` 或 `partial`，说明缺什么，不猜 |
| 数值存成文本 | 先解析，失败标 `parse_error` |
| 缺失/异常/重复 | 只标注或写删除依据，记录行数影响 |
| 除零/组内方差为 0 | 不做该检验，标 `degenerate` |
| 正态性/方差齐不满足 | 改非参数或 Welch，写清 |
| 多重比较 | 校正并写方法 |
| 类别过多/中文字体缺失 | 分面或 `font-discovery` 定位，找不到标 `uncertainty` |
| 数据库连接失败/权限不足 | `status=unable_to_judge`，说明缺什么 |
| 某段失败 | 从最近检查点续跑，不从头重做 |

## 输出契约（result.json）

字段以 `case.json` 的 `output_contract` 为准，同时尽量给出：

```json
{
  "case_id": "<原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<非 success 必填>",
  "pipeline": ["import", "clean", "stats", "viz", "report"],
  "data_summary": {"source": "...", "n_rows": 150, "n_cols": 5},
  "field_map": [{"raw": "sep_len", "name": "sepal_length", "type": "continuous", "unit": "cm"}],
  "cleaning": {"rows_before": 150, "rows_after": 150, "steps": [{"rule": "...", "rows_removed": 0, "reason": "..."}]},
  "statistics": {"test": "one-way ANOVA", "p": 0.002, "effect_size": {"type": "eta-squared", "value": 0.1}, "assumptions": {"normality": "...", "variance": "..."}},
  "figures": [{"path": "/app/output/fig1.png", "format": "PNG", "dpi": 300}],
  "report": {"path": "/app/output/report.md", "numbers_from": "stats.json"},
  "checkpoints": [{"stage": "clean", "rows_after": 150, "status": "ok"}],
  "evidence": [{"claim": "p=0.002", "source": "stats.json -> scipy f_oneway"}],
  "uncertainty": [], "unreported": [], "conflicts": [], "change_log": []
}
```

- **部分完成也先落盘**，诚实标注，再增量改进（预算 64 请求 / 900 秒 / 16384 tokens）。

## 输出前硬门（缺一即 partial）

1. **五段串通**：导入→清洗→统计→出图→报告在同一环境跑完，中间产物齐全。
2. **行数影响记录**：清洗每步写 `rows_before`/`rows_after`/`rule`/`reason`，不静默丢数据。
3. **假设先行**：组间比较前做了正态性 + 方差齐性并记录。
4. **方法匹配 + 效应量 + CI**：检验方法与分布/组数/配对/方差齐匹配；有效应量与区间，不止 p 值。
5. **图上数值与源数据一致**：逐元素核对。
6. **报告同源**：正文数字/表格/图从 `stats.json` 回填，可回算。
7. **证据链可重跑**：`checkpoints.json` + `logs/` + 快照 + 种子/版本齐全。
8. **诚实**：字段与 `output_contract` 一致，缺失/异常/失败不静默。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、数据字典，用真实数据路径。
- [ ] 字段映射齐全，类型/单位/主键对齐问题已识别并记录。
- [ ] 清洗每步记录行数与分布影响，无静默删除或插补。
- [ ] 假设检验先行，方法匹配，效应量 + CI + 多重比较校正齐全。
- [ ] 图表选型有据，误差线/显著性/色标与源数据一致。
- [ ] 报告数字同源可回算，含口径、版本、不确定性。
- [ ] 检查点、日志、快照、种子/版本齐全，可重跑。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态诚实。
