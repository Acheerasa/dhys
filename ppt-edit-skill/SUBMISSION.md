# SUBMISSION

## 好任务

学术 PPT 生成与编辑不仅要组织论文主线，还必须交付可打开、可编辑、可回退的真实文件。关键数字、图号、单位、结论和限定语不得因压缩、换受众或换语言而改变；图件只能按真实数据重绘或引用真实原图；每次修改需要语义 diff 和可验证的版本快照。

## 好作品

**Skill：`academic-ppt-generate-edit`**

- 无起始 deck 时，`build --outline ... --out ... [--template ...]` 用 `python-pptx` 生成真实 PPTX，写入标题、正文、图片和 notes，选择真实布局；有图时 placeholder/fallback 正文都调整到左侧，保存后重开核对内容及正文—图片无重叠，并分别记录 fix/deviation。
- 有起始 deck 时，`inspect-pptx` 提取稳定页面/shape 身份，`apply` 按旧文本/备注前置条件执行 `set_text/set_notes`，并可按 `slide_id + shape_id + expected_old_sha256` 执行 guarded `replace_image`：新图预读解析、contain 等比、安全新增后删旧、保存重开验 hash/几何和非目标页，任一失败整批不写 `--out`。
- `figure-plan` 区分 `redraw_ready/cite_original/missing_source/uncertain`；缺资产不默认引用，字符串 `"false"` 不按真值处理。
- `snapshot/diff-pptx/rollback` 对真实 PPTX 记录版本、比较页面身份/文本/几何/notes/layout/master/图片 hash，并以 SHA256 验证回退。
- `verify-artifacts` 重开 PPTX、检查 ZIP、PDF 页数和逐页 PNG；拒绝零页 deck、悬空 notesSlide relationship、截断/CRC 损坏或缺 IDAT/IEND 的 PNG。PDF 页数优先 `pypdf/PyMuPDF/pdfinfo`，最后才是注明压缩对象流限制的标准库正则回退；结构核验不替代逐页视觉 QC。
- `build/apply/verify-artifacts` 明确 `ok=false` 时仍写报告并返回非零；普通命令均不写最终 `result.json`；只有 `finalize` 核验契约、真实 PPTX、声明的导出件和独立验证结果后收束，partial 语义不变。finalize 始终要求逐页非空 notes 与完整 evidence_map，支持内联或 JSON 文件映射；输入解析异常不会覆盖旧 success，而正常完成的核验失败会如实写 partial。
- SKILL 顶部给出 build/apply 二选一到 finalize 的最短主路径，明确任何结果都必须执行 finalize，减少只生成 PPTX、漏写 result.json 的执行失败。

## 好效果

本地回归测试共 40 项：36 项通过，4 项真实 PPTX 集成测试因当前环境未安装 `python-pptx` 而按条件跳过（未安装依赖）。标准库 fixture/mock 已覆盖大纲与图件状态、真实字节快照/回退、语义 diff、ZIP/XML 产物核验、零页与悬空 notes 拒绝、PNG 全 chunk/CRC 截断失败、逐页 notes/evidence_map 的 normal+failure 分支、严格 finalize、旧 success 在输入异常时保持原字节、三类命令 `ok=false` 的报告落盘与退出码、PDF 后端优先级/有限正则回退、placeholder/fallback 几何 fix、保存后重叠检查，以及 replace_image 的定向 diff、图片解析成功/失败和缺图前置拒绝。4 项集成测试覆盖 build 的 placeholder/fallback 实际几何，以及 replace_image 的 hash/contain/非目标页和整批失败不触碰输出；它们仍需在运行时已有或按权限安装 `python-pptx` 后实际执行，当前不声称集成通过。

本说明只记录本地验证，不代表平台固定案例成绩。
