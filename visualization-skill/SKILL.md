---
name: scientific-data-visualization
description: >-
  把科研数据做成可投稿、可复核的图件：读取 CSV/JSON/SQLite 与数据字典，按数据类型和目的选图，
  真实执行 Matplotlib，保存绘图代码/数据快照/图注，实测 PNG 尺寸和 DPI，校验灰度与产物引用，
  最后显式 finalize result.json。适用于科研可视化、图表选择、误差线和发表级导出。
---

# 科研数据可视化（scientific-data-visualization）

交付标准不是“有一段绘图建议”，而是：**图上元素来自真实数据、PNG/PDF 真实可打开、执行可重跑、声明与文件实测一致**。误差线和显著性只在实际绘制时要求定义；不为散点图或直方图补造统计标注。

## 主路径：真实执行，最后 finalize

脚本安装路径：`/skills/weekly-skill/scripts/plot.py`。普通子命令只完成各自工作，**不会自动创建或覆盖 `/app/output/result.json`**。

### 1. 图表推荐（不绘图）

```bash
python /skills/weekly-skill/scripts/plot.py chart \
  --purpose correlation --structure two_continuous
```

### 2. 实际绘图（CSV/JSON/SQLite）

```bash
cd /app/work
python /skills/weekly-skill/scripts/plot.py chart \
  --case /input/case.json \
  --data /input/data.csv --type scatter \
  --x x --y y --group group \
  --out /app/output/fig.png --pdf /app/output/fig.pdf \
  --draft /app/work/result_draft.json

# 可选：同一 case 追加另一张图；每次使用不同的输出 basename。
# 不传 --append 时仍覆盖草稿，不会自动混入旧图。
python /skills/weekly-skill/scripts/plot.py chart \
  --case /input/case.json \
  --data /input/data.csv --type histogram --x x \
  --out /app/output/fig2.png --pdf /app/output/fig2.pdf \
  --draft /app/work/result_draft.json --append

# finalize 必须在所有绘图、回退和检查完成后最后执行；它是唯一写 result.json 的命令。
python /skills/weekly-skill/scripts/plot.py finalize \
  --case /input/case.json \
  --draft /app/work/result_draft.json \
  --output /app/output/result.json
```

实际模式支持 `histogram | boxplot | bar | line | scatter | heatmap`：

- `histogram`：数值 `--x`，可 `--group`。
- `boxplot`：分类 `--x`、数值 `--y`，可 `--group`。
- `bar`：分类 `--x`、数值 `--y`，按类/组画均值；可选 `--errorbar sd|sem|ci95`，不自动添加误差线。
- `line|scatter`：数值 `--x --y`，可 `--group`；折线按 x 排序，散点不自动拟合或检验。
- `heatmap`：`--x col1,col2[,col3...]`，计算**所有选中变量共同 complete-case** 的 Pearson 相关矩阵，不自动给 p 值。
- SQLite 用 `--table table_name` 或只读 `--query 'SELECT ...'`；只有一张用户表时可省略 `--table`。

每次实际绘图还保存：`*_plot.py`（本次执行的脚本副本）、原始数据快照、`*_plot_data.json`（实际进入图形的 complete-case 数据）、`*_invocation.json`（解释器/参数/版本）和 `*_caption.md`。`--dpi` 默认 300；`figures` 中记录从文件读取的 `dims/width_px/height_px/dpi/sha256/bytes`，不是只记录计划值。

`--append` 只用于同一 case 的显式累积：已有草稿必须是 success，case_id 必须同值且 JSON 类型相同，并为本次图件、代码、快照、绘图数据、调用参数和图注使用未声明过的新路径。冲突或重复路径在绘制前失败，旧草稿和旧图不被覆盖；不会按路径静默去重。追加本身也生成完整的一套真实 PNG/PDF/代码/快照。

若脚本失败，不能假装出图或直接写 success。可用内联 Matplotlib 完成同等真实产物和证据，再把诚实草稿交给 finalize；无法出图则草稿必须 `partial` 或有依据的 `unable_to_judge`。

## 输入与语义

- 先读 `/input/case.json`、`/input/task.md`、数据字典和真实数据，不根据领域标签猜单位或含义。
- `/app/work` 存中间草稿；最终图、代码和报告存 `/app/output`。
- JSON 可为行对象数组、`{"records":[...]}` 或等长列数组；CSV 必须有唯一表头。
- 绘图仅对当前图形所需字段做 complete-case；记录源行数、实际绘制行数与排除数，不全表静默删行、不插补。

