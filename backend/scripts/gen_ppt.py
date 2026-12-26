# -*- coding: utf-8 -*-
"""Generate PPT: 衍智体 — 领域专家库与多渠道Skill分发"""
from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
import os

# ── Color Palette ──
C_PRIMARY   = RGBColor(0x1A, 0x56, 0xDB)   # 深蓝
C_ACCENT    = RGBColor(0xE8, 0x5D, 0x26)   # 橙色强调
C_DARK      = RGBColor(0x1F, 0x1F, 0x1F)   # 深黑
C_GRAY      = RGBColor(0x66, 0x66, 0x66)   # 灰色
C_LIGHT_BG  = RGBColor(0xF5, 0xF7, 0xFA)   # 浅灰背景
C_WHITE     = RGBColor(0xFF, 0xFF, 0xFF)
C_GREEN     = RGBColor(0x0F, 0x8A, 0x4F)   # 绿色
C_RED       = RGBColor(0xD4, 0x2B, 0x2B)   # 红色

prs = Presentation()
prs.slide_width  = Inches(13.333)
prs.slide_height = Inches(7.5)
W = prs.slide_width
H = prs.slide_height

def add_bg(slide, color=C_WHITE):
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = color

def add_rect(slide, left, top, width, height, fill_color, line_color=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, left, top, width, height)
    shape.fill.solid()
    shape.fill.fore_color.rgb = fill_color
    if line_color:
        shape.line.color.rgb = line_color
        shape.line.width = Pt(1)
    else:
        shape.line.fill.background()
    return shape

def add_textbox(slide, left, top, width, height, text, font_size=18,
                color=C_DARK, bold=False, alignment=PP_ALIGN.LEFT, font_name="微软雅黑"):
    txBox = slide.shapes.add_textbox(left, top, width, height)
    tf = txBox.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = text
    p.font.size = Pt(font_size)
    p.font.color.rgb = color
    p.font.bold = bold
    p.font.name = font_name
    p.alignment = alignment
    return txBox

def add_title_bar(slide, title_text, subtitle_text=""):
    bar = add_rect(slide, 0, 0, W, Inches(1.2), C_PRIMARY)
    add_textbox(slide, Inches(0.6), Inches(0.15), Inches(10), Inches(0.7),
                title_text, font_size=32, color=C_WHITE, bold=True)
    if subtitle_text:
        add_textbox(slide, Inches(0.6), Inches(0.75), Inches(10), Inches(0.4),
                    subtitle_text, font_size=16, color=RGBColor(0xCC,0xDD,0xFF))
    # accent line
    add_rect(slide, 0, Inches(1.2), W, Inches(0.06), C_ACCENT)

def add_table(slide, left, top, width, height, rows, cols, data,
              header_color=C_PRIMARY, font_size=13):
    table_shape = slide.shapes.add_table(rows, cols, left, top, width, height)
    table = table_shape.table
    for i, row_data in enumerate(data):
        for j, cell_text in enumerate(row_data):
            cell = table.cell(i, j)
            cell.text = str(cell_text)
            for paragraph in cell.text_frame.paragraphs:
                paragraph.font.size = Pt(font_size)
                paragraph.font.name = "微软雅黑"
                if i == 0:
                    paragraph.font.bold = True
                    paragraph.font.color.rgb = C_WHITE
                else:
                    paragraph.font.color.rgb = C_DARK
            if i == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = header_color
            elif i % 2 == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = C_LIGHT_BG
    return table_shape

# ════════════════════════════════════════════
# SLIDE 1: Cover
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])  # blank
add_bg(slide, C_PRIMARY)
add_rect(slide, 0, H - Inches(0.08), W, Inches(0.08), C_ACCENT)

add_textbox(slide, Inches(1), Inches(1.5), Inches(11), Inches(1.2),
            "衍 智 体", font_size=72, color=C_WHITE, bold=True, alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(1), Inches(2.8), Inches(11), Inches(0.8),
            "YanZhiTi — 领域专家库 × 多渠道 Skill 分发", font_size=36, color=C_WHITE, alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(1), Inches(3.8), Inches(11), Inches(0.6),
            "从工程技能到 63 个中国业务场景的一键覆盖", font_size=24, color=RGBColor(0xCC,0xDD,0xFF), alignment=PP_ALIGN.CENTER)

# separator
add_rect(slide, Inches(4.5), Inches(4.7), Inches(4.3), Inches(0.04), C_ACCENT)

