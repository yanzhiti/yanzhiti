# HTML 幻灯片编写规范与 SVG 模式库

写第一页前通读本文。所有模板都是 1280×720（16:9），可直接复制改参数。

## 基础骨架

每页 HTML 都从这个骨架开始 —— body 显式 1280×720、overflow hidden、
系统字体栈、内联 CSS（不引外部样式，渲染环境不一定有网）：

```html
<!DOCTYPE html>
<html lang="zh">
  <head>
    <meta charset="UTF-8" />
    <style>
      * {
        margin: 0;
        padding: 0;
        box-sizing: border-box;
      }
      body {
        width: 1280px;
        height: 720px;
        margin: 0;
        overflow: hidden;
        font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif;
        background: #ffffff;
        color: #1a1a2e;
        position: relative;
      }
      /* 通用：页面标题条 */
      .page-title {
        position: absolute;
        top: 48px;
        left: 72px;
        width: 900px;
        font-size: 40px;
        font-weight: 700;
        color: #16213e;
      }
      .page-title::after {
        content: "";
        display: block;
        width: 72px;
        height: 6px;
        background: #4361ee;
        border-radius: 3px;
        margin-top: 16px;
      }
    </style>
  </head>
  <body>
    <h1 class="page-title">页面标题</h1>
    <!-- 正文内容 -->
  </body>
</html>
```

要点：

- 所有内容元素用 `position: absolute` + 显式 `left/top/width/height` 定位，
  不要依赖文档流（流式布局在中英混排时容易意外换行导致溢出）。
- 文本容器宽度**留 15% 余量**：预估标题 400px 宽，就给 460px。
- 颜色对比度：深字浅底或浅字深底，禁止浅灰字配白底。

## 推荐配色

| 用途                | 色值                  |
| ------------------- | --------------------- |
| 主色（标题条/强调） | `#4361ee`             |
| 深底背景            | `#16213e`             |
| 卡片底              | `#f1f4ff` / `#f8f9fc` |
| 正文                | `#1a1a2e`             |
| 次要文字            | `#5c6470`             |
| 成功/正向           | `#2ec4b6`             |
| 警示/负向           | `#e63946`             |
| SVG 节点描边        | `#4361ee`             |

封面/结尾页可用深底（`#16213e`）+ 浅字，正文页用白底 + 深字，保持全册一致。

## SVG 模式库：分层架构图

三层架构（展示层 → 服务层 → 数据层），最常用的框架图。
改文字、增删节点即可复用。节点用 `rect` + `text`，层间用虚线分隔：

```html
<svg
  style="position:absolute; left:72px; top:170px;"
  width="1136"
  height="480"
  viewBox="0 0 1136 480"
>
  <!-- 第一层：展示层 -->
  <rect x="0" y="0" width="1136" height="140" rx="12" fill="#f1f4ff" />
  <text x="24" y="32" font-size="18" fill="#5c6470" font-weight="600">展示层</text>
  <g>
    <rect
      x="150"
      y="48"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="260" y="90" font-size="20" fill="#1a1a2e" text-anchor="middle">Web 前端</text>
  </g>
  <g>
    <rect
      x="450"
      y="48"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="560" y="90" font-size="20" fill="#1a1a2e" text-anchor="middle">移动端 App</text>
  </g>
  <g>
    <rect
      x="750"
      y="48"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="860" y="90" font-size="20" fill="#1a1a2e" text-anchor="middle">桌面客户端</text>
  </g>
  <!-- 层间箭头（向下） -->
  <line
    x1="568"
    y1="148"
    x2="568"
    y2="188"
    stroke="#4361ee"
    stroke-width="2"
    marker-end="url(#arrow)"
  />
  <!-- 第二层：服务层 -->
  <rect x="0" y="170" width="1136" height="140" rx="12" fill="#f1f4ff" />
  <text x="24" y="202" font-size="18" fill="#5c6470" font-weight="600">服务层</text>
  <g>
    <rect
      x="150"
      y="218"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="260" y="260" font-size="20" fill="#1a1a2e" text-anchor="middle">API 网关</text>
  </g>
  <g>
    <rect
      x="450"
      y="218"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="560" y="260" font-size="20" fill="#1a1a2e" text-anchor="middle">业务服务</text>
  </g>
  <g>
    <rect
      x="750"
      y="218"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="860" y="260" font-size="20" fill="#1a1a2e" text-anchor="middle">Agent 引擎</text>
  </g>
  <line
    x1="568"
    y1="318"
    x2="568"
    y2="358"
    stroke="#4361ee"
    stroke-width="2"
    marker-end="url(#arrow)"
  />
  <!-- 第三层：数据层 -->
  <rect x="0" y="340" width="1136" height="140" rx="12" fill="#f1f4ff" />
  <text x="24" y="372" font-size="18" fill="#5c6470" font-weight="600">数据层</text>
  <g>
    <rect
      x="150"
      y="388"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="260" y="430" font-size="20" fill="#1a1a2e" text-anchor="middle">关系数据库</text>
  </g>
  <g>
    <rect
      x="450"
      y="388"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="560" y="430" font-size="20" fill="#1a1a2e" text-anchor="middle">向量库</text>
  </g>
  <g>
    <rect
      x="750"
      y="388"
      width="220"
      height="72"
      rx="8"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="860" y="430" font-size="20" fill="#1a1a2e" text-anchor="middle">对象存储</text>
  </g>
  <!-- 箭头 marker 定义（每个 SVG 里定义一次即可） -->
  <defs>
    <marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
      <path d="M0,0 L8,3 L0,6 Z" fill="#4361ee" />
    </marker>
  </defs>
</svg>
```

