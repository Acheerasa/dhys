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

outline 使用 `pages`；每页支持 `title`、`points` 或 `body`、`notes`、`images`，以及真实 `layout` 名称或零基整数 `layout_index`。图片路径相对 outline；缺图进入 `deviations` 且不得 `ok`。默认布局按真实标题/正文占位符选择并记录依据，不固定索引。build 保存后重开核对内容和图片数，只写 deck/report，不写 `result.json`；之后仍须 snapshot/diff、渲染核验和 finalize。运行时缺依赖可由 Agent 按环境权限执行 `python -m pip install python-pptx` 后重试，脚本不自动安装；本地测试环境未安装该依赖，集成测试会 skip。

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

## 5. 模板约束与导出渲染

- 用模板占位符/字号层级/配色/页脚；长标题换行精简（保留术语）。
- office-renderer 导出 PDF/PNG 检查字体/溢出/裁切/项目符号。
- 源 PPTX 逐页可编辑，不整页渲染成图。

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