add_textbox(slide, Inches(1), Inches(5.2), Inches(11), Inches(0.5),
            "276 个 AI 智能体  |  20 个部门  |  63 个中国原创场景  |  Apache 2.0 开源",
            font_size=18, color=RGBColor(0xAA,0xCC,0xFF), alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(1), Inches(6.2), Inches(11), Inches(0.4),
            "2026 年 8 月", font_size=16, color=RGBColor(0x88,0xAA,0xDD), alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 2: What is 衍智体
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "衍智体是什么", "你的 AI 个人助理平台")

data = [
    ["维度", "说明"],
    ["定位", "个人 AI 助理平台，安装极简、本地与云端均可部署"],
    ["核心", "多智能体协作 + Skills 扩展 + 记忆进化 + 自进化引擎"],
    ["渠道", "钉钉、飞书、微信、Discord、Telegram 等 20+ 渠道"],
    ["模型", "云端模型 + 本地模型(OpenVINO GPU加速) + 混合路由"],
    ["安全", "多层安全防护 + 价值对齐护栏 + 工具白名单"],
    ["开源", "Apache 2.0，GitHub 2600+ Star"],
]
add_table(slide, Inches(0.8), Inches(1.6), Inches(11.7), Inches(4.5), 7, 2, data)

add_textbox(slide, Inches(0.8), Inches(6.3), Inches(11), Inches(0.6),
            "一句话：懂你所需，伴你左右。", font_size=24, color=C_PRIMARY, bold=True, alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 3: Core Capabilities
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "核心能力全景", "七大核心能力，覆盖 AI 助理全场景")

capabilities = [
    ("多通道对话", "20+ 渠道\n钉钉/飞书/微信\nDiscord/Telegram"),
    ("多智能体协作", "独立 Agent\n各有配置/记忆/技能\n智能体间通信(A2A)"),
    ("Skills 扩展", "内置+自定义技能\nPDF/Office/新闻摘要\nTerraform/阿里云CLI"),
    ("记忆进化", "从交互中学习\n反思经验\n主动服务"),
    ("本地模型", "OpenVINO GPU\nQwen3 本地推理\n完全离线运行"),
    ("多层安全", "工具防护\n文件访问控制\n价值对齐护栏"),
    ("自进化引擎", "反馈闭环\n失败自愈\n技能提炼"),
]

for i, (title, desc) in enumerate(capabilities):
    col = i % 4
    row = i // 4
    left = Inches(0.5 + col * 3.15)
    top = Inches(1.6 + row * 2.8)
    box = add_rect(slide, left, top, Inches(2.9), Inches(2.5), C_LIGHT_BG, C_PRIMARY)
    add_textbox(slide, left + Inches(0.2), top + Inches(0.15), Inches(2.5), Inches(0.5),
                title, font_size=20, color=C_PRIMARY, bold=True, alignment=PP_ALIGN.CENTER)
    add_rect(slide, left + Inches(0.3), top + Inches(0.65), Inches(2.3), Inches(0.03), C_ACCENT)
    add_textbox(slide, left + Inches(0.2), top + Inches(0.8), Inches(2.5), Inches(1.5),
                desc, font_size=14, color=C_GRAY, alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 4: Pain Points
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "痛点 — 为什么需要领域专家？", "当前 AI 助手的困境")

pain_data = [
    ["痛点", "具体表现", "影响"],
    ["只有工程视角", "AI 助手擅长写代码，但不懂营销、法务、供应链", "业务人员无法使用 AI 助手"],
    ["中国场景缺失", "不理解小红书运营、钉钉集成、百度SEO、政务ToG", "海外模型产出不可用"],
    ["角色切换成本高", "每次换场景都要重新写 Prompt", "无法复用专家经验，效率低"],
    ["渠道孤岛", "不同渠道(钉钉/飞书/微信)各自为战", "同一专家能力无法跨渠道复用"],
    ["工程与业务割裂", "工程师写代码、业务人员用Excel", "两者无法在同一AI工作流中协作"],
]
add_table(slide, Inches(0.5), Inches(1.6), Inches(12.3), Inches(4.0), 6, 3, pain_data, font_size=14)

add_rect(slide, Inches(1), Inches(6.0), Inches(11.3), Inches(1.0), RGBColor(0xFF,0xF0,0xE0))
add_textbox(slide, Inches(1.3), Inches(6.1), Inches(10.7), Inches(0.8),
            "核心矛盾：AI 助手 = 工程专家，但企业需要的是 工程 + 业务 + 行业 的全能团队",
            font_size=20, color=C_RED, bold=True, alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 5: Solution Overview
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "解决方案 — 领域专家库 + 多渠道 Skill 分发", "两大创新，一次解决")

