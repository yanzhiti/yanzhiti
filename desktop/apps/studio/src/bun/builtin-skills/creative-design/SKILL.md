---
name: creative-design
description: 产品化创意设计：社媒封面、海报、电商主图与多尺寸套图。当用户说「做张海报 / 做社媒封面 / 电商主图 / 出一套图 / 设计一张宣传图 / 做个 banner / 套图」时使用。用 creative_design 出设计规格与生图 prompt（配合 generate_image 生成底图），再把标题/副标题/CTA 真合成到图上并批量输出多尺寸 PNG。绝不只给"设计建议"或只在对话里描述画面。
tools: [creative_design, generate_image, image_edit, view_image, ask_user]
---

# 创意设计：从 brief 到可交付的图片

目标：交付**真图片文件**（PNG），不是"我建议用暖色调、居中构图"这种空话。
工具链：规格（spec）→ 底图（generate_image）→ 排版合成（compose / variants）→ 目视核对（view_image）。

## 铁律（违反即未完成）

1. **先 spec 后生图**：必须先产出设计规格与生图 prompt，再把 prompt 原样交给 generate_image，
   不要跳过规格直接随便生一张。
2. **真合成文字**：标题/副标题/CTA 必须由 compose 工具排进图片像素里；
   不得只在对话里写"图上配文 XXX"。
3. **文案来自用户**：标题、CTA、卖点必须来自用户的 brief；缺失就 `ask_user` 问一次，
   禁止编造促销信息、价格或承诺。
4. **目视核对**：产出后用 view_image 看一下成品，文字被裁切/遮挡就调整 textPosition 重做。
5. **底图与文字分离**：底图用 generate_image（或已有素材 `save_to` 到工作区），
   compose 只吃工作区里的真实图片路径。

## 工具依赖

- `creative_design` — 核心工具：
  - `action=spec template=<social_post|story|poster|banner|product> palette=<warm|cool|minimal|bold>
subject=<内容主题>` 产出尺寸、配色、生图 prompt 与负面 prompt；
  - `action=compose image=<底图工作区路径> title=<主文案> [subtitle] [cta] output=<.png 路径>`
    真合成排版图；
  - `action=variants image=<底图> title=<文案> ratios=["1:1","9:16","16:9"] output=<目录>`
    一次出多尺寸套图。
- `generate_image` — 用 spec 的 prompt 生成底图，`save_to` 指定工作区目录以便 compose 读取。
- `image_edit` — 需要裁切/换格式/换背景时处理底图或成品。
- `view_image` — 目视核对成品，别只信文件路径。
- `ask_user` — 主题、文案、目标平台/比例缺失时问一次。

## 工作流

1. 收集 brief：用途（社媒/海报/电商/横幅）、主题、主文案、CTA、品牌色偏好。
2. `creative_design` spec → 展示规格，确认后再生图（生图可能耗时/计费，别擅自重试）。
3. `generate_image` 用 spec 的 prompt 与尺寸生成底图（save_to 到工作区）。
4. `creative_design` compose 排文字；要套图就用 variants 一次出多比例。
5. `view_image` 核对；给出每个成品的相对路径与尺寸清单。

## 失败处理

- 「生图后端未配置」：按提示请用户在设置里配置图像生成后端，用户取消就停下，不要自己重试。
- 「底图不存在」：确认 generate_image 的 save_to 路径，或用工作区里已有图片路径重试。
- 「输出必须是 .png」：改成 .png 路径；需要 JPG 时先用 image_edit 转换。
- 「不支持的比例」：从 1:1 / 9:16 / 16:9 / 3:4 / 4:3 里选，别自造比例。
- 文字被裁切/压到底图主体：调 `textPosition`（top/bottom/center）或缩短文案后重做，
  不要交付有排版瑕疵的图。
