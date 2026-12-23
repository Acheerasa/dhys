# 清洗参考资源（可复用）

本文件是 `scientific-data-cleaner` 的稳定参考，供 Agent 在清洗时直接套用，避免每次重新推导。

## 1. 数据字典最小字段（读字典时逐字段提取）

对数据字典里的每个字段，务必记录以下内容；字典没给的项标"未提供"，不臆造：

| 字典项 | 含义 | 用途 |
|---|---|---|
| field_name | 数据表中的原始列名 | 定位列 |
| display_name | 规范中文/英文名 | 结果表与报告用名 |
| meaning | 字段语义（测的是什么） | 判断规则依据 |
| data_type | numeric / text / date / categorical | 决定解析方式 |
| unit | 量纲单位（如 mg/L、μg/mL、℃） | 单位换算与异常判断 |
| value_range | 物理上下限 [min, max] | 硬异常判据 |
| missing_sentinels | 该字段的缺失哨兵值 | 缺失值识别 |
| qc_rule | 该字段的 QC 规则（如"不得为负""<LOD 记 <0.01"） | 逐字段校验 |
| primary_key | 是否主键 | 去重 |

## 2. 常见缺失哨兵值

缺省普通缺失只有 `空串 / 纯空格 / JSON null`。`NA / N/A / NaN / null / None / nil / - / . / n.d. / nd / nq` 都可能是真实文本，`-999 / -9999 / 9999` 也不是全局缺失值；所有非空白缺失哨兵只有在该字段字典的 `missing_sentinels` 明确列出时才按缺失处理。`<LOD / <数值边界 / 未检出 / 低于检出限` 为 censored；`未检测 / 未报告` 为 not_measured。

处置原则：**先分类、后标注、不插补**。

- 真值 0：`0` / `0.0` → 保留，不是缺失。
- `<LOD`：保留原始边界表达，标 `status=<LOD`，不改成 0、不改成 LOD 的一半。
- 未检测/未报告：标 `status=not_measured`、`missing=true`、`censored=false`，与 <LOD 分开统计。
- 录入缺失：标 `missing=true`。

## 3. 常见无损单位换算因子（换算必须留映射，不静默丢精度）

| 原单位 | 目标单位 | 因子 | 备注 |
|---|---|---|---|
| mg/L | μg/mL | 1 | 等量 |
| μg/mL | mg/L | 1 | 等量 |
| g/L | mg/mL | 1 | 等量 |
| g | mg | 1000 | |
| mg | μg | 1000 | |
| μg | ng | 1000 | |
| kg | g | 1000 | |
| mol/L (M) | mmol/L (mM) | 1000 | |
| mmol/L (mM) | μmol/L (μM) | 1000 | |
| % | ‰ | 10 | |
| h | min | 60 | |
| min | s | 60 | |
| d | h | 24 | |

换算记录必须含：字段、原值、原单位、新值、新单位、因子、影响行数；中间计算用全精度，四舍五入只做显示层。

## 4. 常见编码/存储故障与修复

| 故障 | 示例 | 修复 |
|---|---|---|
| UTF-8 被当 Latin-1 读 | `Âµg` → `µg`、`â€“` → `–` | `clean.py fix-encoding` |
| 千分位逗号 | `1,234.5` | 去逗号后解析 |
| 科学计数法 | `1.2e-3` | 解析为 0.0012 |
| 括号负号 | `(12.3)` | 解析为 -12.3 |
| 百分号 | `12.3%` | 原始解析为数值 12.3、`raw_unit=%`；只有显式目标为 fraction 时才乘 0.01 |
| 数值混单位文本 | `2.3 mg/L` | 拆数值与单位，分别记录 |
| 错误分隔符 | 制表符写成逗号 | `clean.py infer` 自动探测 |

## 5. 质量报告字段级清单（数字必须与结果表一致）

每个字段至少报告：缺失数、缺失率、censored 数、异常数（`run/execute` 仅按显式 `value_range`）、重复组、转换条数、处理动作、影响行号；并给 `raw/cleaned/dropped/merged` 总账，满足 `raw = cleaned + dropped + merged`。字段转换数只计清洗表中仍保留的源行，完整转换日志保留全部被处理源行。`cell_audit` 逐单元格保留原值、清洗值、状态、原/源/目标单位、解析或转换错误和异常标记。无原始表或日志可算的项写 `unreported`。

## 6. 去重与最终写入门

- 所有键列必须存在；任一键空白或命中显式缺失哨兵的记录不自动合并。键比较缺省精确匹配，只有显式 `normalize=true` 才做空格/大小写/全半角归一；未显式给 `keep=first/last/most_complete` 时只报告重复组。跨表、近似归一和保留规则均不能靠默认猜测。
- 普通诊断命令只写 `/app/work` 中间产物；最终命令固定为 `python scripts/clean.py finalize --case /input/case.json --draft /app/work/result_draft.json --output /app/output/result.json`。显式 JSON 工作单也可用 `python scripts/clean.py execute --workorder /app/work/executable_workorder.json` 串起 run、草稿和同一 finalize 门，详见 `examples/README.md`。草稿必须显式提供合法 `status`（`success`/`partial`/`unable_to_judge`/`refused`）；缺失或非法时为 `partial` 并写具体 `status_reason`，不能默认 `success`。缺必填字段、核心结果空值或必需产物时也为 `partial`，未知契约记 `unmapped`。`uncertainty`/`unreported`/`conflicts`/`change_log`/`warnings`/`limitations` 等诊断字段允许用 `[]` 或 `{}` 表示无发现，其他核心结果字段不得为 `null`、空串、空数组或空对象。