# Left box
add_rect(slide, Inches(0.5), Inches(1.6), Inches(5.8), Inches(5.2), C_LIGHT_BG, C_PRIMARY)
add_textbox(slide, Inches(0.8), Inches(1.8), Inches(5.2), Inches(0.5),
            "① 领域专家库 (agency-agents-zh)", font_size=22, color=C_PRIMARY, bold=True)
add_rect(slide, Inches(1.0), Inches(2.35), Inches(4.8), Inches(0.03), C_ACCENT)

expert_items = [
    "276 个 AI 智能体，覆盖企业全职能",
    "213 个英文翻译 + 63 个中国原创",
    "营销·法务·供应链·政务·金融",
    "钉钉·飞书·微信·小红书·抖音",
    "高考·留学·直播电商·私域流量",
    "20 个部门：从CEO到测试工程师",
]
for idx, item in enumerate(expert_items):
    add_textbox(slide, Inches(1.0), Inches(2.6 + idx * 0.55), Inches(5.0), Inches(0.5),
                f"▸ {item}", font_size=16, color=C_DARK)

# Right box
add_rect(slide, Inches(6.8), Inches(1.6), Inches(5.8), Inches(5.2), C_LIGHT_BG, C_ACCENT)
add_textbox(slide, Inches(7.1), Inches(1.8), Inches(5.2), Inches(0.5),
            "② 多渠道 Skill 分发", font_size=22, color=C_ACCENT, bold=True)
add_rect(slide, Inches(7.3), Inches(2.35), Inches(4.8), Inches(0.03), C_PRIMARY)

channel_items = [
    "一次定义，多渠道生效",
    "钉钉机器人 ← 加载营销专家",
    "飞书机器人 ← 加载法务专家",
    "微信公众号 ← 加载内容专家",
    "Web 控制台 ← 全量专家可用",
    "桌面宠物 ← 随身助手 + 专家",
]
for idx, item in enumerate(channel_items):
    add_textbox(slide, Inches(7.3), Inches(2.6 + idx * 0.55), Inches(5.0), Inches(0.5),
                f"▸ {item}", font_size=16, color=C_DARK)

# ════════════════════════════════════════════
# SLIDE 6: 20 Departments
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "领域专家库 — 20 个部门全景", "276 个 AI 智能体，覆盖企业全职能")

dept_data = [
    ["部门", "数量", "代表角色"],
    ["公司经营", "7", "CEO、CTO、CFO、CMO、COO"],
    ["工程", "42", "前端/后端/架构/AI/DevOps/安全/SRE"],
    ["设计", "10", "UI/UX/品牌/视觉叙事/视频提示词"],
    ["营销", "42", "小红书/抖音/微信/B站/百度SEO/私域/直播电商"],
    ["金融", "9", "财务分析/税务/风控/港股合规/发票管理"],
    ["法务", "2", "合同审查(民法典)/制度撰写(个保法)"],
    ["供应链", "5", "库存预测/供应商评估/物流优化/服装工厂"],
    ["人力", "2", "招聘(Boss直聘)/绩效(OKR/KPI)"],
    ["游戏开发", "20", "Unity/Unreal/Godot/Roblox/Blender"],
    ["安全", "10", "威胁检测/安全工程/SOC"],
    ["测试", "9", "API测试/性能/无障碍/嵌入式QA"],
    ["学术", "6", "历史/心理/人类学/学习规划(考研考公)"],
    ["GIS", "13", "三维场景/BIM/无人机测绘/GeoAI"],
    ["专项", "58", "商业战略/政务售前/高考志愿/AI治理/定价"],
]
add_table(slide, Inches(0.5), Inches(1.5), Inches(12.3), Inches(5.5), 15, 3, dept_data, font_size=12)

# ════════════════════════════════════════════
# SLIDE 7: 63 China Scenarios
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "63 个中国原创场景 — 海外模型覆盖不到", "深耕中国市场，补全海外 AI 的能力盲区")