**节点文字防溢出**：节点宽 220px 时，文字不超过 8 个中文字（20px 字号）；
更长就缩字号到 16px 或加宽节点。写完一定截图检查。

## SVG 模式库：横向流程图

五步流程（需求 → 设计 → 开发 → 测试 → 上线）。增删步骤时调整 x 坐标
（每步间距 = 节点宽 + 箭头长，这里节点 180px、间距 220px）：

```html
<svg
  style="position:absolute; left:72px; top:260px;"
  width="1136"
  height="160"
  viewBox="0 0 1136 160"
>
  <defs>
    <marker id="arrow" markerWidth="10" markerHeight="10" refX="8" refY="3" orient="auto">
      <path d="M0,0 L8,3 L0,6 Z" fill="#4361ee" />
    </marker>
  </defs>
  <g>
    <rect x="0" y="40" width="180" height="80" rx="40" fill="#4361ee" />
    <text x="90" y="86" font-size="22" fill="#fff" text-anchor="middle" font-weight="600">
      需求分析
    </text>
  </g>
  <line
    x1="184"
    y1="80"
    x2="212"
    y2="80"
    stroke="#4361ee"
    stroke-width="2"
    marker-end="url(#arrow)"
  />
  <g>
    <rect
      x="220"
      y="40"
      width="180"
      height="80"
      rx="40"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="310" y="86" font-size="22" fill="#1a1a2e" text-anchor="middle" font-weight="600">
      方案设计
    </text>
  </g>
  <line
    x1="404"
    y1="80"
    x2="432"
    y2="80"
    stroke="#4361ee"
    stroke-width="2"
    marker-end="url(#arrow)"
  />
  <g>
    <rect
      x="440"
      y="40"
      width="180"
      height="80"
      rx="40"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="530" y="86" font-size="22" fill="#1a1a2e" text-anchor="middle" font-weight="600">
      开发实现
    </text>
  </g>
  <line
    x1="624"
    y1="80"
    x2="652"
    y2="80"
    stroke="#4361ee"
    stroke-width="2"
    marker-end="url(#arrow)"
  />
  <g>
    <rect
      x="660"
      y="40"
      width="180"
      height="80"
      rx="40"
      fill="#fff"
      stroke="#4361ee"
      stroke-width="2"
    />
    <text x="750" y="86" font-size="22" fill="#1a1a2e" text-anchor="middle" font-weight="600">
      测试验证
    </text>
  </g>
  <line
    x1="844"
    y1="80"
    x2="872"
    y2="80"
    stroke="#4361ee"
    stroke-width="2"
    marker-end="url(#arrow)"
  />
  <g>
    <rect x="880" y="40" width="180" height="80" rx="40" fill="#2ec4b6" />
    <text x="970" y="86" font-size="22" fill="#fff" text-anchor="middle" font-weight="600">
      上线交付
    </text>
  </g>
</svg>
```

技巧：起点/终点用实心色块（视觉首尾强调），中间步骤用描边空心。
步骤超过 5 个就两行排布（上排左→右，下排右←左，中间用拐弯箭头）。

