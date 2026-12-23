---
name: scientific-data-cleaner
description: >-
  对科研数据表做可复核、可复跑的清洗与质量报告：先读数据字典与清洗工作单，
  再按字段级规则处理缺失值、异常值、重复记录、格式与单位转换，最后生成与结果表
  逐字段一致的数据质量报告。缺失/无效源值只标注不插补，不推断总体统计。当任务
  需要清洗科研数据、识别重复、单位换算、修复编码、生成数据质量报告或运行平台
  给定的科研数据清洗案例时使用。
---

# 科研数据清洗与处理（scientific-data-cleaner）

把一份"很脏"的科研数据表，变成**可直接支撑下游统计、且每一步都能被复核**的干净结果。本 Skill 围绕五个处理目标工作：

- **缺失值**：区分「未检测」「低于检出限（<LOD）」「录入缺失」「真值 0」四种，按字段语义选择"标注"或"保留原值"策略；**绝不**用均值/中位数/前向填充去插补缺失或无效源值。
- **异常值**：先按数据字典给出的物理上下限（量纲合理区间）判硬异常；只有工作单明确要求时才做分布诊断（IQR/稳健 z）；给出"保留/剔除/盖帽"的依据，**默认只标注不静默删除**。
- **重复记录**：按字典/工作单指定的真实主键识别重复；只有显式 `normalize=true` 才归一化大小写/空格/全半角，只有显式 `keep` 才合并；跨表或近似重复不得在规则外推断。
- **格式与单位转换**：处理编码乱码、分隔符、日期时区、数值与文本混排、科学计数法、单位换算与有效位；转换**可逆或留有映射表**，不静默丢精度。
- **数据质量报告**：生成字段级问题清单（缺失率、异常条数、重复组、转换记录、处理动作与影响范围），**报告数字必须与清洗后结果表对得上**。

判断做没做对，不看代码行数，只看三件事：**每个字段的处理有明确规则和依据**、**清洗后的数据能直接支撑下游统计**、**整个过程能按记录复跑并逐字段核对**。

## 运行时工具优先（主路径，必读）

Harbor 运行时已内置 `scientific-python`（跑 Python，含 NumPy/Matplotlib）。**主路径用 `scientific-python` 执行清洗脚本**；`scripts/*.py` 是**纯标准库**的确定性助手，无第三方依赖，应当总是能运行。

`scripts/*.py` 是确定性助手。`infer`、`report`、`outliers`、`dedup`、`fix-encoding` 只向 stdout 或显式指定的 `/app/work` 中间文件写诊断，**不会自动创建或覆盖 `/app/output/result.json`**；失败时 CLI 返回非零，不伪写成功状态。最后只能由 `finalize` 校验草稿并写最终 `result.json`：

```bash
python scripts/clean.py finalize --case /input/case.json --draft /app/work/result_draft.json --output /app/output/result.json
```

`finalize` 原样复制 `case_id`，草稿必须显式提供合法 `status`：`success`/`partial`/`unable_to_judge`/`refused`；缺失或非法时写 `partial` 与具体 `status_reason`，绝不默认成功。它按可识别的 `output_contract` 检查必填顶层字段、空值与显式声明的必需产物；`uncertainty`/`unreported`/`conflicts`/`change_log`/`warnings`/`limitations` 等诊断字段可用 `[]` 或 `{}` 明确表示无发现，其他核心结果字段仍不得为 `null`、空串、空数组或空对象。其他校验问题会写成 `partial` 和 `status_reason`，未知契约形态记入 `unmapped`/`uncertainty`，写入后重读核验。校验为 `partial` 或其他非成功状态时退出码非零。可识别字段声明为字符串数组，或对象的 `required`/`required_fields`/`fields`（也支持 JSON Schema `properties`）；必需产物用 `required_artifacts`/`artifacts` 路径数组显式声明，相对路径以最终 `result.json` 所在目录解析。其他形态不猜测。

## 何时使用

