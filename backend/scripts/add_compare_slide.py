# -*- coding: utf-8 -*-
"""Add one slide: 衍智体 vs WorkBuddy 对比 — especially 自进化"""
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.enum.shapes import MSO_SHAPE
import os

C_PRIMARY  = RGBColor(0x1A, 0x56, 0xDB)
C_ACCENT   = RGBColor(0xE8, 0x5D, 0x26)
C_DARK     = RGBColor(0x1F, 0x1F, 0x1F)
C_GRAY     = RGBColor(0x66, 0x66, 0x66)
C_LIGHT_BG = RGBColor(0xF5, 0xF7, 0xFA)
C_WHITE    = RGBColor(0xFF, 0xFF, 0xFF)
C_GREEN    = RGBColor(0x0F, 0x8A, 0x4F)
C_RED      = RGBColor(0xD4, 0x2B, 0x2B)

pptx_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "docs", "衍智体_领域专家库与多渠道Skill分发.pptx")
prs = Presentation(pptx_path)
W = prs.slide_width
H = prs.slide_height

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

# ── New Slide: 衍智体 vs WorkBuddy ──
slide = prs.slides.add_slide(prs.slide_layouts[6])

# Title bar
bar = add_rect(slide, 0, 0, W, Inches(1.2), C_PRIMARY)
add_textbox(slide, Inches(0.6), Inches(0.15), Inches(10), Inches(0.7),
            "衍智体 vs WorkBuddy — 核心差异", font_size=32, color=C_WHITE, bold=True)
add_textbox(slide, Inches(0.6), Inches(0.75), Inches(10), Inches(0.4),
            "自进化引擎：从「工具」到「生命体」的质变", font_size=16, color=RGBColor(0xCC,0xDD,0xFF))
add_rect(slide, 0, Inches(1.2), W, Inches(0.06), C_ACCENT)

# ── Comparison Table ──
table_data = [
    ["能力维度", "WorkBuddy (腾讯)", "衍智体 YanZhiTi"],
    ["定位", "全场景 AI 桌面智能体", "个人 AI 助理平台 + 自进化引擎"],
    ["技能/角色", "OpenClaw 技能格式，社区分发", "276 个专家角色 + 63 个中国场景 + 社区"],
    ["多渠道", "桌面端为主", "钉钉/飞书/微信/Web/桌面宠物/Discord 6+"],
    ["多智能体协作", "单智能体", "多智能体协作 + A2A 通信"],
    ["记忆进化", "无", "交互学习 + 反思经验 + 主动服务"],
    ["本地模型", "云端为主", "云端 + OpenVINO GPU 本地 + 离线"],
    ["开源", "闭源", "Apache 2.0 开源"],
    ["自进化引擎", "❌ 无", "✅ 6大机制 + RSI循环 + Discovery Loop"],
    ["失败自愈", "❌ 无", "✅ Fail→反思→提炼→热替换"],
    ["技能自动提炼", "❌ 无", "✅ 成功轨迹→抽象为可复用 Skill"],
    ["元认知优化", "❌ 无", "✅ Learning to Learn 闭环"],
]

tbl_shape = slide.shapes.add_table(len(table_data), 3, Inches(0.4), Inches(1.45), Inches(12.5), Inches(4.8))
table = tbl_shape.table

# Set column widths
table.columns[0].width = Inches(2.2)
table.columns[1].width = Inches(4.5)
table.columns[2].width = Inches(5.8)

for i, row_data in enumerate(table_data):
    for j, cell_text in enumerate(row_data):
        cell = table.cell(i, j)
        cell.text = str(cell_text)
        for paragraph in cell.text_frame.paragraphs:
            paragraph.font.size = Pt(12)
            paragraph.font.name = "微软雅黑"
            if i == 0:
                paragraph.font.bold = True
                paragraph.font.color.rgb = C_WHITE
            elif j == 2 and cell_text.startswith("✅"):
                paragraph.font.color.rgb = C_GREEN
                paragraph.font.bold = True
            elif j == 1 and cell_text.startswith("❌"):
                paragraph.font.color.rgb = C_RED
            else:
                paragraph.font.color.rgb = C_DARK
        if i == 0:
            cell.fill.solid()
            cell.fill.fore_color.rgb = C_PRIMARY
        elif i == 8:  # 自进化引擎 row - highlight
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor(0xE8, 0xF5, 0xE9) if j == 2 else RGBColor(0xFF, 0xF0, 0xE0)
        elif i % 2 == 0:
            cell.fill.solid()
            cell.fill.fore_color.rgb = C_LIGHT_BG

# ── Bottom callout ──
add_rect(slide, Inches(0.4), Inches(6.5), Inches(12.5), Inches(0.8), RGBColor(0xE8,0xF5,0xE9), C_GREEN)
add_textbox(slide, Inches(0.7), Inches(6.55), Inches(12.0), Inches(0.7),
            "核心差异：WorkBuddy = 技能容器（装什么就用什么）  |  衍智体 = 自进化生命体（越用越聪明，失败能自愈，经验能提炼）",
            font_size=16, color=C_GREEN, bold=True, alignment=PP_ALIGN.CENTER)

# Save
prs.save(pptx_path)
print(f"Slide added. Total slides: {len(prs.slides)}")
print(f"Saved to: {pptx_path}")