## SVG 模式库：柱状图

纯 SVG 柱状图，改数据只需改 `height`/`y`（y = 底线 y − 柱高）和文字：

```html
<svg
  style="position:absolute; left:72px; top:200px;"
  width="700"
  height="440"
  viewBox="0 0 700 440"
>
  <!-- Y 轴参考线 -->
  <line x1="60" y1="40" x2="60" y2="380" stroke="#d0d5dd" stroke-width="1" />
  <line x1="60" y1="380" x2="680" y2="380" stroke="#d0d5dd" stroke-width="1" />
  <!-- 柱子（底线 y=380，最大柱高 300） -->
  <rect x="110" y="200" width="80" height="180" rx="4" fill="#4361ee" />
  <text x="150" y="192" font-size="18" fill="#1a1a2e" text-anchor="middle" font-weight="600">
    45%
  </text>
  <text x="150" y="408" font-size="18" fill="#5c6470" text-anchor="middle">Q1</text>
  <rect x="250" y="140" width="80" height="240" rx="4" fill="#4361ee" />
  <text x="290" y="132" font-size="18" fill="#1a1a2e" text-anchor="middle" font-weight="600">
    60%
  </text>
  <text x="290" y="408" font-size="18" fill="#5c6470" text-anchor="middle">Q2</text>
  <rect x="390" y="80" width="80" height="300" rx="4" fill="#4361ee" />
  <text x="430" y="72" font-size="18" fill="#1a1a2e" text-anchor="middle" font-weight="600">
    75%
  </text>
  <text x="430" y="408" font-size="18" fill="#5c6470" text-anchor="middle">Q3</text>
  <rect x="530" y="50" width="80" height="330" rx="4" fill="#2ec4b6" />
  <text x="570" y="42" font-size="18" fill="#1a1a2e" text-anchor="middle" font-weight="600">
    82%
  </text>
  <text x="570" y="408" font-size="18" fill="#5c6470" text-anchor="middle">Q4</text>
</svg>
```

柱状图旁常配一列结论卡片（右侧 400px 空间放 2-3 个要点卡片），别让图孤零零占半页。

## SVG 模式库：时间线

纵向时间线（里程碑），左侧圆点 + 竖线，右侧内容卡片：

```html
<svg style="position:absolute; left:120px; top:180px;" width="8" height="480">
  <line x1="4" y1="0" x2="4" y2="480" stroke="#4361ee" stroke-width="3" />
  <circle cx="4" cy="40" r="10" fill="#4361ee" />
  <circle cx="4" cy="200" r="10" fill="#4361ee" />
  <circle cx="4" cy="360" r="10" fill="#2ec4b6" />
</svg>
<div style="position:absolute; left:160px; top:200px; width:980px;">
  <div style="background:#f1f4ff; border-radius:12px; padding:20px 28px; margin-bottom:32px;">
    <p style="font-size:18px; color:#4361ee; font-weight:700; margin-bottom:8px;">
      2026 Q1 · 立项启动
    </p>
    <p style="font-size:20px; color:#1a1a2e; line-height:1.6;">
      完成需求调研与技术选型，确定整体架构方向。
    </p>
  </div>
  <div style="background:#f1f4ff; border-radius:12px; padding:20px 28px; margin-bottom:32px;">
    <p style="font-size:18px; color:#4361ee; font-weight:700; margin-bottom:8px;">
      2026 Q2 · 核心开发
    </p>
    <p style="font-size:20px; color:#1a1a2e; line-height:1.6;">
      完成核心模块开发与联调，内部试用启动。
    </p>
  </div>
  <div style="background:#e8f8f5; border-radius:12px; padding:20px 28px;">
    <p style="font-size:18px; color:#2ec4b6; font-weight:700; margin-bottom:8px;">
      2026 Q3 · 正式发布
    </p>
    <p style="font-size:20px; color:#1a1a2e; line-height:1.6;">全量上线，覆盖全部目标用户。</p>
  </div>
</div>
```

时间线圆点的 `cy` 要与右侧卡片的垂直中心对齐（卡片 top + 高度一半）。

## 封面页模板

深底 + 大字 + 配图（右侧 40% 放图，左侧 60% 放字）。配图用 generate_image
生成「扁平插画风」主题图，导出到 `assets/cover.png`：