- 任务要求清洗、去重、单位换算、编码修复、生成数据质量报告，或对科研数据做多步骤处理。
- 输入中有 `/input/case.json`、`/input/task.md`，材料里给出真实数据表、数据字典、清洗工作单。

## 输入约定（Harbor runtime）

- `/input/case.json`：案例标识（`case_id`）、材料路径、任务要求与 `output_contract`（输出字段契约）。
- `/input/task.md`：任务说明。
- 材料（以 `case.json`/`task.md` 实际路径为准，不要假设文件名）通常包含：
  - 数据表：CSV/TSV/XLSX/JSON 转录的汇总表，**可能带注入的存储/编码故障**（乱码、错误分隔符、值存成文本、缺失哨兵值）。
  - 数据字典（dictionary）：字段名 → 语义、量纲、单位、取值范围、QC 规则。
  - 清洗工作单（workorder）：组织方明确要求的清洗步骤与顺序。
- 工作目录 `/app/work`，最终产物写入 `/app/output/`。

**先读 `case.json`、`task.md`、数据字典、清洗工作单，再动数据表。** 实际输入文件与字典是唯一事实依据；不依据错误的领域标签补造数据，不用领域常识代答。

## 核心流程（按序执行，可回退重跑）

1. **读边界与语义**：读 `/input/case.json` 与 `/input/task.md`，确定数据表路径、字典路径、工作单路径、`output_contract` 字段。**先读字典**，逐字段记录：原始名、含义、单位、类型（数值/文本/日期/分类）、物理上下限、允许的缺失哨兵、QC 规则。
2. **读工作单**：工作单里写明的步骤**逐条照做、顺序不跳**；工作单没写的只能诊断并建议，**不得自动改值、换算、删行或合并**。确实需要附加处理时先取得明确规则依据，再记入 `change_log`。
3. **原样快照**：先把原始数据表完整复制到 `/app/work/raw_snapshot/`（含原文件名与 SHA256），任何处理都不覆盖原始文件；所有改动只作用于副本。
4. **结构化读入**：用 `scripts/clean.py infer <数据表> -o /app/work/table.json` 自动检测编码/分隔符，解析成行列结构；脚本失败就用 `scientific-python` 直接读，或手工解析。
5. **逐字段清洗**：按下面「五类处理规则」逐字段执行，每处改动写进 `change_log`（字段、原值、新值、规则、理由、影响行数）。
6. **质量报告**：按「数据质量报告」生成字段级问题清单，**逐项数字来自清洗日志与清洗后结果表**（缺失率、异常条数、重复组、转换条数），不一致就重算；无法从现有数据计算的项目写 `unreported`，不补造数字。
7. **草稿与最终落盘**：先把草稿写为 `/app/work/result_draft.json`，再执行上面的精确 `finalize` 命令；或用显式 JSON 工作单的 `execute` 自动串起这些步骤。只有 `finalize`（含 `execute` 内部调用）写 `/app/output/result.json`。清洗表另存 `/app/output/cleaned_data.csv`（或按契约要求的格式）。

可用明确规则 JSON 端到端执行（只执行规则中声明的字段转换、QC 标注和去重保留规则）：

```bash
python scripts/clean.py run /app/work/raw_copy.csv --rules /app/work/cleaning_rules.json --cleaned /app/output/cleaned_data.csv --report /app/work/quality_report.json -o /app/work/run_summary.json
```

规则示例：`{"field_rules":{"conc":{"data_type":"numeric","source_unit":"g","target_unit":"mg","missing_sentinels":[9999],"value_range":[0,2500]}},"dedup":{"keys":["sample_id"],"keep":"first","normalize":false}}`。`target_unit` 是显式换算指令；只有 `source_unit` 而无 `target_unit` 时不会换算。`value_range` 是换算后（未换算则原始数值尺度）的物理 QC 闭区间，越界只标注、不改值；`run` 不自动做 IQR/MAD。`dedup.keep` 省略时只报告重复、不合并，`normalize` 缺省为 `false`。

