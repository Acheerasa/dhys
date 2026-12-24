# SUBMISSION

## 好任务

论文是连续叙述，学术 PPT 是页级表达。真实转换需要围绕研究问题重组方法、关键证据、结论与限制，而不是把摘要和正文切块贴入页面。常见失败包括主线丢失、图表编号错位、示意图冒充实验数据、数值单位被改写、模板/字体/页脚被破坏、备注缺失或复制页面文字，以及最终只有 PPTX 路径却没有可打开、可渲染、可复核的真实交付件。

本作品面向“论文转学术 PPT”：保留论文证据与页级主张的对应关系，生成可编辑演示和讲解备注，实际检查 PDF/PNG 导出，并按原始 result contract 收束。不负责论文精读结论生成、科研绘图美化或学术写作润色。

## 好作品

**Skill：`paper-to-academic-ppt`**

- `SKILL.md`：主线提取、页结构、证据映射、备注、模板、渲染和最终交付的完整操作流程。
- `references/deck-reference.md`：可复用内容规则、十类常见失败与交付闭环检查。
- `scripts/deck.py`：独立确定性助手，不调用其他 Skill、不自动安装依赖。
  - `validate/check`：检查主线、要点密度、来源、备注和页数；拒绝仅“方法/结果/Methods/Results”等空泛标题（cover/section 可豁免）及完整/部分复制页面的备注。
  - `evidence/check`：按 `(figure/table, 编号)` 核对论文清单、points/body、`figure_refs` 和 `source.type/ref`，避免图1与表1碰撞及正文引用未声明。
  - `build`：兼容原位置参数和 `--out` 文件/目录形式；扫描真实模板占位符，生成可编辑 PPTX，支持真实图片等比插入，实际创建 notes；保存后重开逐页核对页数、文字、图片数、备注及正文/图片越界（按真实 slide 尺寸，豁免背景/layout/master），并生成证据映射与 build report。
  - `verify-artifacts`：标准库 PPTX ZIP CRC/XML 页面与 notes 检查；PDF 使用 pypdf→PyMuPDF→pdfinfo→有限正则回退，记录后端与限制；核对 PDF 页数、逐页 PNG、notes 和证据覆盖。结构检查不冒充视觉 QC。
  - `finalize`：唯一允许写 `result.json` 的命令。严格核对 case_id 和原 output_contract，保留草稿字段，独立重跑产物核验，以实测覆盖页数/editable/render_ok，原子写入后重读。
- `tests/test_deck.py`：标准库单元/契约测试，以及在 python-pptx 可用时执行的真实 PPTX 集成测试。

调用主线：读 case/task/论文/模板 → 提取主线与页级证据 → 写不重复页面的备注 → 实际 build → office-renderer 实际导出 PDF/PNG → verify-artifacts + 逐页视觉检查 → 对照原文把证据 `verified` 改为 true → 仅 finalize 写 result.json。缺失、失败和不确定性分别记录，不能用计划或自报成功代替产物。

## 好效果（本版本地实测）

实测环境：Windows，Python 3.12.14；测试时通过 `PYTHONPATH` 临时使用既有 python-pptx 1.0.2，未全局安装、未打入 Skill。

```text
命令：python -m unittest discover -s tests -v
结果：Ran 23 tests；OK (skipped=0)
计数：20 个单元/契约测试 + 3 个真实 PPTX 集成测试，全部通过。
```

覆盖叙事/主张/备注/来源门控、图表类型与编号、points/body 引用、PDF/PNG/证据/finalize 契约，以及真实 build 的 layout/master 保留、notes、相对图片路径、保存后重开和正文/图片越界；越界背景不误报。build 生成的 `verified=false` 仍会在要求证据核验时失败，没有用测试修改放宽生产科学门。

本版补齐最小 PPTX fixture 的 `_rels/.rels`、content types 和 notes body placeholder，修正其错误成功期望；同时修复 `check` 过去忽略字符串 `body` 的引用检查。正式固定案例的质量增益仍须由平台实测，不虚构对照分数或正式案例结果。
