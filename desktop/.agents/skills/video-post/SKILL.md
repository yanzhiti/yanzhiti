---
name: video-post
description: 对已有视频做四件事——语音转字幕、画面文字识别、字幕擦除、字幕烧录。当用户说「给视频加字幕 / 把视频里的话转成字幕 / 识别画面上的字 / 去掉视频里的旧字幕 / 把 srt 烧进视频 / 提取视频字幕 / 视频字幕翻译替换」时使用。全部走本地真工具：video_* 系列（ffmpeg）+ transcribe_audio + ocr_frame。这是「处理已有视频」，生成新视频请用 generate_video。
tools:
  [
    video_probe,
    video_extract_audio,
    video_extract_frame,
    video_generate_srt,
    video_burn_subtitles,
    video_remove_subtitles,
    ocr_frame,
    transcribe_audio,
    view_image,
    read_file,
    ask_user,
  ]
---

# 视频后期：字幕与画面文字处理

目标：对**已有视频**做字幕/文字的四类处理，交付可用的 srt/vtt 字幕文件或成片。
生成新视频不归本技能（那用 `generate_video`）。

全部处理走专用真工具（本地 ffmpeg / PPOCR / ASR 引擎），不要再用 bash 手拼 ffmpeg 命令——
工具内部已处理路径转义、输出目录创建、超时等细节。

## 铁律（违反即未完成）

1. **区分四件事，别混**：
   - 语音转字幕（听声音写字）→ `video_extract_audio` + `transcribe_audio` + `video_generate_srt`
   - 画面文字识别（看画面读字）→ `video_extract_frame` + `view_image`/`ocr_frame`
   - 字幕擦除（去掉已有字）→ `video_remove_subtitles`（delogo 滤镜）
   - 字幕烧录（把字幕印进画面）→ `video_burn_subtitles`（subtitles 滤镜）
     用户说「加字幕」时先确认是「转语音」还是「烧录已有 srt」，别默认。
2. **先 probe 再动手**：`video_probe` 确认视频可读、时长/分辨率/编码正常，再进具体场景。
3. **字幕时间轴要对**：srt 时间戳必须来自转写返回的分段 start/end
   （`video_generate_srt` 已保证），不要整段均匀切分。
4. **擦除先定位再动手**：delogo 的 x/y/width/height 要从抽帧 + `view_image` 确定，
   不要凭猜测框一大块。
5. **先备份原片**：擦除/烧录都输出**新文件**（`*_out.mp4`），绝不覆盖原视频（工具已强制）。

## 工具依赖

- `video_probe` — ffprobe 探测视频时长/分辨率/编码（JSON），每个任务的第一步。
- `video_extract_audio` — 抽 16kHz 单声道 wav（参数 video/output），供 `transcribe_audio` 使用。
- `video_extract_frame` — 按秒抽一帧 PNG（参数 video/time/output），供读字与定位字幕框。
- `transcribe_audio` — 把抽出的 wav 转成带时间戳分段的文字，中文传 language=zh。
- `video_generate_srt` — 把转写分段（start/end/text 数组）写成 srt/vtt（参数 segments/output，
  后缀决定格式）。时间格式与排序由工具保证。
- `video_burn_subtitles` — 烧录 srt/vtt 进视频（video/subtitle/output/fontSize），Windows
  路径冒号转义已内置。
- `video_remove_subtitles` — delogo 擦除固定区域文字（video/output/x/y/width/height）。
- `view_image` — 看抽出的帧：读画面文字、确定字幕区域坐标、核对成片效果。
- `ocr_frame` — 用本地 PaddleOCR 识别帧内文字（比视觉读字更准、可批量；需装 OCR 引擎）。
- `read_file` — 读回字幕文件核对；读用户提供的 srt。
- `ask_user` — 需求不明确（加字幕还是烧录、擦哪块）时确认。

## 工作流

### 第 0 步：探测

`video_probe`（video=<路径>）——返回 JSON。文件不存在或 ffprobe 缺失会直接报错，按错误信息处理。

### 场景 A：语音转字幕

1. `video_extract_audio`：video=<视频>，output=<work>/audio.wav。
2. `transcribe_audio`：audio=<work>/audio.wav，language 按视频语种（中文 zh），diarize 按需。
3. `video_generate_srt`：把返回的分段原样传进 segments，output=<name>.srt（要 vtt 就改后缀）。
4. `read_file` 回读，检查序号连续、时间递增、无空条目。

### 场景 B：画面文字识别

1. `video_extract_frame` 抽关键帧（字幕/文字出现的时间点先粗抽几帧定位）。
2. `ocr_frame`（image=<帧路径>）读文字；看排版/上下文用 `view_image`。
3. 需要文字随时间变化就多抽几帧，按时间整理成清单交付。

### 场景 C：字幕擦除

1. `video_extract_frame` 抽一帧 → `view_image` 看清旧字幕的**位置与框大小**（x, y, w, h）。
2. `video_remove_subtitles`：video=<视频>，output=<name>\_out.mp4，x/y/width/height 来自第 1 步
   （框略大于文字，别盖到画面主体）。
3. `video_extract_frame` 抽同一时间点 → `view_image` 确认字没了、画面没被糊成大块。

### 场景 D：字幕烧录

1. 确认已有 srt（用户给的，或场景 A 生成的）；`read_file` 检查内容。
2. `video_burn_subtitles`：video=<视频>，subtitle=<srt>，output=<name>\_out.mp4，fontSize 默认 24。
3. `video_extract_frame` 抽一帧 → `view_image` 确认字幕出现且位置合适、没被裁切。

## 任务契约（工作区布局）

```
<work>/audio.wav          抽出的音频（场景 A）
<work>/frame-*.png        抽出的帧（场景 B/C/D）
<name>.srt / .vtt         字幕文件（场景 A 产物）
<name>_out.mp4            成片（场景 C/D，不覆盖原片）
```

## 失败处理

- 工具报「未找到 ffmpeg/ffprobe」：给出对应平台的安装方式（winget/apt/brew），
  装好后重试一次即可，不用 bash 反复试命令。
- `transcribe_audio` 报引擎未配置：引导到「设置 → 语音」，配好后从「抽音频」那步重来。
- `ocr_frame` 报 OCR 失败：按报错里的指引安装 PaddleOCR 引擎并下载模型；装不了就退回
  `view_image` 视觉读字，并告知用户精度差异。
- srt 时间轴错乱（重叠/倒序）：检查传入 segments 的 start/end 是否来自同一份转写结果，
  按时间排序后重新调 `video_generate_srt`，不要交付时间轴乱的字幕。
- delogo 擦除留下明显马赛克块：框选太大或文字在动态背景上。改用更小的框、多帧定位，
  或告知用户该片段动态背景无法干净擦除，建议换源。
- 烧录报编码错误（subtitles 滤镜不支持）：检查 ffmpeg 是否带 libass；仍失败如实告知，不反复盲试。
- 长视频烧录/擦除超过 5 分钟超时：分段处理或告知用户预计耗时，不静默丢弃。