china_data = [
    ["领域", "代表角色", "场景价值"],
    ["国内营销", "小红书运营、抖音策略、B站策略、快手策略、\n微信视频号、私域流量、直播电商教练、知识付费",
     "中国社交媒体生态完全不同于海外，\n需要懂平台算法、社区文化、合规边界"],
    ["国内工程", "钉钉集成、飞书集成、微信小程序、\n国内网络工程师(华为/华三/锐捷)、上位机",
     "中国企业IT基础设施的本土化集成需求"],
    ["政务ToG", "政务数字化售前顾问、AI治理政策专家、\n企业风险评估师",
     "政务项目售前、等保合规、数据安全法合规"],
    ["金融财税", "金融风控(支付宝/微信/银联)、\n发票管理(金税系统)、港股合规",
     "中国金融监管体系的专属专家"],
    ["供应链", "服装工厂规划、物流路线优化(中国快递)、\n供应商评估",
     "制造业与物流的本土化需求"],
    ["人力法务", "招聘(Boss直聘/猎聘)、绩效(OKR/KPI)、\n合同审查(民法典)、制度撰写(个保法)",
     "中国劳动法与招聘生态"],
    ["生活服务", "高考志愿填报、留学规划、旅行规划、\n鉴定评估、新闻情报官",
     "面向C端的中国特色生活场景"],
]
add_table(slide, Inches(0.3), Inches(1.5), Inches(12.7), Inches(5.5), 8, 3, china_data, font_size=12)

# ════════════════════════════════════════════
# SLIDE 8: Multi-channel Architecture
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "多渠道 Skill 分发 — 架构", "一次加载，全渠道生效")

# Center: 衍智体 core
core_box = add_rect(slide, Inches(4.5), Inches(2.0), Inches(4.3), Inches(1.5), C_PRIMARY)
add_textbox(slide, Inches(4.5), Inches(2.2), Inches(4.3), Inches(0.5),
            "衍智体核心引擎", font_size=22, color=C_WHITE, bold=True, alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(4.5), Inches(2.8), Inches(4.3), Inches(0.5),
            "角色加载 · Skill调度 · 记忆管理", font_size=14, color=RGBColor(0xCC,0xDD,0xFF), alignment=PP_ALIGN.CENTER)

# Top: Expert library
top_box = add_rect(slide, Inches(3.5), Inches(0.5), Inches(6.3), Inches(1.1), C_LIGHT_BG, C_ACCENT)
add_textbox(slide, Inches(3.5), Inches(0.6), Inches(6.3), Inches(0.4),
            "agency-agents-zh 领域专家库", font_size=18, color=C_ACCENT, bold=True, alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(3.5), Inches(1.05), Inches(6.3), Inches(0.4),
            "276 个角色定义 (.md) → 衍智体 Skill 格式转换 → 一键加载", font_size=13, color=C_GRAY, alignment=PP_ALIGN.CENTER)

# Bottom: Channels
channels = [
    ("钉钉", "营销专家\n法务专家"),
    ("飞书", "项目管理\n文档协作"),
    ("微信", "内容运营\n客服响应"),
    ("Web控制台", "全量276\n专家可用"),
    ("桌面宠物", "随身助手\n+ 专家"),
    ("Discord", "技术支持\n社区运营"),
]
for i, (ch, desc) in enumerate(channels):
    left = Inches(0.5 + i * 2.1)
    top = Inches(4.2)
    box = add_rect(slide, left, top, Inches(1.9), Inches(2.2), C_LIGHT_BG, C_PRIMARY)
    add_textbox(slide, left, top + Inches(0.1), Inches(1.9), Inches(0.4),
                ch, font_size=16, color=C_PRIMARY, bold=True, alignment=PP_ALIGN.CENTER)
    add_rect(slide, left + Inches(0.2), top + Inches(0.55), Inches(1.5), Inches(0.03), C_ACCENT)
    add_textbox(slide, left + Inches(0.1), top + Inches(0.7), Inches(1.7), Inches(1.2),
                desc, font_size=12, color=C_GRAY, alignment=PP_ALIGN.CENTER)

# Arrow labels
add_textbox(slide, Inches(5.5), Inches(1.6), Inches(2.3), Inches(0.4),
            "▼ 格式转换 ▼", font_size=14, color=C_ACCENT, bold=True, alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(5.5), Inches(3.6), Inches(2.3), Inches(0.4),
            "▼ 渠道分发 ▼", font_size=14, color=C_ACCENT, bold=True, alignment=PP_ALIGN.CENTER)

print("Slide 8 done")

# ════════════════════════════════════════════
# SLIDE 9: Three Usage Modes
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "三种使用姿势 — 灵活加载专家", "按需选择，从轻量到深度")

modes = [
    ("精选安装", "只装需要的3-5个专家\n\n场景：个人用户\n只需小红书+抖音运营\n\n操作：在衍智体中\n选择角色 → 一键加载", C_PRIMARY),
    ("@ 显式调用", "对话中 @专家名 即时切换\n\n场景：团队协作\n@法务专家 审合同\n@营销专家 写方案\n\n操作：对话中随时@调用", C_ACCENT),
    ("alwaysApply 常驻", "专家始终在线，自动生效\n\n场景：专业岗位\n法务人员常驻合同审查\n营销人员常驻内容运营\n\n操作：设为默认角色", C_GREEN),
]

