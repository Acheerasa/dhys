# SUBMISSION

## 好任务

论文是连续叙述，学术 PPT 是页级表达。真实转换需要围绕研究问题重组方法、关键证据、结论与限制，而不是把摘要和正文切块贴入页面。常见失败包括主线丢失、图表编号错位、示意图冒充实验数据、数值单位被改写、模板/字体/页脚被破坏、备注缺失或复制页面文字，以及最终只有 PPTX 路径却没有可打开、可渲染、可复核的真实交付件。

本作品面向“论文转学术 PPT”：保留论文证据与页级主张的对应关系，生成可编辑演示和讲解备注，实际检查 PDF/PNG 导出，并按原始 result contract 收束。不负责论文精读结论生成、科研绘图美化或学术写作润色。

## 好作品

**Skill：`paper-to-academic-ppt`**

- `SKILL.md`：主线提取、页结构、证据映射、备注、模板、渲染和最终交付的完整操作流程。
- `references/deck-reference.md`：可复用内容规则、十类常见失败与交付闭环检查。
- `scripts/deck.py`：独立确定性助手，不调用其他 Skill、不自动安装依赖。
  - `validate`：检查问题/方法/证据/结论/局限、页级主张、要点密度、来源、备注和页数。
  - `evidence/check`：按 `(figure/table, 编号)` 核对论文清单，避免图1与表1碰撞；发现正文引用未在 `figure_refs` 声明的问题。
  - `build`：兼容原位置参数和 `--out` 文件/目录形式；扫描真实模板占位符，生成可编辑 PPTX，支持真实图片等比插入，实际创建 notes；保存后重开逐页核对页数、文字、图片数和备注，并生成证据映射与 build report。
  - `verify-artifacts`：标准库 PPTX ZIP CRC/XML 页面与 notes 检查；PDF 使用 pypdf→PyMuPDF→pdfinfo→有限正则回退，记录后端与限制；核对 PDF 页数、逐页 PNG、notes 和证据覆盖。结构检查不冒充视觉 QC。
  - `finalize`：唯一允许写 `result.json` 的命令。严格核对 case_id 和原 output_contract，保留草稿字段，独立重跑产物核验，以实测覆盖页数/editable/render_ok，原子写入后重读。
- `tests/test_deck.py`：标准库单元/契约测试，以及在 python-pptx 可用时执行的真实 PPTX 集成测试。

调用主线：读 case/task/论文/模板 → 提取主线与页级证据 → 写不重复页面的备注 → 实际 build → office-renderer 实际导出 PDF/PNG → verify-artifacts + 逐页视觉检查 → 对照原文把证据 `verified` 改为 true → 仅 finalize 写 result.json。缺失、失败和不确定性分别记录，不能用计划或自报成功代替产物。

## 好效果（本版本地实测）

实测环境：Windows，Python 3.12.14；未安装 python-pptx、pypdf、PyMuPDF，未执行任何安装。

```text
命令：python -m unittest discover -s tests -v
结果：Ran 19 tests；OK (skipped=2)
计数：17 个测试通过，2 个真实 PPTX build 集成测试因 python-pptx 缺失明确 skip。
```

已通过的 17 项覆盖：叙事/备注/来源门控；图表类型与编号；未声明引用；真实模拟 PPTX ZIP/XML 的页数、文字和 notes；PDF 三种后端优先级及有限回退失败关闭；PNG/PDF 页数匹配；证据覆盖和布尔核验；finalize 成功、case_id/页数/缺 PDF/未知契约/损坏 PPTX 失败；普通命令不能写 result.json；build 旧 CLI 与输出目录兼容；依赖缺失诚实失败；真实占位符布局选择；图片等比 contain。

本版修复的真实问题包括：旧 build 对新页先检查 `has_notes_slide` 导致备注永不写入；旧文档的 `check` 缺必需 `--paper`；`--out /app/output` 目录形式不兼容；所有子命令都会覆盖 result.json 并默认 success；图表引用只比较数字导致图/表碰撞；正文引用缺声明时可能漏报；固定 layout[1] 不适配真实模板；输出目录未创建；没有独立 PDF/PNG/notes/证据/result contract 交付门。

两个 skip 项是“真实 build 后重开并保留 notes/证据/图片”和“模板示例页删除但 layout/master 保留”；本机没有 python-pptx，因此不声称这两项已在本机集成通过。正式固定案例的质量增益仍须由平台实测，本说明不虚构对照分数或正式案例结果。
