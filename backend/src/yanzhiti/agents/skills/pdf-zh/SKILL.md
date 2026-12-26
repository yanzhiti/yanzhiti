---
name: pdf
description: 当用户需要对PDF文件进行任何操作时，请使用此技能。包括从 PDF 中读取或提取文本/表格、合并多个 PDF、拆分 PDF、旋转页面、添加水印、创建新PDF、填写PDF表单、加密/解密 PDF、提取图片，以及对扫描版 PDF 进行 OCR 使其可搜索。如果用户提到 .pdf 文件或要求生成 PDF，请使用此技能。特别是当用户提到"复杂排版"、"学术论文"、"公式提取"、"高质量解析"、"RAG语料"、"双栏排版"、"数学公式"等关键词时，优先使用MinerU高级解析功能。
license: Proprietary. LICENSE.txt has complete terms
metadata:
  builtin_skill_version: "1.2"
---

> **重要：** 所有 `scripts/` 路径均相对于此技能目录。
> 运行方式：`cd {this_skill_dir} && python scripts/...`
> 或使用 `execute_shell_command` 的 `cwd` 参数。

# PDF 处理指南

## 前置要求

- **pypdf**：核心 PDF 读写功能
- **pdfplumber**：文本和表格提取
- **reportlab**：PDF 创建
- **pdftotext** (poppler-utils)：命令行文本提取
- **pdftoppm** (poppler-utils)：PDF 转图片
- **qpdf**：PDF 操作（合并、拆分、旋转、解密）

## 概述

本指南涵盖了使用 Python 库和命令行工具进行 PDF 处理的基本操作。有关高级功能、JavaScript 库和详细示例，请参阅 REFERENCE.md。如果需要填写 PDF 表单，请阅读 FORMS.md 并按照其中的说明操作。

## 快速入门

```python
from pypdf import PdfReader, PdfWriter

# 读取 PDF
reader = PdfReader("document.pdf")
print(f"Pages: {len(reader.pages)}")

# 提取文本
text = ""
for page in reader.pages:
    text += page.extract_text()
```

## Python 库

### pypdf - 基本操作

#### 合并 PDF
```python
from pypdf import PdfWriter, PdfReader

writer = PdfWriter()
for pdf_file in ["doc1.pdf", "doc2.pdf", "doc3.pdf"]:
    reader = PdfReader(pdf_file)
    for page in reader.pages:
        writer.add_page(page)

with open("merged.pdf", "wb") as output:
    writer.write(output)
```

#### 拆分 PDF
```python
reader = PdfReader("input.pdf")
for i, page in enumerate(reader.pages):
    writer = PdfWriter()
    writer.add_page(page)
    with open(f"page_{i+1}.pdf", "wb") as output:
        writer.write(output)
```

#### 提取元数据
```python
reader = PdfReader("document.pdf")
meta = reader.metadata
print(f"Title: {meta.title}")
print(f"Author: {meta.author}")
print(f"Subject: {meta.subject}")
print(f"Creator: {meta.creator}")
```

#### 旋转页面
```python
reader = PdfReader("input.pdf")
writer = PdfWriter()

page = reader.pages[0]
page.rotate(90)  # 顺时针旋转 90 度
writer.add_page(page)

with open("rotated.pdf", "wb") as output:
    writer.write(output)
```

### pdfplumber - 文本和表格提取

#### 提取带布局的文本
```python
import pdfplumber

with pdfplumber.open("document.pdf") as pdf:
    for page in pdf.pages:
        text = page.extract_text()
        print(text)
```

#### 提取表格
```python
with pdfplumber.open("document.pdf") as pdf:
    for i, page in enumerate(pdf.pages):
        tables = page.extract_tables()
        for j, table in enumerate(tables):
            print(f"Table {j+1} on page {i+1}:")
            for row in table:
                print(row)
```

#### 高级表格提取
```python
import pandas as pd

with pdfplumber.open("document.pdf") as pdf:
    all_tables = []
    for page in pdf.pages:
        tables = page.extract_tables()
        for table in tables:
            if table:  # 检查表格是否为空
                df = pd.DataFrame(table[1:], columns=table[0])
                all_tables.append(df)

# 合并所有表格
if all_tables:
    combined_df = pd.concat(all_tables, ignore_index=True)
    combined_df.to_excel("extracted_tables.xlsx", index=False)
```

### reportlab - 创建 PDF

#### 基本 PDF 创建
```python
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

c = canvas.Canvas("hello.pdf", pagesize=letter)
width, height = letter

# 添加文本
c.drawString(100, height - 100, "Hello World!")
c.drawString(100, height - 120, "This is a PDF created with reportlab")

# 添加线条
c.line(100, height - 140, 400, height - 140)

# 保存
c.save()
```