for i, (title, desc, color) in enumerate(modes):
    left = Inches(0.5 + i * 4.2)
    top = Inches(1.6)
    box = add_rect(slide, left, top, Inches(3.9), Inches(5.2), C_LIGHT_BG, color)
    add_textbox(slide, left + Inches(0.2), top + Inches(0.2), Inches(3.5), Inches(0.5),
                title, font_size=24, color=color, bold=True, alignment=PP_ALIGN.CENTER)
    add_rect(slide, left + Inches(0.3), top + Inches(0.75), Inches(3.3), Inches(0.03), color)
    add_textbox(slide, left + Inches(0.3), top + Inches(1.0), Inches(3.3), Inches(3.8),
                desc, font_size=14, color=C_DARK, alignment=PP_ALIGN.LEFT)

# ════════════════════════════════════════════
# SLIDE 10: Scenario 1 — Marketing
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "场景一：营销团队 — 小红书 + 抖音全域运营", "场景 · 痛点 · 方案 · 收益")

# Pain point
add_rect(slide, Inches(0.5), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xFF,0xF0,0xE0), C_RED)
add_textbox(slide, Inches(0.8), Inches(1.6), Inches(5.4), Inches(0.4),
            "痛点", font_size=20, color=C_RED, bold=True)
add_textbox(slide, Inches(0.8), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 营销人员不会写Prompt，AI助手只会写代码\n• 小红书/抖音/微信各平台规则不同，人工维护成本高\n• 内容产出质量参差不齐，缺乏平台专业度\n• 多人协作时经验无法复用", font_size=14, color=C_DARK)

# Solution
add_rect(slide, Inches(6.8), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xE8,0xF5,0xE9), C_GREEN)
add_textbox(slide, Inches(7.1), Inches(1.6), Inches(5.4), Inches(0.4),
            "解决方案", font_size=20, color=C_GREEN, bold=True)
add_textbox(slide, Inches(7.1), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 在衍智体中加载「小红书运营专家」+「抖音策略专家」\n• alwaysApply 常驻模式，自动理解平台调性\n• 钉钉群内 @小红书专家 即时获取文案建议\n• 团队经验自动沉淀为可复用的专家配置", font_size=14, color=C_DARK)

# Benefit
add_rect(slide, Inches(0.5), Inches(4.3), Inches(12.3), Inches(2.8), C_LIGHT_BG, C_PRIMARY)
add_textbox(slide, Inches(0.8), Inches(4.4), Inches(11.7), Inches(0.4),
            "收益", font_size=20, color=C_PRIMARY, bold=True)

benefit_data = [
    ["指标", "使用前", "使用后", "提升"],
    ["单篇内容产出时间", "2小时", "20分钟", "83%↓"],
    ["平台适配准确率", "40%", "90%+", "125%↑"],
    ["团队协作效率", "低(经验不共享)", "高(专家配置复用)", "质变"],
    ["新人上手周期", "2周", "2天", "86%↓"],
]
add_table(slide, Inches(0.8), Inches(5.0), Inches(11.7), Inches(1.8), 5, 4, benefit_data, font_size=13)

# ════════════════════════════════════════════
# SLIDE 11: Scenario 2 — Government ToG
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "场景二：政务 ToG — 数字化售前与合规", "场景 · 痛点 · 方案 · 收益")

add_rect(slide, Inches(0.5), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xFF,0xF0,0xE0), C_RED)
add_textbox(slide, Inches(0.8), Inches(1.6), Inches(5.4), Inches(0.4),
            "痛点", font_size=20, color=C_RED, bold=True)
add_textbox(slide, Inches(0.8), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 政务售前需要同时懂技术+政策+招投标流程\n• 等保合规/数据安全法条款多，人工核查易遗漏\n• AI助手不了解中国政务体系，输出不可用\n• 售前方案质量依赖个人经验，难以标准化", font_size=14, color=C_DARK)

add_rect(slide, Inches(6.8), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xE8,0xF5,0xE9), C_GREEN)
add_textbox(slide, Inches(7.1), Inches(1.6), Inches(5.4), Inches(0.4),
            "解决方案", font_size=20, color=C_GREEN, bold=True)
