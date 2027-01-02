---
name: computer-use
description: 用「看屏幕 → 操作 → 再截图验证」的闭环完成桌面 GUI 任务。当用户说「帮我操作电脑 / 打开某个软件点一下 / 在桌面应用里填个表 / 处理弹窗 / 文件选择器里选文件 / 远程桌面 / 看看屏幕上现在是什么」时使用；也适用于浏览器自动化覆盖不到的原生桌面应用。网页内操作优先用 browser_control，本技能用于**桌面级** GUI。绝不凭记忆盲点，每一步都要有截图依据。
tools:
  [computer_control, screenshot, view_image, desktop, browser_control, process_manage, ask_user]
---

# 操作电脑：看→点→验的桌面闭环

目标：像人一样**看着屏幕操作**原生桌面应用 —— 每一步动作前先看当前屏幕，
动作后再截图确认结果，错了能退回来。不是凭记忆盲发按键。

核心动作由专用工具 `computer_control` 完成（真实键鼠控制：Windows SendInput /
macOS osascript / Linux xdotool），不要再用 bash 拼 SendKeys 命令模拟点击。

## 铁律（违反即未完成）

1. **先截图后动作**：任何鼠标点击/键入之前，必须先 `screenshot` + `view_image` 看清当前界面。
   没看过屏幕就下指令 = 盲操作，是失败态。
2. **一次一步，逐步验证**：一次只做一个动作（一次点击 / 一段文字），然后立刻重新截图确认。
   不要连发一串按键再指望结果对。
3. **坐标来自截图，不靠猜**：点击坐标从当前截图的实际像素位置读出；分辨率变化时重新截图，
   不复用旧坐标。
4. **破坏性动作先确认**：关闭未保存文档、删除文件、确认付款/提交这类不可逆操作，
   先 `ask_user` 确认，或明确告知后执行。
5. **网页优先 browser_control**：目标在浏览器里时用 `browser_control`（DOM 级，稳定），
   只有原生窗口/系统弹窗/文件选择器才用本技能的系统级输入。
6. **权限与边界**：只操作当前用户桌面上可见的窗口，不尝试绕过系统权限弹窗、
   不读取其他用户会话的屏幕。

## 工具依赖

- `computer_control` — 真实键鼠控制，五个 action：
  `click`（x/y，可选 button=left/right/middle、double）、`type`（text，支持中文）、
  `key`（key=Enter/Tab/Escape/ArrowUp…，可选 modifiers=["ctrl","alt","shift","cmd"]）、
  `scroll`（deltaY 正=向上/负=向下，可选先定位 x/y）、`move`（x/y）。
  坐标 = 主屏像素，与 `screenshot` 输出一致。
- `screenshot` — 截当前主屏存到工作区 PNG（参数 output 为工作区相对路径），随后必须 `view_image` 才能看到内容。
- `view_image` — 查看截图，读出窗口位置、按钮坐标、当前状态。
- `desktop` — action=open_path 打开文件夹/文件、reveal_file 定位文件、notify 通知、open_url 在右侧面板开网页。
- `browser_control` — 网页内导航/点击/填表/下载（DOM 级），桌面任务里凡是网页部分都交给它。
- `process_manage` — action=list 看占用高的进程 / kill 结束卡死的 GUI 进程。
- `ask_user` — 不可逆操作前确认，或屏幕信息不足以判断时求助。

## 工作流

### 第 0 步：判断走哪条路

- 目标是**网页** → 用 `browser_control`，不要进本技能。
- 目标是**原生应用 / 系统设置 / 弹窗 / 文件选择器 / 远程桌面** → 继续。
- 只是想**打开**文件或文件夹看一眼 → `desktop:open_path` 就够了，不需要点击模拟。

### 第 1 步：看清楚（每轮循环入口）

1. `screenshot` 存到 `qa/screen-NN.png`（NN 递增，留档）。
2. `view_image` 打开它，回答三个问题：
   - 当前前台是什么窗口？是不是目标窗口？
   - 要操作的元素（按钮/输入框/菜单）在哪个坐标？
   - 有没有意外弹窗、错误提示、模态框挡住了？
3. 不是目标窗口 → 先用 `desktop:open_path` 或系统命令启动/激活应用，再回第 1 步。

### 第 2 步：做一个动作

用 `computer_control` 执行，坐标 X/Y 来自第 1 步截图且必须是**当前**截图读出的值：

- **点击**：`{ action: "click", x: X, y: Y }`；右键加 `button: "right"`，双击加 `double: true`。
- **键入文字**：`{ action: "type", text: "要输入的文本" }`（中文等 Unicode 由工具内部走
  KEYEVENTF_UNICODE，Windows 下也能正确键入；文本 >2000 字符要分段）。
- **按键**：`{ action: "key", key: "Enter" }`；组合键加修饰键，
  如 `{ action: "key", key: "c", modifiers: ["ctrl"] }` 或 `{ action: "key", key: "F4", modifiers: ["alt"] }`。
- **滚动**：`{ action: "scroll", deltaY: -3 }`（负=向下，正=向上，单位=滚轮格）。
- **移动光标**：`{ action: "move", x: X, y: Y }`（悬停展示 tooltip 用）。

### 第 3 步：验结果（每轮循环出口）

再 `screenshot` + `view_image`，确认：

- 预期的界面变化发生了吗？（窗口切换、输入框有内容、对话框关闭）
- 有没有新弹窗 / 报错？
- 动作没生效或点错了 → 回到第 1 步重新定位，**不要**在原坐标上盲重试。

### 第 4 步：收尾

- 任务完成后截图留档，简短汇报「做了哪几步、最终屏幕状态」。
- GUI 进程卡死 → `process_manage:list` 找到 PID，`kill` 后重新走第 1 步。
- 涉及文件产物 → `desktop:reveal_file` 帮用户在文件管理器里定位，方便核对。

## 任务契约（工作区布局）

```
qa/screen-01.png   ... 每一步的截图，按序号留档
qa/screen-NN.png
```

- 截图按序号命名，不覆盖 —— 出问题时能回看「点错之前是什么样」。
- 每轮循环 = 一次「截图 → 动作 → 截图」，不合并多轮。

## 失败处理

- `screenshot` 报「无桌面环境 / headless」：当前机器没有可截屏的图形会话，
  改用 `browser_control` 做网页任务，或告诉用户此任务需要图形桌面。
- `computer_control` 报权限被拒（macOS osascript / Linux xdotool）：macOS 需要
  系统设置→隐私与安全性→辅助功能授权；Linux 需要 X11/Wayland 会话权限。给出具体授权路径，
  不要反复盲重试。
- `computer_control: type` 报「部分字符被前台窗口丢弃」：焦点在输入期间变了（比如弹窗抢焦点）。
  重新截图确认焦点位置，改用分段短文本重试。
- Windows 下按 win 键报不支持：SendKeys 无 Windows 键原语，改用 `desktop` 打开开始菜单替代，
  或请用户手动按。
- 点击后界面没变化且连续 3 次定位都失败：停下，把最后一张截图和尝试过的坐标贴给用户，
  请求人工接管 —— 继续盲点只会越点越乱。
- 系统弹窗要求管理员/密码：`ask_user`，本技能不处理凭据与提权。
