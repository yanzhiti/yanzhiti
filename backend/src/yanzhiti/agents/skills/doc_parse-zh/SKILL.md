---
name: doc_parse
description: "统一文档解析管线：将本地文档（Office/PDF/扫描件）转为 Markdown 喂给 Agent。办公格式走 AnyDoc 快车道（Rust，超低延迟、本地部署），复杂 PDF/扫描件/公式走 MinerU 高精度引擎。按文件类型自动路由。"
metadata:
  builtin_skill_version: "1.0"
  yanzhiti:
    emoji: "🗂️"
    requires: {}
---
# 统一文档解析管线（doc_parse）

把本地文档统一转换为 Markdown，作为 Agent 数据喂料流水线的一环。
系统内两套引擎**互补而非竞争**，按文件类型与质量需求自动路由：

| 引擎 | 语言/形态 | 定位 | 适用场景 |
|------|-----------|------|----------|
| **AnyDoc** | Rust 二进制，轻量 | 超低延迟、本地优先 | Word/Excel/PPT 等办公格式快转 Markdown |
| **MinerU** | Python，重型模型 | 高质量提取 | PDF、扫描件、多栏排版、公式识别（高精度 OCR） |

## 路由规则（由 `scripts/doc_parse.py` 自动判定）

1. **办公格式** `.docx` / `.xlsx` / `.pptx` → 默认走 **AnyDoc 快车道**（速度优先、本地零依赖）。
   - AnyDoc 未安装时，脚本给出清晰提示；若要求高精度可显式 `--engine mineru` 回退到 MinerU。
2. **PDF / 扫描件 / 含公式的文档** → 走 **MinerU 高精度引擎**（自动 OCR、公式识别、复杂排版）。
   - 也可用 `pdf-zh` skill 的 `mineru_parse.py --preflight` 先做秒级扫描件/文字稿分类。

## 使用方式

```bash
# 自动路由：办公格式用 AnyDoc，PDF 用 MinerU
python scripts/doc_parse.py report.docx -o report.md
python scripts/doc_parse.py paper.pdf  -o paper.md

# 强制指定引擎（办公格式也可用 MinerU 求高精度）
python scripts/doc_parse.py report.docx --engine mineru -o report.md

# 仅列出将使用的路由（不真正解析，用于调试/确认）
python scripts/doc_parse.py report.xlsx --dry-run
```

## 可选依赖

- AnyDoc 快车道（推荐办公文档）：`pip install yanzhiti[anydoc]`
  - 提供 `anydoc` Rust 二进制；未安装时不影响其他能力，仅办公快转不可用。
- MinerU 高精度（PDF/扫描件）：`pip install yanzhiti[mineru]`
  - 首次使用需下载模型（数百 MB ~ 数 GB）。

## 设计原则

- **零侵入**：任一引擎缺失都不报错崩溃，仅对应格式不可用并给出安装提示。
- **速度优先于办公、精度优先于 PDF**：默认路由契合「AnyDoc 喂数据、MinerU 啃硬骨头」的分工。
- 与 `pdf-zh` / `pdf-en` 的 MinerU 能力共享同一套可选依赖体系。