add_textbox(slide, Inches(7.1), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 在衍智体中加载「政务数字化售前顾问」\n• 加载「AI治理政策专家」处理合规审查\n• @显式调用：方案讨论时@售前顾问，合规时@政策专家\n• 专家内置等保/数据安全法知识，自动核查", font_size=14, color=C_DARK)

add_rect(slide, Inches(0.5), Inches(4.3), Inches(12.3), Inches(2.8), C_LIGHT_BG, C_PRIMARY)
add_textbox(slide, Inches(0.8), Inches(4.4), Inches(11.7), Inches(0.4),
            "收益", font_size=20, color=C_PRIMARY, bold=True)

benefit_data2 = [
    ["指标", "使用前", "使用后", "提升"],
    ["售前方案撰写", "3天/份", "4小时/份", "83%↓"],
    ["合规遗漏率", "15-20%", "<2%", "90%↓"],
    ["新人售前培训", "6个月", "1个月", "83%↓"],
    ["中标率", "行业平均", "显著提升", "质变"],
]
add_table(slide, Inches(0.8), Inches(5.0), Inches(11.7), Inches(1.8), 5, 4, benefit_data2, font_size=13)

# ════════════════════════════════════════════
# SLIDE 12: Scenario 3 — Legal
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "场景三：法务团队 — 合同审查与制度撰写", "场景 · 痛点 · 方案 · 收益")

add_rect(slide, Inches(0.5), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xFF,0xF0,0xE0), C_RED)
add_textbox(slide, Inches(0.8), Inches(1.6), Inches(5.4), Inches(0.4),
            "痛点", font_size=20, color=C_RED, bold=True)
add_textbox(slide, Inches(0.8), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 合同审查依赖律师个人经验，标准不统一\n• 民法典/个保法条款更新频繁，人工跟踪困难\n• 海外AI模型不了解中国法律体系\n• 审查周期长，影响业务推进速度", font_size=14, color=C_DARK)

add_rect(slide, Inches(6.8), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xE8,0xF5,0xE9), C_GREEN)
add_textbox(slide, Inches(7.1), Inches(1.6), Inches(5.4), Inches(0.4),
            "解决方案", font_size=20, color=C_GREEN, bold=True)
add_textbox(slide, Inches(7.1), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 在衍智体中加载「合同审查专家(民法典)」\n• 加载「制度撰写专家(个保法)」\n• alwaysApply 常驻：上传合同自动审查\n• 飞书渠道中@法务专家即时获取意见", font_size=14, color=C_DARK)

add_rect(slide, Inches(0.5), Inches(4.3), Inches(12.3), Inches(2.8), C_LIGHT_BG, C_PRIMARY)
add_textbox(slide, Inches(0.8), Inches(4.4), Inches(11.7), Inches(0.4),
            "收益", font_size=20, color=C_PRIMARY, bold=True)

benefit_data3 = [
    ["指标", "使用前", "使用后", "提升"],
    ["合同审查周期", "3-5个工作日", "1个工作日", "70%↓"],
    ["风险条款遗漏率", "8-12%", "<1%", "90%↓"],
    ["制度撰写时间", "2周/份", "2天/份", "86%↓"],
    ["法务人力成本", "高(依赖资深律师)", "降低(专家辅助初级)", "40%↓"],
]
add_table(slide, Inches(0.8), Inches(5.0), Inches(11.7), Inches(1.8), 5, 4, benefit_data3, font_size=13)

# ════════════════════════════════════════════
# SLIDE 13: Scenario 4 — Supply Chain
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "场景四：供应链 — 库存预测与物流优化", "场景 · 痛点 · 方案 · 收益")

add_rect(slide, Inches(0.5), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xFF,0xF0,0xE0), C_RED)
add_textbox(slide, Inches(0.8), Inches(1.6), Inches(5.4), Inches(0.4),
            "痛点", font_size=20, color=C_RED, bold=True)