若 Agent 已把实际案例的明确工作单**忠实转录**为可执行 JSON（不是自动猜自然语言规则），用一条命令完成 `run → result_draft.json → finalize`，减少漏落盘步骤：

```bash
python scripts/clean.py execute --workorder /app/work/executable_workorder.json
```

可执行工作单必须显式给出 `case/input/rules/cleaned/report/draft/result` 七个路径及 `result_base`（含案例特定契约字段和显式 `status`）；相对路径以工作单所在目录解析。命令从实际运行报告生成 `cleaned_table/quality_report/cell_audit/change_log/conversion_log/run_summary`，保留 `result_base` 的其他字段，再调用同一个 `finalize` 门。输出路径不得覆盖 case/input/rules，且四个产物路径必须不同；显式单位换算不可用时保留原值、记 `uncertainty` 并把 `execute` 降为 `partial`。最小输入文件、完整命令和**示意输出**见 `examples/README.md`；示例不是正式案例答案。

## 五类处理规则（逐字段执行，写依据）

### 1. 缺失值：先分类，后处置，不插补

- 用字典逐字段区分哨兵值：脚本**缺省只把空串/纯空格/JSON null 判为普通 missing**；`NA`/`N/A`/`NaN`/`null`/`None`/`ND`/`NQ`/`-`/`.` 等非空白字符串以及 `-999`/`-9999`/`9999` 等数字，只有该字段 `missing_sentinels` 明确声明时才判缺失，否则原值保留，文本字段不误报 missing，数值字段无法解析时标 `parse_error`。`<LOD`、数值上界表达如 `<0.01`、`未检出`/`低于检出限` 是 censored；`未检测`/`未报告` 是 not_measured，二者均不与普通 missing 混计。
- 分类：
  - **真值 0**：数值 0 或字符串 "0"/"0.0"，不是缺失，保留。
  - **低于检出限（<LOD）**：`<LOD`、`<0.01` 等带 `<` 的边界表达，保留原始表达并加 `status=<LOD`，不改成 0、不改成 LOD 的一半。
  - **未检测/未报告**：字典声明该值"未测"，标 `missing=not_measured`，保留占位。
  - **录入缺失**：真正的空/哨兵，标 `missing=true`。
- **绝不插补**：不用均值、中位数、众数、前向/后向填充、或模型预测去填缺失或无效源值；需要时只按字典"是否可计算"给出派生字段并注明派生依据。

### 2. 异常值：先物理边界，后分布诊断，只标注

- 硬异常：把字典给出的物理上下限显式转录为 `value_range` 或 `min/max`；越界值 → `outlier=physical`，保留原值并在 `cell_audit`/日志标状态。区间有 `target_unit` 时按换算后数值判定，否则按原始数值尺度判定。
- 软异常：只有工作单明确允许分布诊断时，才用 `scripts/clean.py outliers` 做 IQR（1.5×IQR）或稳健 z（MAD）诊断 → `outlier=distribution`；`run/execute` 不会自行添加此步骤。
- 处置默认**标注不删除**：加 `outlier_flag` + `reason`（真实高值/加样失误/录入错误/单位错误）。确需剔除或盖帽（winsorize）时，必须在 `change_log` 写明理由，并在报告中说明影响范围。
- **单位错误是常见假异常**：先按字典核对单位，把"一处 mg/L、一处 μg/mL"先换算对齐，再判异常，避免把单位不一致误判为异常。

### 3. 重复记录：先主键，后近似归一

- 主键：从字典/工作单确定真实主键；所有指定键列必须实际存在，否则命令失败。任一主键值为空或命中该字段显式缺失哨兵的记录不自动合并，保留并记录其重复状态无法判定。
- 近似重复：主键比较缺省为精确匹配；只有工作单明确给出 `normalize=true`（CLI 为 `--normalize`）时，才对主键去首尾空格、统一大小写、全半角并分组。不得自行做跨表对齐或模糊匹配。
- 保留哪一条：必须由工作单或显式 `--keep first|last|most_complete` 决定；未给保留规则时 `dedup` 默认 `report_only`，一行不删。合并日志记录源 CSV 行号（表头为第 1 行）、原始行索引、保留行和规则。

