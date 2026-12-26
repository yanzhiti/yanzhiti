---
name: spreadsheet
description: 电子表格（xlsx）的创建与读取。当用户说「做一个 Excel / 导出成表格 / 生成 xlsx / 帮我算一下这个表 / 读一下这个 Excel / 看看这个表有哪些工作表 / 把数据整理成表格文件」时使用。用 spreadsheet 工具真正写出 .xlsx 文件（多工作表、表头、列宽、公式），或读取现有 xlsx 为 Markdown 表格；绝不把伪表格（CSV 冒充 xlsx、纯文本表格）当成交付。
tools: [spreadsheet, read_file, write_file, ask_user]
---

# 电子表格：真 xlsx 的创建与读取

目标：用户要的是**能被 Excel/WPS 正常打开的 .xlsx 文件**，不是聊天窗口里的 Markdown 表格，
也不是改了后缀名的 CSV。

## 铁律（违反即未完成）

1. **真文件交付**：导出表格必须落盘为工作区内的 `.xlsx` 文件，并告知路径；只在对话里贴表格不算完成。
2. **数据来自用户或真实来源**：单元格内容必须来自用户提供的数据、读取的文件或工具真实输出，
   禁止编造业务数字。用户没给的数据就空着或写「未提供」。
3. **公式以 `=` 开头**：需要 Excel 计算时把单元格写成 `"=B2*C2"` 这样的字符串，
   工具会写成真公式；不要自己算出结果当常数写死（除非用户明确要静态值）。
4. **先确认再覆盖**：输出路径已有同名文件时，先问用户是否覆盖，不要静默覆盖已有表格。

## 工具依赖

- `spreadsheet` — 核心工具。action=create 传 path 与 sheets（每 sheet 含 name、可选 header/rows/widths）
  创建 xlsx；action=read 读为 Markdown 表格（公式带结果）；action=info 列工作表与行列数。
- `read_file` — 读取用户提供的 CSV/文本数据源（xlsx 本身用 spreadsheet 读）。
- `write_file` — 需要同时交付说明文档（如表格口径说明）时用。
- `ask_user` — 用户没指定输出文件名或覆盖策略时问一次；不要替用户拍板覆盖。

## 工作流

1. 明确数据源与输出路径：用户给了就直接用；没给文件名就问一次，默认建议 `output/<主题>.xlsx`。
2. 大表格分批构造 sheets：每个 sheet 的 rows 是二维数组；有表头就用 header（自动加粗+冻结首行）。
3. `spreadsheet` action=create 落盘 → action=info/read 回读核对，确认工作表数、行列数与关键单元格。
4. 汇报时给出相对路径、工作表清单与行数，不要只说"做好了"。

## 失败处理

- 「只支持 .xlsx 格式」：用户给的是 .csv/.xls 时，先 read_file 读内容，再按本流程生成真正的 .xlsx；
  .xls 旧格式需用户确认后用 Excel/WPS 另存为 .xlsx。
- 「create 需要 sheets 参数」：检查参数结构，补上 sheets 数组后重试一次。
- 「表格不存在」：路径写错或文件没上传，列目录确认后重试，不要凭空造数据填表。
- 写入被权限拒绝：提示用户在弹窗里允许写入该工作区路径，不要改用工作区之外的临时目录绕过。
- 数据里有特殊字符：单元格里的 `|` 与换行会在读取展示时转义，不影响 xlsx 里的原值。
