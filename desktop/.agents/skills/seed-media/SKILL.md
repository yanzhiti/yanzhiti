---
name: seed-media
description: 用豆包 Seedream（生图）/ Seedance（生视频）系列模型产出图片与视频，含图生图、图生视频、批量出图。当用户说「用 Seedream 生图 / Seedance 做视频 / 豆包大模型画图 / 用这张图生成视频 / 图生视频 / 一批海报 / 5.5 出图 / 2.5 出视频」时使用。通过 generate_image / generate_video 的 model 参数指定 seedream/seedance 模型，走应用里配好的云端 provider。绝不在用户没要求时烧云端额度反复重试。
tools: [generate_image, generate_video, media_search, media_export, view_image, ask_user]
---

# Seedream / Seedance：豆包系生图与生视频

目标：稳定地用豆包 Seedream（图）/ Seedance（视频）模型产出素材，
不重复造后端 —— 这些模型已经作为云端 provider 接进 `generate_image`/`generate_video`。

## 铁律（违反即未完成）

1. **用户要了才烧额度**：云端生图/生视频花钱且慢。用户没明确要视频就别调 generate_video；
   生图优先 `media_search` 复用已有素材。
2. **模型版本如实说**：本应用按 provider 配置调用，当前内置识别的是
   `doubao-seedream-3-0-*`（图）与 `doubao-seedance-1-0-*`（视频，含 lite/pro 的 t2v/i2v）。
   用户点名 5.5 / 2.5 时：先按用户给的精确 model id 传；如果 provider 里没有，
   **如实告知当前接入版本**，不要假装用了 5.5/2.5。
3. **未配置先问不猜**：`generate_image`/`generate_video` 在后端没配时会弹配置对话框 ——
   等用户配好，别自己反复重试，用户取消就停。
4. **产物要落工作区传 `save_to`**：否则只留在媒体库、文档/页面引用不到。
5. **图生视频要先有首帧**：`first_frame` 用 `media_search` 的 ref 或工作区图片路径，
   不能凭空传一个不存在的图。

## 工具依赖

- `generate_image` — 参数：prompt、negative_prompt、count(1-8)、aspect_ratio、width/height、model（模型 id 覆盖）、reference（图生图，仅 OpenAI 兼容后端）、seed、save_to。云端按配置扣费。
- `generate_video` — 参数：prompt、aspect_ratio、duration(云端 4-15s)、resolution、model、first_frame（图生视频）、seed、save_to、timeout_seconds。
- `media_search` — 找已有素材 ref，避免重复生成；给 generate\_\* 的 reference/first_frame 提供 ref。
- `media_export` — 把媒体库产物导出到工作区 save_to 目录。
- `view_image` — 看出图结果，核对是否符合提示词、有没有废图。
- `ask_user` — 版本/比例/数量/是否接受云端扣费不确定时确认。

## 工作流

### 第 1 步：确认规格

向用户确认（或按合理默认并说明）：内容、风格、尺寸比例、数量、是否要 Seedream/Seedance 指定版本、
是否接受云端额度消耗。视频还要确认时长（4-15s）和是否图生视频。

### 第 2 步：图 / 视频分流

**生图（Seedream）**：

- 先 `media_search` 看有没有可复用的图；有就 `media_export` 到工作区，不必重新生成。
- 要新图 → `generate_image`：
  - prompt 写具体（主体 + 风格 + 光线 + 构图）。
  - 指定版本就传 `model: "<用户给的 seedream 模型 id>"`；用户没指定就省略用默认。
  - 图生图传 `reference`（media_search ref / `image#12` / 工作区路径），仅 OpenAI 兼容后端支持。
  - `save_to: "assets"` 让产物落到工作区。
  - 多张用 count，但先小批量（1-2 张）确认风格对了再放量。

**生视频（Seedance）**：

- 图生视频：先备好首帧图（`media_search` 拿 ref 或工作区路径），传 `first_frame`。
- `generate_video`：prompt 写清镜头运动；`duration` 4-15；`aspect_ratio` 按用途（横屏 16:9 / 竖屏 9:16）。
- 指定版本传 `model: "<seedance 模型 id>"`（当前内置前缀 `doubao-seedance-1-0-`，
  分 lite/pro、t2v/i2v；用户要 2.5 且 provider 没配就说明限制）。
- 视频异步，1-5 分钟，`timeout_seconds` 给足（默认 600）。

### 第 3 步：核对产物

- 出图：`view_image` 逐张看，废图/跑偏的按 seed 或改 prompt 重出（先问用户）。
- 出视频：工具返回产物路径后确认文件存在，抽帧核对可用 `bash` + ffmpeg
  （详见 video-post 技能的抽帧方法），但内容核对以用户观看为准。

## 任务契约（工作区布局）

```
assets/             generate_* 的 save_to 目标
  <name>.png / .mp4
```

## 失败处理

- 弹配置对话框：等用户在 UI 配好 provider / 模型 / key，用户取消就停止，不自动重试。
- 报「模型不存在 / 无权限」：说明当前 provider 未配置该版本，列出已接入的
  seedream-3.0 / seedance-1.0 系列让用户选，或请其在「设置 → 云端模型」添加。
- 生成超时：视频任务可能仍在云端跑，用 media_search 查是否已入库，不要重复提交扣双份费。
- 出图不符合预期：先问用户是否调整 prompt/seed 再重出，不要自己连出 8 张烧额度。
- 图生图/图生视频报「不支持 reference/first_frame」：当前后端不支持该能力，
  改用纯文生图/文生视频，或让用户切换到支持图生图的 provider。
