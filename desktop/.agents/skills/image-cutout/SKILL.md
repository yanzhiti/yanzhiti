---
name: image-cutout
description: 抠图/去背景与图片元信息查询。当用户说「去掉这张图的背景 / 抠出主体 / 换透明底 / 把人像扣出来 / 做张透明 PNG / 看这张图多大什么格式 / 裁剪缩放图片」时使用。用 image_edit 的 remove_bg 动作（本地 rembg/u2net，产出透明 PNG）真正抠图，用 image_edit 的 resize/crop/convert 与 view_image 做后续处理与核对。绝不把「纯色底」当成透明背景交付。
tools: [image_edit, image_metadata, view_image, read_file, ask_user]
---

# 图像处理：抠图与元信息

目标：把主体从背景里**真正抠出来**（带 alpha 透明通道的 PNG），或查询/调整图片尺寸格式。
「背景换成白色」不等于抠图 —— 那只是填色，不是透明。

## 铁律（违反即未完成）

1. **真透明才算抠图**：remove_bg 的输出必须是带 alpha 的 PNG。
   不要提交一张白底/绿底图说「背景去掉了」。
2. **先看图再抠**：抠之前 `view_image` 看清主体是什么、背景复不复杂；
   多主体或主体贴背景色时先 `ask_user` 确认抠哪个。
3. **引擎没装先引导安装**：`image_edit:rembg_status` 查状态，未装就
   `image_edit:rembg_install`（一次性，会下载模型）；不要在没装时反复调 remove_bg。
4. **不覆盖原图**：输出到新文件（`*_nobg.png`），原图保留。
5. **抠完必须验**：`view_image` 打开结果，确认主体完整、边缘干净、背景透明。

## 工具依赖

- `image_edit` — 动作：rembg_status（只读查引擎状态）、rembg_install（安装 rembg[cpu]，长操作）、remove_bg（抠图，输出必须是 .png）、resize/crop/convert/grayscale/flatten（Sharp 常规编辑）。输入输出都在工作区内。
- `image_metadata` — 查图片元信息：尺寸/格式/通道/色彩空间/透明通道/文件大小（参数 path）。
  抠图前先查一眼尺寸与格式，比靠 convert 返回值套信息更直接。
- `view_image` — 查看原图与抠图结果，核对主体/边缘/透明。
- `read_file` — 读回路径核对；本次主要靠 view_image。
- `ask_user` — 多主体、主体不明确、是否真要透明底时确认。

## 工作流

### 第 1 步：确认任务与图片

1. `view_image` 看原图：主体是什么、几个、背景复杂度。
2. 多主体/主体不清 → `ask_user`：「抠哪个？」
3. 只要尺寸/格式信息 → 直接 `image_metadata`（path=图片路径）拿
   尺寸/格式/透明通道/文件大小，跳到第 4 步。

### 第 2 步：确认抠图引擎

`image_edit` action=`rembg_status`：

- 显示「引擎已安装：是」→ 进第 3 步。
- 显示「否」→ `ask_user` 说明「抠图引擎首次使用需安装 rembg（含约 176MB u2net 模型）」，
  同意后执行 `image_edit` action=`rembg_install`；安装失败按错误提示（多为网络/Python 版本）处理。

### 第 3 步：抠图

`image_edit`：

- action=`remove_bg`，input=原图工作区相对路径，output=`<name>_nobg.png`（**必须 .png**）。
- 首次调用会加载模型，较慢（几十秒），耐心等一次，不要中途重复提交。
- 成功后 `view_image` 打开 `*_nobg.png`：
  - 主体完整？边缘有没有毛边/残留背景？
  - 背景是真透明（查看器显示为棋盘格）？
- 不满意：换模型无法在本技能里直接指定时用 `bash` 调 rembg 其它模型需谨慎；
  通常先确认是不是「主体贴背景色」导致，必要时 `ask_user` 换一张对比度高的原图。

### 第 4 步：后续处理（按需）

- 改尺寸：`image_edit` action=`resize`（width/height/fit）。
- 裁剪：`image_edit` action=`crop`（left/top/width/height）。
- 换格式：`image_edit` action=`convert`（注意 JPEG 无透明，透明需求保持 PNG/WebP）。
- 需要白底成品（非透明）：`image_edit` action=`flatten`（bg_r/g/b），
  **先交付透明版，再额外交付白底版**，别只留白底。

## 任务契约（工作区布局）

```
<input image>          原图（保留）
<name>_nobg.png        透明 PNG（主产物）
<name>_white.png       白底版（用户要时额外产出）
```

## 失败处理

- `rembg_status` 报「Python 未找到」：请用户装 Python 3.10–3.13 后重试，
  本技能不自动安装 Python。
- `rembg_install` 失败（pip/网络）：把日志尾部给用户，提示可能是网络或代理；
  不要循环安装。
- `remove_bg` 报「引擎未安装」：回到第 2 步走安装流程。
- `remove_bg` 报超时且提示首次下载：模型约 176MB，首次运行上限 40 分钟（实测普通网络
  ~25 分钟）；中断后重试支持续传。网络受限环境可手动下载 u2net.onnx 放入模型目录，
  路径见报错信息。不要反复提交同一任务。
- 抠图结果主体缺失/背景没去掉：多为原图主体与背景色接近或多主体，
  `ask_user` 确认抠哪个或换图，不要连试多次把工作区塞满失败产物。
- 输出格式传了 .jpg：工具会报「remove_bg 必须输出 PNG」，改成 .png 重试。
- 透明 PNG 在某些查看器里显示黑底：这是查看器不渲染 alpha，不是抠图失败；
  用 `flatten` 生成白底版给用户核对。