#### 创建多页 PDF
```python
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak
from reportlab.lib.styles import getSampleStyleSheet

doc = SimpleDocTemplate("report.pdf", pagesize=letter)
styles = getSampleStyleSheet()
story = []

# 添加内容
title = Paragraph("Report Title", styles['Title'])
story.append(title)
story.append(Spacer(1, 12))

body = Paragraph("This is the body of the report. " * 20, styles['Normal'])
story.append(body)
story.append(PageBreak())

# 第 2 页
story.append(Paragraph("Page 2", styles['Heading1']))
story.append(Paragraph("Content for page 2", styles['Normal']))

# 构建 PDF
doc.build(story)
```

#### 下标和上标

**重要**：切勿在 ReportLab PDF 中使用 Unicode 下标/上标字符（₀₁₂₃₄₅₆₇₈₉、⁰¹²³⁴⁵⁶⁷⁸⁹）。内置字体不包含这些字形，会导致它们渲染为黑色方块。

请改用 ReportLab 在 Paragraph 对象中的 XML 标记标签：
```python
from reportlab.platypus import Paragraph
from reportlab.lib.styles import getSampleStyleSheet

styles = getSampleStyleSheet()

# 下标：使用 <sub> 标签
chemical = Paragraph("H<sub>2</sub>O", styles['Normal'])

# 上标：使用 <super> 标签
squared = Paragraph("x<super>2</super> + y<super>2</super>", styles['Normal'])
```

对于使用 canvas 绘制的文本（非 Paragraph 对象），请手动调整字体大小和位置，而不是使用 Unicode 下标/上标。

## 命令行工具

### pdftotext (poppler-utils)
```bash
# 提取文本
pdftotext input.pdf output.txt

# 保留布局提取文本
pdftotext -layout input.pdf output.txt

# 提取指定页面
pdftotext -f 1 -l 5 input.pdf output.txt  # 第 1-5 页
```

### qpdf
```bash
# 合并 PDF
qpdf --empty --pages file1.pdf file2.pdf -- merged.pdf

# 拆分页面
qpdf input.pdf --pages . 1-5 -- pages1-5.pdf
qpdf input.pdf --pages . 6-10 -- pages6-10.pdf

# 旋转页面
qpdf input.pdf output.pdf --rotate=+90:1  # 将第 1 页旋转 90 度

# 移除密码
qpdf --password=mypassword --decrypt encrypted.pdf decrypted.pdf
```

### pdftk（如果可用）
```bash
# 合并
pdftk file1.pdf file2.pdf cat output merged.pdf

# 拆分
pdftk input.pdf burst

# 旋转
pdftk input.pdf rotate 1east output rotated.pdf
```

## 常见任务

### 从扫描版 PDF 提取文本
```python
# 需要安装：pip install pytesseract pdf2image
import pytesseract
from pdf2image import convert_from_path

# 将 PDF 转换为图片
images = convert_from_path('scanned.pdf')

# 对每页进行 OCR
text = ""
for i, image in enumerate(images):
    text += f"Page {i+1}:\n"
    text += pytesseract.image_to_string(image)
    text += "\n\n"

print(text)
```

### 添加水印
```python
from pypdf import PdfReader, PdfWriter

# 创建水印（或加载已有水印）
watermark = PdfReader("watermark.pdf").pages[0]

# 应用到所有页面
reader = PdfReader("document.pdf")
writer = PdfWriter()

for page in reader.pages:
    page.merge_page(watermark)
    writer.add_page(page)

with open("watermarked.pdf", "wb") as output:
    writer.write(output)
```

### 提取图片
```bash
# 使用 pdfimages (poppler-utils)
pdfimages -j input.pdf output_prefix

# 这会将所有图片提取为 output_prefix-000.jpg、output_prefix-001.jpg 等
```

### 密码保护
```python
from pypdf import PdfReader, PdfWriter

reader = PdfReader("input.pdf")
writer = PdfWriter()

for page in reader.pages:
    writer.add_page(page)

# 添加密码
writer.encrypt("userpassword", "ownerpassword")

with open("encrypted.pdf", "wb") as output:
    writer.write(output)
```

## 快速参考

| 任务 | 最佳工具 | 命令/代码 |
|------|----------|-----------|
| 合并 PDF | pypdf | `writer.add_page(page)` |
| 拆分 PDF | pypdf | 每页一个文件 |
| 提取文本 | pdfplumber | `page.extract_text()` |
| 提取表格 | pdfplumber | `page.extract_tables()` |
| 创建 PDF | reportlab | Canvas 或 Platypus |
| 命令行合并 | qpdf | `qpdf --empty --pages ...` |
| OCR 扫描版 PDF | pytesseract | 先转换为图片 |
| 填写 PDF 表单 | pdf-lib 或 pypdf（见 FORMS.md） | 见 FORMS.md |

## 后续步骤

