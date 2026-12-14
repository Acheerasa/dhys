# SUBMISSION

## 好任务

多步骤科研分析要求导入、字段对齐、清洗、统计、绘图和报告共享同一数据口径。仅交付结论或截图无法复核；检查点若不核对输入和输出哈希，也不能支持可靠恢复。本作品将这条链路实现为可实际执行和恢复的五阶段流水线。

## 好作品

**Skill：`multistep-data-analysis`**

- `run/resume --case ... --data ... --work ... --output ...` 支持 CSV/TSV/JSON，依次执行 import、clean、stats、visualize、report。
- S1 保存原样快照和字段映射；S2 标记文本缺失与重复但保留所有行；S3 生成数值描述统计和成对 complete-case Pearson r；S4 生成真实 PNG 300dpi、PDF、源码与图注；S5 从中间 JSON 生成同源 Markdown 报告。
- 每阶段检查点记录输入/输出绝对路径、SHA256、字节数、行数和状态；`resume` 仅在检查点完成且全部输入输出哈希匹配时跳过。
- 报告回填遇到未知、歧义或残留 `{{...}}` 占位符时返回非零并标 `partial`，不伪报完成。
- 只有最后的 `finalize` 写 `result.json`，核验显式状态、契约、真实图件、可读报告及五阶段完成状态。
- 当前 runner 不自动执行多表 join、领域规则清洗或 Shapiro/Levene/t/ANOVA、效应量和 CI；独立 SQLite 查询不等于 runner 支持数据库。需要这些分析时必须另行明确设计并实际实现。

## 好效果

本地 4 项回归测试全部通过，实际跑通 CSV 和 JSON 五阶段、PNG/PDF/报告生成、五阶段哈希检查点、完全匹配跳过、篡改统计产物后重跑，以及歧义/残留占位符与未完成阶段的失败收束。

本说明只记录本地验证，不代表平台固定案例成绩。