## 核心流程（按序）

1. **边界与字段**：读 case/task/字典，记录字段语义、类型、单位和 `output_contract`。
2. **读取与快照**：记录来源、行列数；原始数据复制快照，处理副本。
3. **数据口径**：标注缺失、异常、重复；任何剔除都写规则与行数影响。
4. **目的与选型**：依据分布/比较/趋势/相关/构成和变量类型选图，写推荐理由及常见不推荐图型。
5. **编码**：位置/长度给关键量，颜色给少量类别，形状/线型/填充纹理由灰度检查决定；不用面积或角度编码数值。
6. **统计标注**：只有实际画误差线才定义 SD/SEM/95% CI 和 n；只有实际画显著性才写检验与多重校正。
7. **真实绘制**：执行脚本并保存代码、快照、图注和调用参数。
8. **可读性**：色盲安全配色，做灰度碰撞检查；必要时实际添加冗余编码。
9. **导出与实测**：PNG + PDF，重读 PNG/PDF，记录实际像素尺寸、DPI、字节数和 SHA256。
10. **草稿与一致性**：逐元素核对图上数值与源数据，生成 `result_draft.json`；状态不默认 success。
11. **最后 finalize**：严格核对 case_id、可识别合同必填字段、引用产物、图形声明和灰度状态，写后重读。

## 图表选择

| 目的 | 变量结构 | 推荐 | 不推荐及原因 |
|---|---|---|---|
| 分布 | 单连续 | 直方图 / 密度 / 箱线 | 饼图无连续信息；条形图丢分布形状 |
| 比较 | 分类×连续 | 箱线 / 小提琴 / 点图；按需误差线 | 饼图角度比较不可靠 |
| 比较 | 少量组均值 | 柱状图，基线为 0；可选误差线 | 截断长度编码夸大差异 |
| 趋势 | 有序时间序列 | 折线 | 无序类别不应连线 |
| 相关 | 两连续 | 散点；有依据才拟合 | 无序点强制连线 |
| 相关 | 多连续 | 散点矩阵 / 相关热图 | 单图堆叠过多系列 |
| 构成 | 占整体比例 | 少量类堆叠条 / 100% 堆叠 | 多类饼图难比较 |
| 多变量 | 连续×连续×类别 | 分面或分组散点 | 单图过多编码 |

**零基线只强制用于长度编码的柱/条图。** 散点、折线、箱线、直方图、热图不机械设零基线；需要看组均值细节时可用点图或箱线，而不是截断柱图。

## 误差线、CI 与显著性

- SD 描述离散程度，SEM = SD/√n，均值双侧 95% CI 半宽 = `t(0.975, df=n-1) * SD/√n`。
- t 临界值优先 `scipy.stats.t.ppf`；无 SciPy 时用正则化不完全 beta 的 CDF 反函数加二分求根。**不得把未知/未查表 df 一律替换成 1.96**；两者都失败时返回 `status=unavailable`、`value=null`，请求误差线的绘图失败并标 partial。
- 误差线不是默认装饰：仅 `--errorbar` 且当前聚合柱图支持时绘制。n<2 或临界值不可用时不伪造。
- 显著性必须有实际检验设计、方法、校正和图上标记；本 CLI 不自动做显著性检验，散点/直方图等不补造误差线或星号。

## 灰度与冗余编码

- 使用 Okabe-Ito；两颜色感知亮度差 `<0.05` 记为灰度颜色单独编码碰撞。
- 碰撞时，折线必须给每组唯一 linestyle（并辅以 marker），散点给唯一 marker，柱/直方图/箱线给唯一 hatch；图例须能对应。>7 组拒绝硬塞，先分面或聚合。
- `grayscale.distinguishable=false` 或 `grayscale_check=failed_color_only` 时，`overall` **不能写 pass**。实际添加冗余编码后写 `overall=redundant_encoding_applied` 和 `redundant_encoding.applied=true`；未实际添加则 finalize 转 partial。
- 连续相关热图用 viridis、固定 [-1,1] 色标并标注数值；其灰度规则与分类系列不同。

## 图注与一致性