add_textbox(slide, Inches(0.8), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 库存预测依赖人工经验，误差大\n• 供应商评估维度多，难以系统化\n• 中国快递/物流体系特殊，海外模型不适用\n• 服装/制造等垂直行业缺乏专业AI支持", font_size=14, color=C_DARK)

add_rect(slide, Inches(6.8), Inches(1.5), Inches(6.0), Inches(2.5), RGBColor(0xE8,0xF5,0xE9), C_GREEN)
add_textbox(slide, Inches(7.1), Inches(1.6), Inches(5.4), Inches(0.4),
            "解决方案", font_size=20, color=C_GREEN, bold=True)
add_textbox(slide, Inches(7.1), Inches(2.1), Inches(5.4), Inches(1.6),
            "• 在衍智体中加载「库存预测专家」+「物流优化专家」\n• 加载「供应商评估专家」+「服装工厂规划专家」\n• 钉钉渠道：供应链团队群内@专家即时分析\n• 数据上传后自动生成预测报告", font_size=14, color=C_DARK)

add_rect(slide, Inches(0.5), Inches(4.3), Inches(12.3), Inches(2.8), C_LIGHT_BG, C_PRIMARY)
add_textbox(slide, Inches(0.8), Inches(4.4), Inches(11.7), Inches(0.4),
            "收益", font_size=20, color=C_PRIMARY, bold=True)

benefit_data4 = [
    ["指标", "使用前", "使用后", "提升"],
    ["库存预测准确率", "65%", "85%+", "31%↑"],
    ["供应商评估周期", "2周", "3天", "79%↓"],
    ["物流路线优化", "人工经验", "AI辅助决策", "质变"],
    ["缺货/滞销损失", "高", "显著降低", "30%↓"],
]
add_table(slide, Inches(0.8), Inches(5.0), Inches(11.7), Inches(1.8), 5, 4, benefit_data4, font_size=13)

# ════════════════════════════════════════════
# SLIDE 14: Benefits Summary
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "收益总结 — 领域专家库 + 多渠道分发", "量化价值，一目了然")

benefits = [
    ("效率提升\n80%+", "内容产出、合同审查\n售前方案等核心场景"),
    ("成本降低\n40%+", "减少对资深专家的\n完全依赖"),
    ("覆盖扩展\n63场景", "海外模型无法覆盖的\n中国业务场景"),
    ("渠道统一\n6+渠道", "同一专家能力\n钉钉/飞书/微信全覆盖"),
    ("经验沉淀\n可复用", "专家配置即知识资产\n团队共享不流失"),
    ("新人加速\n86%↓", "上手周期从周到天\n专家辅助即战力"),
]

for i, (title, desc) in enumerate(benefits):
    col = i % 3
    row = i // 3
    left = Inches(0.5 + col * 4.2)
    top = Inches(1.6 + row * 2.8)
    box = add_rect(slide, left, top, Inches(3.9), Inches(2.5), C_LIGHT_BG, C_PRIMARY)
    add_textbox(slide, left + Inches(0.2), top + Inches(0.2), Inches(3.5), Inches(1.0),
                title, font_size=24, color=C_PRIMARY, bold=True, alignment=PP_ALIGN.CENTER)
    add_rect(slide, left + Inches(0.3), top + Inches(1.3), Inches(3.3), Inches(0.03), C_ACCENT)
    add_textbox(slide, left + Inches(0.2), top + Inches(1.5), Inches(3.5), Inches(0.8),
                desc, font_size=14, color=C_GRAY, alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 15: Competitive Comparison
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "竞品对比 — 衍智体的差异化优势", "为什么选择衍智体？")

comp_data = [
    ["能力维度", "通用AI助手", "行业SaaS", "衍智体"],
    ["中国业务场景", "❌ 不支持", "⚠️ 单一行业", "✅ 63个中国原创场景"],
    ["专家角色库", "❌ 无", "⚠️ 固定角色", "✅ 276个可扩展角色"],
    ["多渠道统一", "❌ 单渠道", "⚠️ 有限集成", "✅ 6+渠道一键分发"],
    ["工程+业务融合", "❌ 仅工程", "❌ 仅业务", "✅ 工程×业务全覆盖"],
    ["开源可定制", "❌ 闭源", "❌ 闭源", "✅ Apache 2.0"],
    ["本地部署", "❌ 仅云端", "⚠️ 需额外付费", "✅ 本地+云端+离线"],
    ["记忆进化", "❌ 无", "❌ 无", "✅ 交互学习+自进化"],
    ["成本", "按token计费", "年费数万-数十万", "开源免费+按需模型"],
]
add_table(slide, Inches(0.5), Inches(1.5), Inches(12.3), Inches(5.0), 9, 4, comp_data, font_size=13)

# Highlight 衍智体 column with green
add_textbox(slide, Inches(0.5), Inches(6.7), Inches(12.3), Inches(0.4),
            "核心差异：开源 + 中国场景 + 多渠道 + 工程×业务融合 = 不可替代的竞争优势",
            font_size=18, color=C_PRIMARY, bold=True, alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 16: Roadmap
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide)
add_title_bar(slide, "路线图 — 持续进化", "从专家库到行业解决方案")