```html
<!DOCTYPE html>
<html lang="zh">
  <head>
    <meta charset="UTF-8" />
    <style>
      * {
        margin: 0;
        padding: 0;
        box-sizing: border-box;
      }
      body {
        width: 1280px;
        height: 720px;
        margin: 0;
        overflow: hidden;
        font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif;
        background: #16213e;
        color: #fff;
        position: relative;
      }
    </style>
  </head>
  <body>
    <div style="position:absolute; left:80px; top:180px; width:640px;">
      <p
        style="font-size:22px; color:#8ab4ff; letter-spacing:4px; margin-bottom:28px; font-weight:600;"
      >
        YANZHITI · 技术汇报
      </p>
      <h1 style="font-size:56px; font-weight:800; line-height:1.3; margin-bottom:32px;">
        AI 原生工作台<br />架构演进之路
      </h1>
      <p style="font-size:22px; color:#a0aec0; line-height:1.7;">
        从单体到 Agent 驱动的平台化转型实践
      </p>
      <p style="font-size:18px; color:#64748b; margin-top:64px;">汇报人：XXX　|　2026 年 11 月</p>
    </div>
    <img
      src="../assets/cover.png"
      alt="封面配图"
      style="position:absolute; right:0; top:0; width:512px; height:720px; object-fit:cover;"
    />
  </body>
</html>
```

注意 `img` 的 `src` 用相对路径 `../assets/cover.png`（slides/ 下一级）。
`object-fit:cover` 保证图片不变形地填满区域。

## 对比布局（左右分栏）

「方案 A vs 方案 B」或「改造前 vs 改造后」，左右各一张卡片 + 中间 VS 徽标：

```html
<div
  style="position:absolute; left:72px; top:170px; width:520px; height:480px; background:#fff5f5; border:2px solid #e63946; border-radius:16px; padding:36px;"
>
  <p style="font-size:26px; font-weight:700; color:#e63946; margin-bottom:24px;">改造前</p>
  <ul style="font-size:20px; color:#1a1a2e; line-height:2.2; list-style:none;">
    <li>· 手工部署，耗时 2 小时</li>
    <li>· 环境不一致，经常回滚</li>
    <li>· 无回滚机制，故障恢复慢</li>
  </ul>
</div>
<div
  style="position:absolute; left:688px; top:170px; width:520px; height:480px; background:#f0fdf9; border:2px solid #2ec4b6; border-radius:16px; padding:36px;"
>
  <p style="font-size:26px; font-weight:700; color:#2ec4b6; margin-bottom:24px;">改造后</p>
  <ul style="font-size:20px; color:#1a1a2e; line-height:2.2; list-style:none;">
    <li>· 一键部署，耗时 5 分钟</li>
    <li>· 容器化，环境完全一致</li>
    <li>· 自动回滚，故障恢复 &lt; 1 分钟</li>
  </ul>
</div>
<div
  style="position:absolute; left:596px; top:380px; width:88px; height:88px; background:#16213e; border-radius:50%; display:flex; align-items:center; justify-content:center;"
>
  <span style="font-size:30px; font-weight:800; color:#fff;">VS</span>
</div>
```

## 配图嵌入规范

- 用 `generate_image` 生成后 `media_export` 到 `assets/`，HTML 里 `<img src="../assets/xxx.png">`。
- 提示词加风格约束保证全册统一：「扁平插画风，蓝紫色调，白色背景，简洁构图，无文字」。
- 图片区域必须给显式 `width`/`height` + `object-fit:cover`，防止原图比例撑破布局。
- 一页最多 1-2 张配图；架构图/图表页不要再塞配图，会挤。

## 常见错误（截图审查重点盯这些）

| 错误           | 原因                                | 修法                              |
| -------------- | ----------------------------------- | --------------------------------- |
| 文字被裁掉一半 | 容器没留余量 / overflow hidden 切了 | 加宽容器或缩字号                  |
| 节点文字超出框 | SVG text 太长                       | 缩字号到 16px 或加宽 rect         |
| 图片裂图       | 路径错 / 图没导出到 assets          | 核对相对路径，重新 media_export   |
| 一半页面空白   | 只有一列内容                        | 加图表/卡片/配图填满              |
| 浅灰字看不清   | 对比度不足                          | 换深色字或加深底                  |
| SVG 箭头悬空   | marker 没定义 / 坐标算错            | 检查 defs 里 marker id 与引用一致 |
| 字体不一致     | 引了外部字体                        | 只用系统字体栈                    |