### 4. 格式与单位转换：无损、可逆、留映射

- 编码：乱码按"常见 GBK/UTF-8/Latin-1 混淆"修复（如 `Âµg`→`μg`），用 `scripts/clean.py fix-encoding`；修不了的保留原文并标 `uncertainty`。
- 数值解析：处理合法千分位（含 `1,234.5 mg`）、科学计数法、括号负数与前后空格；`run/execute` 的 `cell_audit` 对每个清洗后单元格保留 `source_row/field/raw_value/value/status/raw_unit/source_unit/target_unit/parse_error/error/outlier/changed`。`12%` 解析为原始尺度数值 12、单位 `%`，不会静默变为 0.12；`2.3 mg/L` 保留 `mg/L`。换算只能由明确目标单位与映射执行，失败保留值并标 `error`，不猜值。
- 日期/时区：统一为 ISO 8601 + 时区；转换留映射，不把日期静默转成文本。
- 单位换算：按字典的逐指标单位规则换算（如 mg/L↔μg/mL 因子 1、g↔mg 因子 1000），换算记录进入 `conversion_log`（字段、原值、原单位、新值、新单位、因子）；**不静默丢精度**，保留足够有效位。
- 有效位：记录原始有效位，四舍五入只做显示层，中间计算用全精度。

### 5. 数据质量报告：字段级、数字可对账

用 `scripts/clean.py report` 生成（或手工生成）逐字段问题清单，至少包含：

| 字段 | 缺失数 | 缺失率 | 异常数 | 重复组 | 转换数 | 处理动作 | 影响行数 |
|---|---|---|---|---|---|---|---|
| … | … | … | … | … | … | … | … |

**关键**：缺失/解析错误从清洗后结果表重算；`run/execute` 的异常仅统计显式 `value_range` 日志，重复/动作从结构化日志重算；字段 `conversions` 只计仍保留在清洗表中的源行，完整 `conversion_log` 另保留后来被合并行的处理证据，二者口径不得混淆。每字段补 `duplicate_groups`、`conversions`、`action`、`affected_rows`，`affected_rows` 用原始源行号；总账固定为 `raw/cleaned/dropped/merged`，满足 `raw = cleaned + dropped + merged`。没有原始行数或日志时相应项写 `unreported`，不把未知当 0。文本列不把普通字符串计为数值 `parse_errors`。

## 输出契约（result.json）

每个案例产出 `/app/output/result.json`，字段名以 `case.json` 的 `output_contract` 为准，同时尽量给出以下结构（多给不扣分，缺 contract 字段才扣分）：

```json
{
  "case_id": "<从 case.json 原样复制>",
  "status": "success | partial | unable_to_judge | refused",
  "status_reason": "<status 非 success 时必填>",
  "cleaned_table": { "<清洗后数据，或指向 cleaned_data.csv 的路径与行数>" },
  "rules_applied": [
    {"field": "字段", "rule": "规则", "basis": "字典/工作单出处", "affected_rows": 3}
  ],
  "quality_report": {
    "fields": [
      {"field": "字段", "missing": 2, "missing_rate": 0.1, "outliers": 1, "duplicate_groups": 1, "conversions": 5, "action": "标注", "affected_rows": 3}
    ],
    "row_totals": {"raw": 100, "cleaned": 100, "dropped": 0, "merged": 2}
  },
  "change_log": [
    {"field": "字段", "source_row": 3, "old_value": "-999", "new_value": "-999", "status": "missing", "rule": "字典哨兵", "reason": "原值保留，不插补"}
  ],
  "cell_audit": [
    {"source_row": 3, "field": "conc", "raw_value": "1 g", "value": "1000", "status": "numeric", "raw_unit": "g", "source_unit": "g", "target_unit": "mg", "parse_error": null, "error": null, "outlier": null, "changed": true}
  ],
  "conversion_log": [
    {"field": "浓度", "old_value": 1, "old_unit": "mg/L", "new_value": 1, "new_unit": "μg/mL", "factor": 1}
  ],
  "evidence": [{"field": "字段", "page/source": "字典条目", "quote": "原文规则"}],
  "uncertainty": [{"item": "无法判断项", "reason": "原因"}],
  "unreported": ["任务要求但原文未报告的项"],
  "conflicts": [{"item": "材料内部矛盾", "detail": "描述"}]
}
```

