# SUBMISSION

## 好任务

学术 PPT 生成与编辑不仅要组织论文主线，还必须交付可打开、可编辑、可回退的真实文件。关键数字、图号、单位、结论和限定语不得因压缩、换受众或换语言而改变；图件只能按真实数据重绘或引用真实原图；每次修改需要语义 diff 和可验证的版本快照。

## 好作品

**Skill：`academic-ppt-generate-edit`**

- 无起始 deck 时，`build --outline ... --out ... [--template ...]` 用 `python-pptx` 生成真实 PPTX，写入标题、正文、图片和 notes，选择真实布局，保存后重开核对内容。
- 有起始 deck 时，`inspect-pptx` 提取稳定页面/shape 身份，`apply` 按旧文本前置条件执行 `set_text/set_notes`，整批校验后保存并检查非目标页。
- `figure-plan` 区分 `redraw_ready/cite_original/missing_source/uncertain`；缺资产不默认引用，字符串 `"false"` 不按真值处理。
- `snapshot/diff-pptx/rollback` 对真实 PPTX 记录版本、比较页面身份/文本/几何/notes/layout/master/图片 hash，并以 SHA256 验证回退。
- `verify-artifacts` 重开 PPTX、检查 ZIP、PDF 页数和逐页 PNG；结构核验不替代逐页视觉 QC。
- 普通命令均不写最终 `result.json`；只有 `finalize` 核验契约、真实 PPTX、声明的导出件和独立验证结果后收束。

## 好效果

本地回归测试共 18 项：16 项通过，2 项真实 PPTX 集成测试因当前环境未安装 `python-pptx` 而跳过。已验证大纲与图件状态、真实字节快照/回退、语义 diff、标准库 ZIP/XML 产物核验、严格 finalize，以及 build 的缺依赖失败和禁止覆盖 `result.json`。`build/apply` 的真实 PPTX 行为仍需在运行时安装或已有 `python-pptx` 后执行集成验证。

本说明只记录本地验证，不代表平台固定案例成绩。