- 有关 pypdfium2 的高级用法，请参阅 REFERENCE.md
- 有关 JavaScript 库（pdf-lib），请参阅 REFERENCE.md
- 如果需要填写 PDF 表单，请按照 FORMS.md 中的说明操作
- 有关故障排除指南，请参阅 REFERENCE.md
- **MinerU高级解析**：见下方章节，适用于学术论文、复杂排版、公式提取

## MinerU高级解析（学术论文/复杂排版）

### 适用场景

当传统工具（pdfplumber）无法满足以下需求时，使用MinerU：

| 场景 | 传统工具 | MinerU |
|------|----------|--------|
| 学术论文（含公式） | ❌ 公式变乱码 | ✅ 公式→LaTeX |
| 双栏排版 | ❌ 顺序错乱 | ✅ 阅读顺序重建 |
| 复杂表格（合并单元格） | ❌ 结构丢失 | ✅ 表格→HTML |
| 扫描件OCR | ⚠️ 基础识别 | ✅ 高精度OCR |
| RAG语料生成 | ⚠️ 切片质量差 | ✅ 结构化Markdown |

### 安装

MinerU是可选依赖，需单独安装：

```bash
# 安装MinerU及所有依赖
pip install mineru[full]

# 或通过YanZhiTi extras安装
pip install yanzhiti[mineru]
```

> **注意**：
> - 首次使用需下载模型（数百MB～几GB）
> - VLM引擎建议≥8GB显存
> - Pipeline引擎可CPU运行

### 使用方法

#### Python脚本调用

```python
# 在skill目录中运行
cd {this_skill_dir}
python scripts/mineru_parse.py input.pdf -o output.md

# 指定输出格式
python scripts/mineru_parse.py paper.pdf --format json -o paper.json

# 使用VLM引擎（最高精度）
python scripts/mineru_parse.py complex.pdf --method vlm
```

#### Python API直接调用

```python
from mineru import MagicPdf

# 快速解析（Markdown输出）
pdf = MagicPdf()
result = pdf.parse("paper.pdf", output_dir="./output")

# 获取Markdown内容
markdown_content = result["document"]["content"]

# 获取JSON结构（含版面分析）
import json
print(json.dumps(result, indent=2))
```

### 输出格式

#### Markdown（适合RAG）

```markdown
# 标题

段落内容...

$$E = mc^2$$

| 列1 | 列2 | 列3 |
|-----|-----|-----|
| 数据| 数据| 数据|
```

#### JSON（适合结构化处理）

```json
{
  "adapter": "pdf",
  "status": "ok",
  "document": {
    "title": "论文标题",
    "content": "Markdown内容",
    "metadata": {...}
  },
  "media": [
    {"url": "images/fig1.png", "kind": "image"}
  ]
}
```

#### LaTeX（适合公式提取）

MinerU自动识别数学公式并转换为LaTeX格式：
```
$$\int_0^\infty e^{-x^2} dx = \frac{\sqrt{\pi}}{2}$$
```

### RAG集成示例

```python
from mineru import MagicPdf
from pathlib import Path

# 批量解析论文目录
pdf_dir = Path("./papers")
pdf_engine = MagicPdf()

for pdf_file in pdf_dir.glob("*.pdf"):
    # 解析为Markdown
    result = pdf_engine.parse(
        str(pdf_file),
        output_dir="./parsed_markdown"
    )

    # 生成切片（按标题层级）
    markdown = result["document"]["content"]
    chunks = split_by_headers(markdown)

    # 存入向量数据库
    for chunk in chunks:
        vector_db.add(chunk)
```

### 解析引擎选择

| 引擎 | 特点 | 适用场景 |
|------|------|----------|
| **Pipeline** | 快、CPU可跑、无幻觉 | 批量处理、资源受限 |
| **VLM** | 视觉语言模型，精度最高 | 学术论文、复杂排版 |
| **Hybrid** | Pipeline+VLM协同 | 兼顾速度与质量 |
| **auto** | 自动选择 | 默认推荐 |

> **建议**：日常使用`auto`；学术论文用`vlm`；批量处理用`pipeline`

### 故障排查

| 问题 | 原因 | 解决方案 |
|------|------|----------|
| `MinerU未安装` | 未安装mineru包 | `pip install mineru[full]` |
| 模型下载慢 | 首次需下载模型 | 等待完成，或使用镜像源 |
| 显存不足 | VLM引擎需要GPU | 使用`--method pipeline` |
| 输出文件为空 | PDF可能是图片型 | MinerU会自动OCR，稍等 |

### 与传统工具对比

- **基础文本提取** → 使用pdfplumber（快速）
- **合并/拆分PDF** → 使用pypdf（高效）
- **学术论文解析** → 使用MinerU（高质量）
- **不确定时** → 先尝试pdfplumber，不满意再用MinerU