roadmap = [
    ("2026 Q3\n当前", "✅ 276个角色库\n✅ 63个中国场景\n✅ 6+渠道分发\n✅ 三种使用姿势", C_GREEN),
    ("2026 Q4", "🔄 行业解决方案包\n  (政务/金融/制造)\n🔄 角色质量评分\n🔄 角色市场(社区贡献)", C_PRIMARY),
    ("2027 H1", "📋 行业微调模型\n  (政务大模型/法务大模型)\n📋 A2A智能体间协作\n📋 跨渠道记忆同步", RGBColor(0x88,0x88,0xCC)),
    ("2027 H2", "📋 自进化角色生成\n  (从反馈中自动提炼新角色)\n📋 企业私有角色库\n📋 角色能力认证体系", RGBColor(0x88,0x88,0xCC)),
]

for i, (phase, content, color) in enumerate(roadmap):
    left = Inches(0.3 + i * 3.25)
    top = Inches(1.6)
    box = add_rect(slide, left, top, Inches(3.0), Inches(5.0), C_LIGHT_BG, color)
    add_textbox(slide, left + Inches(0.15), top + Inches(0.2), Inches(2.7), Inches(0.8),
                phase, font_size=18, color=color, bold=True, alignment=PP_ALIGN.CENTER)
    add_rect(slide, left + Inches(0.2), top + Inches(1.1), Inches(2.6), Inches(0.03), color)
    add_textbox(slide, left + Inches(0.15), top + Inches(1.3), Inches(2.7), Inches(3.5),
                content, font_size=13, color=C_DARK)

# ════════════════════════════════════════════
# SLIDE 17: Summary
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide, C_PRIMARY)
add_rect(slide, 0, H - Inches(0.08), W, Inches(0.08), C_ACCENT)

add_textbox(slide, Inches(1), Inches(0.8), Inches(11), Inches(0.8),
            "总结 — 衍智体，你的全能 AI 团队", font_size=40, color=C_WHITE, bold=True, alignment=PP_ALIGN.CENTER)

summary_items = [
    "276 个 AI 智能体，从 CEO 到测试工程师，覆盖企业全职能",
    "63 个中国原创场景，补全海外 AI 的能力盲区",
    "多渠道 Skill 分发，钉钉/飞书/微信/Web 一键生效",
    "三种使用姿势：精选安装 / @显式调用 / alwaysApply常驻",
    "开源 Apache 2.0，本地+云端+离线全模式部署",
    "工程技能 × 业务专家 = 不可替代的竞争优势",
]

for idx, item in enumerate(summary_items):
    add_textbox(slide, Inches(1.5), Inches(2.0 + idx * 0.7), Inches(10), Inches(0.6),
                f"▸  {item}", font_size=20, color=C_WHITE)

add_rect(slide, Inches(4), Inches(6.2), Inches(5.3), Inches(0.04), C_ACCENT)
add_textbox(slide, Inches(1), Inches(6.5), Inches(11), Inches(0.5),
            "衍智体 — 懂你所需，伴你左右", font_size=24, color=RGBColor(0xCC,0xDD,0xFF), alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SLIDE 18: Thank You
# ════════════════════════════════════════════
slide = prs.slides.add_slide(prs.slide_layouts[6])
add_bg(slide, C_PRIMARY)

add_textbox(slide, Inches(1), Inches(2.0), Inches(11), Inches(1.2),
            "谢 谢", font_size=72, color=C_WHITE, bold=True, alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(1), Inches(3.5), Inches(11), Inches(0.6),
            "YanZhiTi — Apache 2.0 Open Source", font_size=28, color=RGBColor(0xCC,0xDD,0xFF), alignment=PP_ALIGN.CENTER)
add_textbox(slide, Inches(1), Inches(4.5), Inches(11), Inches(0.5),
            "GitHub: github.com/yanzhiti/yanzhiti", font_size=18, color=RGBColor(0xAA,0xCC,0xFF), alignment=PP_ALIGN.CENTER)
add_rect(slide, Inches(4.5), Inches(5.3), Inches(4.3), Inches(0.04), C_ACCENT)
add_textbox(slide, Inches(1), Inches(5.6), Inches(11), Inches(0.5),
            "276 Agents  |  63 China Scenarios  |  6+ Channels  |  Apache 2.0",
            font_size=16, color=RGBColor(0x88,0xAA,0xDD), alignment=PP_ALIGN.CENTER)

# ════════════════════════════════════════════
# SAVE
# ════════════════════════════════════════════
output_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docs")
os.makedirs(output_dir, exist_ok=True)
output_path = os.path.join(output_dir, "衍智体_领域专家库与多渠道Skill分发.pptx")
prs.save(output_path)
print(f"PPT saved to: {output_path}")
print(f"Total slides: {len(prs.slides)}")