图注写变量、分组、源行数、实际绘制 n、单位和必要缩写；没有误差线/显著性时明确未绘制，不编造统计方法。单位未知就写待字典确认，不猜。

出图前核对：数值、坐标类型、图例系列、色标范围、误差线定义与源数据一致；PDF 有 `%PDF-` 和 EOF，PNG 可解码且有实测尺寸/DPI。证据写入 `evidence`，文件路径可被 finalize 重读。

## result 草稿与 finalize

字段名以 case 的 `output_contract` 为准。实际绘图草稿至少包含：

```json
{
  "case_id": "<与 case 完全同值同类型>",
  "status": "success",
  "data_summary": {"source": "...", "n_rows": 6, "n_plotted": 6},
  "chart_selection": {"chosen": "scatter", "reason": "..."},
  "encoding": {"x": "x", "y": "y", "color": "group"},
  "annotation": {"error_bar": null, "significance": null},
  "figures": [
    {"path": "/app/output/fig.png", "format": "PNG", "dims": [1038, 828], "dpi": 300.0},
    {"path": "/app/output/fig.pdf", "format": "PDF", "vector": true}
  ],
  "caption": "Figure 1. ...",
  "readability": {"grayscale_check": "passed", "overall": "pass"},
  "evidence": [{"item": "actual plotted data", "path": "/app/output/fig_plot_data.json"}],
  "uncertainty": [], "conflicts": []
}
```

追加两次及以上时，`figures` 和 `evidence` 按调用顺序合并且路径唯一；`chart_runs` 按 `chart_index`、`figure_name` 区分每次调用，并分别保留其 `chart_selection/encoding/annotation/caption/data_summary/data_preparation/readability/figures/evidence`。顶层 `chart_selection/encoding/annotation/caption/data_summary` 等常用字段继续存在：对象字段保留首图兼容视图并增加 `per_chart`，完整记录以 `chart_runs` 为准。顶层 `caption` 是以各 PNG 图名开头的多段文本。

顶层 `readability` 是全部图表的聚合：任一图灰度失败时，聚合 `grayscale_check=failed_color_only`，`overall` 绝不能是 pass；只有每个失败图都实际应用冗余编码时才写 `redundant_encoding_applied`，否则写失败状态并由 finalize 收束为 partial。`finalize` 递归校验累积结构和全部图件，不把合法多图误判为失败。

`finalize` 的行为：

- case_id 必须非空，草稿与 case **同值且 JSON 类型相同**；不把不匹配改成 success。
- 识别 JSON-Schema 风格 `required/properties`、`required_fields`、`fields` 和简单字段映射，检查必填字段及已识别类型；未知合同形状给 warning，不谎称已校验。
- 递归检查 figures/report/evidence 等声明的文件引用存在且非空；重读 PNG/PDF，核对格式、声明 dims 和 DPI。
- 任一校验失败、灰度状态矛盾或缺真实图时，写 `status=partial` 和具体 `status_reason`；没有默认 success。
- 原子写入后重读并比较完整 JSON，再标记 `finalization.reread_verified=true`。只有这个子命令写最终 `result.json`，且必须最后运行。

## 输出前硬门

1. PNG/PDF 真实存在、非空、可重读，声明路径/格式/dims/DPI 与实测一致。
2. 图上数值与实际 complete-case 数据快照一致，代码和调用参数足以重跑。
3. 选型与数据类型/目的相符；零基线只用于柱/条长度编码。
4. **若画了误差线**，定义、n、df/t 临界值齐全；**若画了显著性**，检验与校正齐全。未画则相应项为 null。
5. 图注独立可读，无虚构单位或统计；缺失、排除和失败不静默。
6. 灰度失败不得同时 overall pass；需要 shape/linestyle/hatch 时已真实绘制并记录。
7. `result.json` 只能由最后的 finalize 生成；部分完成必须 partial + 原因。

## 本地测试

```bash
python -m unittest discover -s tests -v
```

当前 9 项测试全部通过。测试用临时小 CSV 实际生成并用 PIL 验证 PNG、检查 PDF、代码/快照/图注，验证单图与同 case 两图 `--append` 后 finalize 成功、每次记录和产物均保留，并验证跨 case/重复路径追加非零且旧草稿不变、默认仍覆盖；另覆盖 case_id/缺产物/灰度矛盾失败及 t 临界值和 SciPy 独立反函数。无需安装依赖。
