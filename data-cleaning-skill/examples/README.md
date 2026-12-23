# 最小调用示例（非正式案例、非预置答案）

本例只演示“明确 JSON 工作单 → run → 草稿 → finalize”的调用接口。所有数值均为人工构造的脱敏示例，不是组织方案例、白板或成绩证据。

## 最小输入

| 文件 | 内容 |
|---|---|
| `workorder.json` | 七个输入/输出路径，以及含显式 `status` 和案例证据的 `result_base` |
| `case.json` | 示例 `case_id`、`output_contract`、必需产物 |
| `input.csv` | 6 行示例数据，含单位文本、显式数值哨兵、`<LOD`、重复键和普通文本 `NA/ND/null/-/.` |
| `rules.json` | 从明确规则转录的 `field_rules`、`value_range`、`dedup.keep=first` 和 `normalize=false` |

`workorder.json` 的路径键为 `case/input/rules/cleaned/report/draft/result`。相对路径均以 `workorder.json` 所在目录解析，而非以当前 shell 目录解析。`result_base` 用于保留案例特定的额外契约字段；实际使用时必须写诚实状态与真实证据，不能照抄示例证据。

本例仅执行明确声明的动作：`conc` 从 g 转为 mg、把该字段声明的 9999 标为缺失、按 `[0,2500]` 标物理异常；`sample_id` 精确匹配合并第一组重复。`note` 是文本，`NA/ND/null/-/.` 均原值保留，不当缺省缺失。脚本不猜自然语言规则、不插补、不做分布异常或跨表匹配。

## 一键执行

在 Skill 根目录运行（纯标准库，无安装）：

```bash
cp -R examples /app/work/data-cleaning-example
python scripts/clean.py execute --workorder /app/work/data-cleaning-example/workorder.json
```

生成：

- `/app/work/data-cleaning-example/out/cleaned_data.csv`
- `/app/work/data-cleaning-example/out/quality_report.json`
- `/app/work/data-cleaning-example/out/result_draft.json`
- `/app/work/data-cleaning-example/out/result.json`

`execute` 内部仍调用 `finalize` 校验契约和重读结果。stdout 只打印状态、行数总账和产物路径摘要，完整逐单元格证据留在 `result.json`，避免占满 Agent 上下文。成功退出码为 0；落盘但状态非 success 为 2；读取、规则或执行失败为 1。

## 示意输出（已按本例实际运行核对）

`result.json` 的关键摘录：

```json
{
  "case_id": "example-only-explicit-workorder",
  "status": "success",
  "quality_report": {
    "row_totals": {"raw": 6, "cleaned": 5, "dropped": 0, "merged": 1},
    "fields": [
      {"field": "sample_id", "missing": 0, "censored": 0, "parse_errors": 0, "outliers": 0, "conversions": 0, "duplicate_groups": 1},
      {"field": "conc", "missing": 1, "censored": 1, "parse_errors": 1, "outliers": 1, "conversions": 2, "duplicate_groups": 0},
      {"field": "note", "missing": 0, "censored": 0, "parse_errors": 0, "outliers": 0, "conversions": 0, "duplicate_groups": 0}
    ]
  }
}
```

`cell_audit` 共 15 项（5 行 × 3 字段）。其中两项的口径如下：

```json
[
  {"source_row": 2, "field": "note", "raw_value": "NA", "value": "NA", "status": "text", "raw_unit": null, "source_unit": null, "target_unit": null, "parse_error": null, "error": null, "outlier": null, "changed": false},
  {"source_row": 7, "field": "conc", "raw_value": "3 g", "value": "3000", "status": "numeric", "raw_unit": "g", "source_unit": "g", "target_unit": "mg", "parse_error": null, "error": null, "outlier": "physical", "changed": true}
]
```

完整 `conversion_log` 有 3 条（包括随后被合并的源第 3 行），而 `conc.conversions=2` 只计清洗表中仍保留的源第 2、7 行；日志全账与结果表口径因此可同时复核。清洗后的 `conc` 依次为 `1000/9999/<LOD/-/3000`，其中 9999、`<LOD` 和 `-` 均未被填数。

## 自用回归

```bash
python -m unittest discover -s tests -v
```

端到端测试会把本例复制到临时目录后执行，不污染 `examples/`，并核验最终状态、行数总账、逐字段数字、逐单元格原值/状态/单位/error 及所有产物。
