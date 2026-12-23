# 学术 PPT 生成与编辑参考资源（可复用）

`academic-ppt-generate-edit` Skill 的稳定参考：页序规划、内容编辑、图表插入、迭代与回退、模板渲染、常见失败。

## 1. 页面生成（页序与叙事角色）

- 每页一个叙事角色：背景 / 研究问题 / 方法 / 结果（可多页）/ 结论 / 局限。
- 页标题是主张，不是空泛词；单页要点 ≤ 5，短语不是长句。
- 内容取舍：只留支撑主线的结果，支撑细节进备注或附录。

无起始 deck 时直接运行真实生成命令：

```bash
python /skills/weekly-skill/scripts/deckedit.py build --outline /app/work/outline.json --out /app/output/deck.pptx --report /app/work/build.json
# 可选：--template /input/template.pptx
```

outline 使用 `pages`；每页支持 `title`、`points` 或 `body`、`notes`、`images`，以及真实 `layout` 名称或零基整数 `layout_index`。build 语法允许 notes 为空，但最终 success 要求每页非空 notes，且 evidence_map 必须覆盖每个 1 基页码并有非空 source/sources。图片路径相对 outline；缺图进入 `deviations` 且不得 `ok`。默认布局按真实标题/正文占位符选择并记录依据，不固定索引。本页有图片时，placeholder 和 fallback 正文都显式调整到左侧内容框，图片在右侧网格；fix 写入 `geometry_fixes`/正文 `geometry_fix`。build 保存后重开核对内容、图片数、实际 EMU 几何和正文—图片无重叠，重叠/几何缺失进入 `deviations`。只写 deck/report，不写 `result.json`；明确 `ok=false` 时报告仍落盘、CLI 返回 1。之后仍须 snapshot/diff、渲染核验和 finalize。运行时缺依赖可由 Agent 按环境权限执行 `python -m pip install python-pptx` 后重试，脚本不自动安装；本地测试环境未安装该依赖，集成测试会 skip。

## 2. 内容编辑（压缩/扩写/换受众/换语言）

- 压缩：删重复、合并同类，保留术语与关键数字，不删科学限定语。
- 扩写：补背景/方法细节，不引入论文没有的内容。
- 换受众：导师（精简突出结论）、评审（突出创新与证据）、同行（突出方法与可复现）；不改结论。
- 换语言：术语按论文/对照表逐字翻译，符号不变。
- 红线：数字/单位/方法名/结论不改写、不按印象取整。

## 3. 图表插入（重绘 vs 引用）

- 可重绘（`redraw_ready`）：数据表/可提取数值的图 → matplotlib 按数据还原，保留编号/单位/图注。
- 只能引用原图（`cite_original`）：无可取数且原图资产真实存在 → 引用原图，标注"原图，见论文图N"。
- 图件记录/原图缺失为 `missing_source`，状态不可识别为 `uncertain`；缺资产不得默认引用，字符串 `"false"` 不得当真。
- 禁止：占位图、凭空曲线、示意图当数据。
- 编号一致：图注与图上标注一致。

## 4. 演示稿迭代（diff 与回退）

- 每轮修改前用 `snapshot` 复制真实 PPTX 到 `/app/work/versions/`，manifest 记录 SHA256。
- 改动后用 `diff-pptx` 比较页面身份、shape 文本/几何、notes、layout/master、图片 hash，输出 JSON 和 MD。
- 最终快照用 `--delivery` 标交付版；改坏用 `rollback` 从版本目录真实恢复并验 SHA256。
- 只在 slide-level shape/槽位内改，不等于也不得改 layout/master，不牵连后页。

`apply` 支持 `set_text`、`set_notes`、`replace_image`，可写 `--report /app/work/apply.json`。图片操作格式：

```json
{"op": "replace_image", "slide_id": 256, "shape_id": 5,
 "expected_old_sha256": "<64位现有图片SHA256>", "new_image": "assets/new.png"}
```

新图路径相对 operations 文件；必须真实存在且由 python-pptx 成功解析。所有操作先校验，再修改内存；实现采用新增图片、在原包围盒内 contain 等比居中、保持原 z-order、删除旧 shape 的安全顺序，原 shape_id 会改变。保存后重开核对新 hash、实际几何及非目标页；任一失败不替换 `--out`。report 的 `image_replacements` 记录 old/new shape_id、hash、原始框和实际几何。只支持顶层普通图片；group/不可读链接图片会拒绝，裁剪、特效、动画等复杂属性不属于保留承诺。明确 `ok=false` 时 CLI 返回 1，异常返回 2。

## 5. 模板约束与导出渲染

- 用模板占位符/字号层级/配色/页脚；长标题换行精简（保留术语）。
- office-renderer 导出 PDF/PNG 检查字体/溢出/裁切/项目符号。
- 源 PPTX 逐页可编辑，不整页渲染成图。
- `verify-artifacts` 拒绝零页 PPTX 和悬空 notesSlide relationship；标准库 notes 提取排除页码等非正文占位符。PNG 完整检查 chunk 边界/CRC/IHDR/IDAT/IEND，截断或坏 CRC 不算有效。PDF 页数优先使用已有 `pypdf`，再试 `PyMuPDF(fitz)`、`pdfinfo`；最后才扫描未压缩 `/Type /Page`，并在 `page_count_limitation` 标明压缩对象流限制。找不到页对象必须失败，不把 0 当有效页数；实现自包含，不运行时导入其他 Skill。
- `build/apply/verify-artifacts` 明确 `ok=false` 时仍写指定报告并返回 1；均不得写 `result.json`。`finalize` 的 partial 写盘语义保持不变。

## 6. 常见失败（必须避免）

1. 段落整段塞进文本框，页面压满。
2. 关键数字抄错或按印象取整，图注与图上标注对不上。
3. 放占位图或凭空生成曲线。
4. 模板字体/配色/页脚被覆盖。
5. 改一页改坏母版和后面所有页。
6. 导出 PDF 后字体替换、文字溢出、图片裁掉。
7. 多轮迭代后回不到上一版，说不清哪版是交付版。
8. 换受众/换语言时改了结论或术语。
9. 压缩时删掉科学限定语。
10. 无逐页 diff 与版本记录，无法复核复跑。
11. 用推理或计划自报 `render_ok`/`visual_qc`，没有真实 PPTX/PDF/PNG；依赖或渲染失败仍写 success。
