---
name: ppt-craft
description: 生成带框架图、图表和配图的高质量 PPT/演示文稿。采用「HTML 幻灯片 → 渲染审查 → 导出 PPTX」工作流（吸收 PPTAgent 方法论）：先用 SVG 画框架图/架构图/流程图，用 generate_image 生成配图，再用 browser_control 截图审查视觉效果，最后导出 answer.pptx。当用户说「做 PPT / 做演示文稿 / 做幻灯片 / 生成 deck / 汇报材料 / PPT 里要有架构图框架图 / 把这些内容做成 PPT」时使用。绝不允许生成只有文字的 PPT。
---

# PPT 工艺：从大纲到带框架图的演示文稿

目标：交付的 PPT **每一页都有视觉表达** —— 框架图、架构图、流程图、数据图表、
配图至少占其一。纯文字堆砌的幻灯片是这个技能的**失败态**。

方法论吸收自 PPTAgent（icip-cas/PPTAgent，EMNLP 2025）：人类做 PPT 是
「选模板 → 写大纲 → 逐页排版 → 看效果 → 改」；这个技能把同样的循环交给 Agent，
中间格式用 HTML（而非直接操作 PPTX 对象），因为 HTML+SVG 画框架图远比
python-pptx 拼形状容易，且能先渲染审查再导出。

## 铁律（违反任何一条都算未完成）

1. **每页必须有视觉元素**：框架图/架构图/流程图（SVG）、数据图表（SVG/CSS）、
   配图（generate_image 生成或用户提供）—— 至少一种，占页面面积 ≥ 30%。
   封面和结尾页可用大字排版 + 配图，但仍不允许纯文字。
2. **先渲染后交付**：每页 HTML 必须用 `browser_control` 截图审查过才能导出。
   没看过效果就交付 = 没做。
3. **图片必须本地化**：所有图片资源放在 `assets/`，HTML 里用相对路径引用。
   远程图片先下载到本地（远程图在离线渲染/导出时会破）。
4. **画布固定**：16:9 用 1280×720，4:3 用 960×720，body 显式设为该尺寸。

## 工作流

### 第 1 步：规划（先想清楚再动手）

向用户确认或自行决定：受众、核心信息、页数、语言、比例（默认 16:9）。
然后写出**逐页规划表**（用 todo_write 记录，便于追踪）：

| 页码 | 功能类型 | 标题 | 视觉元素      | 素材来源       |
| ---- | -------- | ---- | ------------- | -------------- |
| 1    | 封面     | …    | 背景配图      | generate_image |
| 2    | 目录     | …    | 编号卡片布局  | CSS            |
| 3    | 架构页   | …    | 系统架构图    | 内联 SVG       |
| 4    | 数据页   | …    | 柱状图/折线图 | 内联 SVG       |
| 5    | 总结     | …    | 配图 + 要点   | generate_image |

功能类型参考：封面 / 目录 / 架构图 / 流程图 / 对比 / 数据图表 / 时间线 / 要点 / 结尾。

### 第 2 步：素材准备

- **配图**：用 `generate_image` 生成（提示词要写清风格统一，如「扁平插画风，
  蓝紫色调，简洁背景」），生成后用 `media_export` 导出到工作区 `assets/`。
- **用户已有图片**：让用户提供或从工作区找，复制进 `assets/`。
- **框架图/图表**：不需要素材，第 3 步直接用内联 SVG 画（见
  [reference/html-slide-guide.md](reference/html-slide-guide.md) 的 SVG 模式库）。

### 第 3 步：编写 HTML 幻灯片

每页一个文件：`slides/slide01.html`、`slides/slide02.html`…（见下方「任务契约」）。
编写规范和现成的 SVG 框架图/图表模板见
[reference/html-slide-guide.md](reference/html-slide-guide.md) —— **写第一页前必读**，
里面有架构图、流程图、柱状图、时间线等可直接改参数复用的 SVG 模板。

关键约束（来自 PPTAgent 的转换经验）：

- 静态 HTML/CSS，不依赖 JS 运行时渲染内容（截图时 JS 可能没执行完）。
- body 显式 `width:1280px; height:720px; margin:0; overflow:hidden`。
- 文本用 `h1`-`h6`/`p`/`li`；背景、边框、圆角、阴影放在包裹 `div` 上。
- 定位文本容器给**显式宽度并留余量**（中英混排标题尤甚，导出后字体度量可能变化）。
- 字体用系统字体栈，不引外部字体（渲染环境不一定有）。

### 第 4 步：渲染审查（每页都要过）

对每一页执行：

1. `browser_control`：`action=navigate`，url 填
   `file:///<工作区绝对路径>/slides/slideNN.html`。
2. `browser_control`：`action=screenshot`，看截图。
3. 逐项检查：
   - 文字溢出 / 被裁切？
   - 元素重叠？
   - 图片破损（裂图图标）？
   - SVG 框架图节点/箭头错位、文字超出节点框？
   - 留白失衡（一半空着）？
   - 对比度够不够（浅字浅底）？
4. 有问题 → 改 HTML → 重新截图，直到该页通过。
5. 用 `todo_write` 把该页标记为「审查通过」。

截图审查是这套工作流的核心价值：**你看到的就是用户看到的**。
跳过这步交付的 PPT 经常文字溢出、图片破损、布局错位。

### 第 5 步：导出 PPTX

所有页审查通过后，按 [reference/export-guide.md](reference/export-guide.md)
导出 `answer.pptx`：把每页 HTML 截图为 PNG，再用 pptxgenjs 组装成 PPTX
（每页 PNG 作为全页图，视觉 100% 还原）。

交付物：`answer.pptx` + `slides/`（HTML 源文件，便于后续修改重导）。
告知用户：修改时改 HTML 源文件再重导，比直接改 PPTX 可维护。

## 任务契约（工作区布局）

```
task.json                 { "slides": 6, "aspect_ratio": "16:9", "language": "zh" }
slides/slideNN.html       每页一个 HTML，从 01 开始编号
assets/                   所有本地图片（generate_image 产物 / 用户图 / 下载图）
qa/                       审查截图（browser_control 的产物，留档备查）
answer.pptx               最终交付物
```

- `task.json` 先写，作为整任务的契约（页数/比例/语言）。
- 所有渲染依赖必须能在本地解析（`assets/` 或 `slides/` 内，相对路径引用）。
- 修改任何页后，该页必须重新截图审查，才能再次导出。

## 何时改用完整版 PPTAgent

本技能是**零依赖轻量版**（只用应用内置工具），适合绝大多数汇报/介绍场景。
如果用户需要：

- PPTX 里文字**可编辑**（本技能导出的是全页图片版）；
- 视觉模型自动审查（本技能靠 Agent 自己看截图）；

则建议用户在 Skills 中心安装 **pptagent**（精选清单里有一键安装），
它带 Python 运行时 + LibreOffice 转换器，能把 HTML 元素映射为可编辑 PPTX
原生元素。安装前需确认环境：**Linux / WSL / macOS**（不支持原生 Windows，
Windows 用户需先装 WSL）、Python 3.11+、uv、LibreOffice、playwright。