- **不插补、不推断统计**：缺失/无效源值保持标注状态；不做总体均值/方差/假设检验的推断（除非 `output_contract` 明确要求描述性统计，且只描述清洗后的观测样本本身）。
- **每条改动都有依据**：规则来自字典或工作单，证据写进 `evidence`。
- **部分完成也先落盘**：诚实保存已完成部分，再增量改进（预算 64 次模型请求 / 900 秒 / 单响应 16384 tokens）。

## 异常处理

| 情况 | 识别方式 | 处置 |
|---|---|---|
| 编码乱码 | 文本含替换符 U+FFFD 或异常字符 | `fix-encoding` 修复，修不了保留原文标 `uncertainty` |
| 分隔符/表结构不明 | 读入失败 | `clean.py infer` 自动探测；失败则手工按行解析 |
| 空表 / 全列缺失 | 行数为 0 或某列全空 | `status=unable_to_judge` 或标 `partial`，说明原因，不编数据 |
| 单位不明/冲突 | 字典无单位或多处单位不一致 | 标 `uncertainty`，不擅自换算 |
| 主键缺失 | 字典没给主键或键值为空 | 只报告整行/键重复与不确定性；无显式保留规则不合并，缺键行绝不自动合并 |
| 文件损坏/权限不足 | 读入报错 | `status=refused`，说明缺什么，不猜 |
| 脚本失败 | `clean.py` 报错 | 跳过脚本，用推理直接完成主任务，标 `uncertainty` 说明 |

## 输出前硬门（写完 result.json 必查，缺一即 partial）

1. **逐字段核验**：`output_contract` 的必填顶层字段不得缺失；`uncertainty`/`unreported`/`conflicts`/`change_log`/`warnings`/`limitations` 等诊断字段可用 `[]` 或 `{}` 表示无发现，其他核心结果字段不得为 `null`、空串、空数组或空对象。确实无法提供时保留 `partial` 与原因，不能用占位符冒充成功。
2. **逐条作答**：工作单里的每个步骤都执行并有对应结果；字典里每个字段都有处理动作或"无需处理"的说明。
3. **逐条证据**：每条规则、每个改动都有 `evidence`（字典/工作单出处）；无依据的改动撤销。
4. **不插补不推断**：缺失/无效源值没有被悄悄填数；没有对总体做统计推断。
5. **报告对账**：质量报告数字与清洗后结果表一致；`row_totals` 账目平。
6. **脚本失败不阻塞**：脚本不可用时用推理完成，绝不空输出。

## 自查清单（写 result.json 前逐项核对）

- [ ] 读了 `case.json`、`task.md`、数据字典、清洗工作单，用的是真实文件路径。
- [ ] 字典里每个字段的语义、单位、上下限、哨兵值都记录在案。
- [ ] 原始数据已原样快照，未覆盖原文件。
- [ ] 缺失值已分类（真值 0 / <LOD / 未检测 / 录入缺失），未插补。
- [ ] 异常值已按明确物理边界标注；分布诊断仅在工作单明确要求时执行，剔除/盖帽有明确依据。
- [ ] 重复已按明确主键处理；近似归一和保留规则均显式声明，未擅自跨表或模糊匹配合并。
- [ ] 单位/编码/日期/数值转换无损可逆，留有映射或 `conversion_log`。
- [ ] 质量报告逐字段齐全，数字与结果表一致。
- [ ] `result.json` 含 `case_id`，字段与 `output_contract` 一致，状态与不确定性诚实标注。
