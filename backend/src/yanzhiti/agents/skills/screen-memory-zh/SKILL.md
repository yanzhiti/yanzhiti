---
name: screen-memory
description: "当用户希望 YanZhiTi 结合『我最近在屏幕上/麦克风里做了什么』这类个人活动记忆时使用本 skill。它把本地运行的 ScreenPIPE (https://github.com/mediar-ai/screenpipe) 的 24/7 屏幕+音频记录作为外部数据源，经本地 SQLite/API 拉取可访问性树、OCR 与语音转录，注入主动记忆（proactive memory），无需把截图发给任何云端。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🧠"
    requires: {}
---
# 屏幕记忆（ScreenPIPE 数据源）

把 **ScreenPIPE** 的 local-first 个人活动记录接入 YanZhiTi 主动记忆。
ScreenPIPE 在本地 24/7 录制屏幕与麦克风，产出统一时序记忆：
`(timestamp, app, window, ocr_text, a11y_tree, audio_transcript)`，存于本地 SQLite。

YanZhiTi 不重新实现采集，而是作为**消费方**读取 ScreenPIPE 本地数据，
既借其成熟采集链路，又保持数据本地优先（隐私友好）。

## 前置条件

- 已安装并运行 ScreenPIPE：`https://github.com/mediar-ai/screenpipe`
  （`brew install screenpipe` 或下载桌面端，默认在 `localhost:3030` 提供 API、
  在 `~/.screenpipe/db.sqlite` 落库）。
- 未安装/未运行时，本 skill 安全降级：脚本返回清晰错误提示，不会把
  任何内容发往外部。

## 能力

1. **检索最近上下文**：`search` —— 按关键词从可访问性树/OCR/转录中检索。
2. **时间线回顾**：`timeline` —— 取最近 N 分钟的屏幕活动片段。
3. **状态检查**：`status` —— 确认 ScreenPIPE 是否在线。

## 用法（经 execute_shell_command 调用脚本）

先确认在线：

```bash
python "skills/screen-memory-zh/scripts/screenpipe_client.py" status
```

检索最近 2 小时与"会议"相关的内容：

```bash
python "skills/screen-memory-zh/scripts/screenpipe_client.py" search \
  --query "会议" --since-minutes 120 --limit 10
```

也可改用 ScreenPIPE 本地 HTTP API（需已运行 screenpipe 服务）：

```bash
python "skills/screen-memory-zh/scripts/screenpipe_client.py" search \
  --query "meeting" --use-api
```

回顾最近 1 小时屏幕时间线：

```bash
python "skills/screen-memory-zh/scripts/screenpipe_client.py" timeline \
  --since-minutes 60 --limit 20
```

## 接入主动记忆（proactive）

拉取结果可经 `proactive_responder` 注入：把 `timeline` 的输出作为
"用户当前上下文"的旁证，在生成主动提醒/总结时参考。典型模式：

1. 调用 `timeline` 取最近片段。
2. 将片段中的 `app`/`window`/`text` 摘要后写入工作区记忆目录
   （ReMe 的 `daily_dir` / `watch_dirs`），让后续检索自然包含屏幕上下文。
3. 提示用户：屏幕数据全部留在本地，YanZhiTi 只在本地读取。

## 安全与隐私

- 默认只读本地 SQLite/API，绝不向外部网络上传截图或文本。
- 屏幕记忆属于高敏感数据：仅在用户明确要求"结合我最近在做什么"时读取。
- 若工作区处于严格隐私模式（如 `macos_sandbox` 启用、或用户声明无屏采），
  不要调用本 skill，直接说明限制。
- 写入记忆前对用户可见片段做必要脱敏（去除明显密码框/银行窗口的 OCR 文本）。
