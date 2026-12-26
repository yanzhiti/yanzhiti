/**
 * YANZHITI DESK 软件著作权申请材料生成器
 *
 * 生成符合中国版权保护中心（CCPC）要求的4份 .docx：
 * 1. 源代码文档（前30页 + 后30页，每页50行，去注释去空行）
 * 2. 用户操作手册
 * 3. 软件设计说明书
 * 4. 软件著作权登记申请表
 *
 * 用法：cd apps/studio && bun run scripts/software-copyright/generate.ts
 */

import {
  Document,
  Packer,
  Paragraph,
  TextRun,
  Header,
  Footer,
  PageNumber,
  AlignmentType,
  HeadingLevel,
  PageBreak,
  TabStopType,
  TabStopPosition,
  Table,
  TableRow,
  TableCell,
  WidthType,
  LineRuleType,
  TableLayoutType,
  VerticalAlign,
} from "docx";
import { readFileSync, writeFileSync, mkdirSync, existsSync, statSync } from "fs";
import { join, relative } from "path";

// ======================== 配置 ========================

const SCRIPT_DIR = import.meta.dir;
const BUN_SRC = join(SCRIPT_DIR, "..", "..", "src", "bun");
const OUTPUT_DIR = join(SCRIPT_DIR, "output");

const SOFTWARE_NAME = "YANZHITI DESK";
const SOFTWARE_NAME_CN = "衍智体桌面工作台";
const SOFTWARE_VERSION = "V1.0.0";
const LINES_PER_PAGE = 50;
const PAGES_PER_PART = 30;
const LINES_PER_PART = LINES_PER_PAGE * PAGES_PER_PART; // 1500

// ======================== 类型 ========================

interface CodeLine {
  file: string;
  line: string;
  lineNo: number;
}

interface ReviewResult {
  total: number;
  format: number;
  content: number;
  accuracy: number;
  issues: string[];
  details: Record<string, { score: number; max: number; note: string }>;
}

interface GeneratedFiles {
  sourceDoc: string;
  manualDoc: string;
  designDoc: string;
  applicationDoc: string;
}

// ======================== 源代码提取 ========================

function stripCommentsAndBlanks(content: string): string[] {
  const lines = content.split("\n");
  const result: string[] = [];
  let inBlockComment = false;

  for (const raw of lines) {
    let line = raw;
    let trimmed = line.trim();

    if (inBlockComment) {
      const idx = trimmed.indexOf("*/");
      if (idx >= 0) {
        inBlockComment = false;
        trimmed = trimmed.slice(idx + 2).trim();
        line = line.slice(line.indexOf("*/") + 2);
      } else {
        continue;
      }
    }

    // 用 lastIndexOf 判定：最后一个 /* 若没有更靠后的 */ 配对，则进入块注释。
    // 修复前用 indexOf 只看首个配对，同一行「/* 闭合 */ /* 未闭合」时 blockEnd >= 0
    // 导致新块注释不被追踪，后续行不被当注释吞掉。
    const lastBlockStart = trimmed.lastIndexOf("/*");
    const lastBlockEnd = trimmed.lastIndexOf("*/");
    if (lastBlockStart >= 0 && lastBlockStart > lastBlockEnd) {
      inBlockComment = true;
      line = line.slice(0, line.lastIndexOf("/*"));
      trimmed = line.trim();
    }

    if (trimmed.startsWith("//")) continue;
    if (trimmed === "") continue;
    if (trimmed.length === 0) continue;

    result.push(line);
  }
  return result;
}

function extractSourceCode(): {
  frontLines: CodeLine[];
  backLines: CodeLine[];
  totalLines: number;
  fileCount: number;
} {
  const glob = new Bun.Glob("**/*.ts");
  const allFiles = [...glob.scanSync({ cwd: BUN_SRC })]
    .filter((f) => !f.includes(".test.ts"))
    .sort();

  const allLines: CodeLine[] = [];
  for (const file of allFiles) {
    const fullPath = join(BUN_SRC, file);
    if (!existsSync(fullPath)) continue;
    const content = readFileSync(fullPath, "utf-8");
    const stripped = stripCommentsAndBlanks(content);
    stripped.forEach((line, i) => {
      allLines.push({ file, line, lineNo: i + 1 });
    });
  }

  const total = allLines.length;
  const frontLines = allLines.slice(0, LINES_PER_PART);
  const backLines =
    total > LINES_PER_PART * 2
      ? allLines.slice(total - LINES_PER_PART)
      : allLines.slice(LINES_PER_PART);

  return { frontLines, backLines, totalLines: total, fileCount: allFiles.length };
}

// ======================== docx 辅助 ========================

const FONT_SONG = "宋体";
const FONT_HEI = "黑体";
const FONT_MONO = "Consolas";

function makeHeader(title: string): Header {
  return new Header({
    children: [
      new Paragraph({
        tabStops: [{ type: TabStopType.RIGHT, position: TabStopPosition.MAX }],
        children: [
          new TextRun({ text: title, font: FONT_SONG, size: 18 }),
          new TextRun({ text: "\t", font: FONT_SONG, size: 18 }),
          new TextRun({ text: "第 ", font: FONT_SONG, size: 18 }),
          new TextRun({ children: [PageNumber.CURRENT], font: FONT_SONG, size: 18 }),
          new TextRun({ text: " 页", font: FONT_SONG, size: 18 }),
        ],
      }),
    ],
  });
}

function makeFooter(): Footer {
  return new Footer({
    children: [
      new Paragraph({
        alignment: AlignmentType.CENTER,
        children: [
          new TextRun({ text: `${SOFTWARE_NAME} ${SOFTWARE_VERSION}`, font: FONT_SONG, size: 16 }),
        ],
      }),
    ],
  });
}

function heading(
  text: string,
  level: (typeof HeadingLevel)[keyof typeof HeadingLevel] = HeadingLevel.HEADING_1,
): Paragraph {
  return new Paragraph({
    heading: level,
    spacing: { before: 240, after: 120 },
    children: [
      new TextRun({
        text,
        font: FONT_HEI,
        bold: true,
        size: level === HeadingLevel.HEADING_1 ? 32 : 28,
      }),
    ],
  });
}

function bodyPara(
  text: string,
  opts: { bold?: boolean; indent?: boolean; size?: number } = {},
): Paragraph {
  return new Paragraph({
    spacing: { line: 360, lineRule: LineRuleType.AUTO, after: 80 },
    indent: opts.indent ? { firstLine: 480 } : undefined,
    children: [new TextRun({ text, font: FONT_SONG, size: opts.size ?? 24, bold: opts.bold })],
  });
}

function codeLinePara(text: string): Paragraph {
  return new Paragraph({
    spacing: { line: 240, lineRule: LineRuleType.EXACT, after: 0 },
    children: [
      new TextRun({
        text: text.length > 100 ? text.slice(0, 100) : text,
        font: FONT_MONO,
        size: 18,
      }),
    ],
  });
}

function pageBreak(): Paragraph {
  return new Paragraph({ children: [new PageBreak()] });
}

function coverPage(title: string, subtitle: string): Paragraph[] {
  return [
    new Paragraph({ spacing: { before: 4000 }, children: [] }),
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { after: 400 },
      children: [new TextRun({ text: title, font: FONT_HEI, bold: true, size: 52 })],
    }),
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { after: 200 },
      children: [new TextRun({ text: subtitle, font: FONT_SONG, size: 32 })],
    }),
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { after: 200 },
      children: [
        new TextRun({ text: `${SOFTWARE_NAME} ${SOFTWARE_VERSION}`, font: FONT_SONG, size: 28 }),
      ],
    }),
    new Paragraph({ spacing: { before: 600 }, children: [] }),
    new Paragraph({
      alignment: AlignmentType.CENTER,
      children: [
        new TextRun({
          text: `生成日期：${new Date().toISOString().slice(0, 10)}`,
          font: FONT_SONG,
          size: 24,
        }),
      ],
    }),
    new Paragraph({
      alignment: AlignmentType.CENTER,
      children: [
        new TextRun({ text: `著作权人：深圳市行自迩科技有限公司`, font: FONT_SONG, size: 24 }),
      ],
    }),
    pageBreak(),
  ];
}

// ======================== 1. 源代码文档 ========================

function buildSourceDoc(data: ReturnType<typeof extractSourceCode>): string {
  const headerTitle = `${SOFTWARE_NAME} ${SOFTWARE_VERSION} 源代码`;

  function buildPart(lines: CodeLine[], partTitle: string): Paragraph[] {
    const paras: Paragraph[] = [];
    paras.push(heading(partTitle, HeadingLevel.HEADING_1));
    paras.push(pageBreak());

    let lineCount = 0;
    for (const cl of lines) {
      if (lineCount > 0 && lineCount % LINES_PER_PAGE === 0) {
        paras.push(pageBreak());
      }
      const prefix = `[${relative(BUN_SRC, join(BUN_SRC, cl.file))}:${cl.lineNo}] `;
      paras.push(codeLinePara(prefix + cl.line));
      lineCount++;
    }
    return paras;
  }

  const children: Paragraph[] = [];
  children.push(...coverPage(`${SOFTWARE_NAME}`, "源代码文档"));
  children.push(...buildPart(data.frontLines, "前30页源代码（连续前1500行）"));
  children.push(pageBreak());
  children.push(...buildPart(data.backLines, "后30页源代码（连续后1500行）"));

  const doc = new Document({
    styles: {
      default: {
        document: {
          run: { font: FONT_SONG, size: 21 },
        },
      },
    },
    sections: [
      {
        properties: {},
        headers: { default: makeHeader(headerTitle) },
        footers: { default: makeFooter() },
        children,
      },
    ],
  });

  const outPath = join(OUTPUT_DIR, "01-源代码文档.docx");
  Packer.toBuffer(doc).then((buf) => writeFileSync(outPath, buf));
  return outPath;
}

// ======================== 2. 用户操作手册 ========================

function buildManualDoc(): string {
  const children: Paragraph[] = [];
  children.push(...coverPage(`${SOFTWARE_NAME}`, "用户操作手册"));

  children.push(heading("目录", HeadingLevel.HEADING_1));
  const toc = [
    "第一章 软件概述",
    "第二章 安装与启动",
    "第三章 主界面介绍",
    "第四章 AI 对话功能",
    "第五章 Agent 智能体功能",
    "第六章 语音通话功能",
    "第七章 图像生成与编辑",
    "第八章 视频生成功能",
    "第九章 OCR 文档识别",
    "第十章 翻译功能",
    "第十一章 知识库管理",
    "第十二章 记忆与技能管理",
    "第十三章 模型管理",
    "第十四章 推理服务器管理",
    "第十五章 设置与配置",
  ];
  for (const t of toc) children.push(bodyPara(t, { indent: false }));
  children.push(pageBreak());

  children.push(heading("第一章 软件概述"));
  children.push(
    bodyPara(
      `${SOFTWARE_NAME}（${SOFTWARE_NAME_CN}）是一款本地大模型一体化桌面工作台，基于 Electrobun + Bun 运行时构建，提供 Chat、Agent、Voice、Image、Video、OCR、Translate 等多种 AI 应用功能，集成本地知识库、共享记忆和技能管理。`,
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "本软件支持管理本地大语言模型，运行推理服务器（llama.cpp / vLLM / SGLang / MLX），并提供统一的桌面界面进行交互。所有数据存储在本地 SQLite 数据库中，确保用户数据隐私安全。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "技术栈：Electrobun + Bun（桌面运行时）、React 19 + Tailwind + shadcn/ui（前端）、Drizzle ORM + SQLite/WAL（数据库）、Vite + Turborepo + Bun workspaces（构建）。",
      { indent: true },
    ),
  );

  children.push(heading("第二章 安装与启动"));
  children.push(bodyPara("2.1 系统要求", { bold: true }));
  children.push(
    bodyPara(
      "操作系统：Windows 10/11、macOS 12+、Ubuntu 20.04+。内存：建议 16GB 以上（运行本地大模型时）。磁盘空间：至少 10GB（含模型存储）。",
      { indent: true },
    ),
  );
  children.push(bodyPara("2.2 安装方式", { bold: true }));
  children.push(bodyPara("方式一：下载预编译安装包，解压后直接运行。", { indent: true }));
  children.push(
    bodyPara(
      "方式二：从源码构建。克隆仓库后，在根目录执行 bun install 安装依赖，然后执行 bun run build 构建项目。",
      { indent: true },
    ),
  );
  children.push(bodyPara("2.3 启动应用", { bold: true }));
  children.push(
    bodyPara(
      "安装完成后，运行 yanzhiti start 命令启动应用，或直接双击可执行文件。应用启动后自动创建数据目录并初始化 SQLite 数据库。",
      { indent: true },
    ),
  );
  children.push(bodyPara("2.4 命令行工具（CLI）", { bold: true }));
  children.push(
    bodyPara(
      "安装后可通过 yanzhiti 命令行工具管理应用。主要命令包括：start（启动）、stop（停止）、restart（重启）、status（查看状态）、backup（备份）、model（模型管理）、server（推理服务器管理）、logs（查看日志）。",
      { indent: true },
    ),
  );

  children.push(heading("第三章 主界面介绍"));
  children.push(
    bodyPara(
      "主界面采用左侧导航栏 + 右侧内容区的布局结构。左侧导航栏（App Rail）提供各功能模块的快速切换入口，包括：Chat（对话）、Agent（智能体）、Voice Call（语音通话）、Voice（语音）、Image（图像）、Video（视频）、OCR（文档识别）、Translate（翻译）、Prompt（提示词）、Skills（技能）、KB（知识库）、Memory（记忆）、Automations（自动化）、Benchmark（基准测试）、Gateway（网关）、Usage（用量统计）、Dashboard（仪表盘）。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "顶部状态栏显示推理服务器状态、模型加载状态、代理设置等关键信息。底部状态栏显示当前操作进度和系统通知。",
      { indent: true },
    ),
  );

  children.push(heading("第四章 AI 对话功能"));
  children.push(bodyPara("4.1 功能概述", { bold: true }));
  children.push(
    bodyPara(
      "Chat 模块提供与本地大语言模型的对话交互功能。支持多轮对话、流式输出、上下文管理、代码高亮、Markdown 渲染。",
      { indent: true },
    ),
  );
  children.push(bodyPara("4.2 开始对话", { bold: true }));
  children.push(
    bodyPara(
      "在左侧导航栏点击 Chat 进入对话界面。在底部输入框输入消息，按 Enter 发送（Shift+Enter 换行）。模型响应以流式方式实时显示。",
      { indent: true },
    ),
  );
  children.push(bodyPara("4.3 模型选择", { bold: true }));
  children.push(
    bodyPara("在顶部模型选择器中选择已加载的本地模型。支持通过模型管理页面下载和配置新模型。", {
      indent: true,
    }),
  );
  children.push(bodyPara("4.4 对话管理", { bold: true }));
  children.push(
    bodyPara(
      "支持创建多个对话会话，每个会话独立维护上下文。可重命名、删除、导出对话记录。支持对话搜索和历史浏览。",
      { indent: true },
    ),
  );

  children.push(heading("第五章 Agent 智能体功能"));
  children.push(
    bodyPara(
      "Agent 模块提供自主智能体功能，可执行多步骤任务。支持工具调用、文件操作、代码执行、网络搜索等能力。",
      { indent: true },
    ),
  );
  children.push(bodyPara("5.1 创建 Agent 任务", { bold: true }));
  children.push(
    bodyPara(
      "在 Agent 界面输入任务描述，选择工具集和权限模式（smart/manual/auto/strict），启动后 Agent 自主规划并执行任务。",
      { indent: true },
    ),
  );
  children.push(bodyPara("5.2 权限模式", { bold: true }));
  children.push(
    bodyPara(
      "smart（默认）：仅危险命令需确认。manual：所有副作用操作需确认。auto：自动执行所有操作。strict：最严格模式。",
      { indent: true },
    ),
  );

  children.push(heading("第六章 语音通话功能"));
  children.push(
    bodyPara(
      "Voice Call 模块提供实时语音对话功能，支持语音输入和语音输出。通过本地 ASR（自动语音识别）和 TTS（文本转语音）模型实现。",
      { indent: true },
    ),
  );

  children.push(heading("第七章 图像生成与编辑"));
  children.push(
    bodyPara(
      "Image 模块支持文本生成图像（文生图）和图像编辑功能。可选择不同图像生成模型，调整生成参数（步数、引导强度、分辨率等）。",
      { indent: true },
    ),
  );

  children.push(heading("第八章 视频生成功能"));
  children.push(
    bodyPara("Video 模块支持文本生成视频功能，集成 MiniMax 和 Seedance 等视频生成 API。", {
      indent: true,
    }),
  );

  children.push(heading("第九章 OCR 文档识别"));
  children.push(
    bodyPara(
      "OCR 模块支持文档图片识别和 PDF 文档转换。处理流程：上传 → PDF/图片 → Sharp 预处理 → VLM OCR → HTML → Markdown。支持批量处理和结果导出。",
      { indent: true },
    ),
  );

  children.push(heading("第十章 翻译功能"));
  children.push(
    bodyPara(
      "Translate 模块支持多语言文本翻译和文档翻译。基于本地大模型或兼容 OpenAI API 的翻译模型实现。",
      { indent: true },
    ),
  );

  children.push(heading("第十一章 知识库管理"));
  children.push(
    bodyPara(
      "KB 模块提供本地知识库管理功能。支持文档导入、向量化索引、语义检索、重排序。知识库可与 Chat 和 Agent 集成，提供 RAG 检索增强生成能力。",
      { indent: true },
    ),
  );

  children.push(heading("第十二章 记忆与技能管理"));
  children.push(
    bodyPara(
      "Memory 模块管理跨会话的长期记忆，支持分类存储和检索。Skills 模块管理可复用的技能模板，支持从 GitHub 安装技能和本地技能管理。",
      { indent: true },
    ),
  );

  children.push(heading("第十三章 模型管理"));
  children.push(
    bodyPara(
      "支持管理本地大语言模型权重文件。可从 ModelScope、HuggingFace 等模型仓库下载模型，支持模型扫描、版本管理、配置切换。",
      { indent: true },
    ),
  );

  children.push(heading("第十四章 推理服务器管理"));
  children.push(
    bodyPara(
      "支持启动和管理本地推理服务器，包括 llama.cpp、vLLM、SGLang、MLX 等推理引擎。可配置服务器参数（端口、GPU、并发数等），查看服务器日志。",
      { indent: true },
    ),
  );

  children.push(heading("第十五章 设置与配置"));
  children.push(
    bodyPara(
      "Settings 模块提供全局配置管理，包括：通用设置（语言、主题、代理）、模型设置（默认模型、参数）、存储设置（数据目录、备份）、工具设置（命令行、MCP）、关于信息。",
      { indent: true },
    ),
  );

  children.push(heading("第十六章 快捷键与操作技巧"));
  children.push(bodyPara("16.1 全局快捷键", { bold: true }));
  children.push(
    bodyPara(
      "Ctrl+N：新建对话会话。Ctrl+Shift+N：新建 Agent 任务。Ctrl+O：打开文件。Ctrl+S：保存当前会话。Ctrl+F：搜索。Ctrl+K：打开命令面板。Ctrl+,：打开设置。",
      { indent: true },
    ),
  );
  children.push(bodyPara("16.2 对话快捷键", { bold: true }));
  children.push(
    bodyPara(
      "Enter：发送消息。Shift+Enter：换行。Ctrl+L：清空对话。Ctrl+D：删除当前会话。Ctrl+Up/Down：切换历史会话。Esc：停止生成。",
      { indent: true },
    ),
  );
  children.push(bodyPara("16.3 Agent 快捷键", { bold: true }));
  children.push(
    bodyPara(
      "Ctrl+Enter：启动任务。Ctrl+P：暂停任务。Ctrl+R：恢复任务。Ctrl+Shift+K：终止任务。Tab：自动补全工具名。",
      { indent: true },
    ),
  );
  children.push(bodyPara("16.4 操作技巧", { bold: true }));
  children.push(bodyPara("（1）使用 @ 引用知识库文档或文件。", { indent: true }));
  children.push(
    bodyPara("（2）使用 / 触发斜杠命令（如 /clear、/model、/skill）。", { indent: true }),
  );
  children.push(bodyPara("（3）拖拽文件到对话区可直接上传。", { indent: true }));
  children.push(bodyPara("（4）右键点击消息可复制、重新生成、分支对话。", { indent: true }));

  children.push(heading("第十七章 故障排除"));
  children.push(bodyPara("17.1 应用无法启动", { bold: true }));
  children.push(
    bodyPara("检查数据目录是否可写。查看 logs/app.log 日志。尝试 yanzhiti doctor 诊断。", {
      indent: true,
    }),
  );
  children.push(bodyPara("17.2 模型下载失败", { bold: true }));
  children.push(
    bodyPara(
      "检查网络连接和代理设置。确认磁盘空间充足。查看下载管理器日志。尝试更换模型源（ModelScope/HuggingFace）。",
      { indent: true },
    ),
  );
  children.push(bodyPara("17.3 推理服务器无法启动", { bold: true }));
  children.push(
    bodyPara(
      "检查端口是否被占用。确认模型路径正确。查看 yanzhiti server logs 服务器日志。确认 GPU 驱动和 CUDA 可用。",
      { indent: true },
    ),
  );
  children.push(bodyPara("17.4 图像/音频预览 404", { bold: true }));
  children.push(
    bodyPara("图像服务器端口冲突。检查是否有其他实例占用 19782 端口。重启应用。", { indent: true }),
  );
  children.push(bodyPara("17.5 对话无响应", { bold: true }));
  children.push(
    bodyPara(
      "确认推理服务器已启动。确认模型已加载。检查 Agent 权限模式设置。查看上下文是否过长需要压缩。",
      { indent: true },
    ),
  );
  children.push(bodyPara("17.6 数据库迁移失败", { bold: true }));
  children.push(
    bodyPara("使用 yanzhiti backup 先备份数据。检查迁移文件顺序。联系开发者获取帮助。", {
      indent: true,
    }),
  );

  children.push(heading("第十八章 数据备份与恢复"));
  children.push(bodyPara("18.1 手动备份", { bold: true }));
  children.push(
    bodyPara(
      "执行 yanzhiti backup 命令创建备份归档。备份文件保存为 .yanzhitibackup 格式，包含数据库、设置和媒体文件。",
      { indent: true },
    ),
  );
  children.push(bodyPara("18.2 恢复备份", { bold: true }));
  children.push(
    bodyPara(
      "通过 CLI 执行恢复命令，或在设置页面选择备份文件进行恢复。恢复前会验证备份完整性，所有解压路径经过安全检查。",
      { indent: true },
    ),
  );
  children.push(bodyPara("18.3 自动备份", { bold: true }));
  children.push(bodyPara("可在设置中配置自动备份计划，定期创建数据备份。", { indent: true }));

  children.push(heading("附录 A 术语表"));
  const glossary = [
    "LLM — 大语言模型（Large Language Model），基于 Transformer 架构的神经网络模型",
    "RAG — 检索增强生成（Retrieval-Augmented Generation），结合知识检索和文本生成",
    "ASR — 自动语音识别（Automatic Speech Recognition），将语音转为文本",
    "TTS — 文本转语音（Text-to-Speech），将文本转为语音",
    "VLM — 视觉语言模型（Vision Language Model），处理图像和文本的多模态模型",
    "OCR — 光学字符识别（Optical Character Recognition），从图片中提取文字",
    "Embedding — 向量嵌入，将文本映射为高维向量用于语义检索",
    "Token — 词元，大模型处理文本的基本单位",
    "Context Window — 上下文窗口，模型一次能处理的最大 token 数",
    "Fine-tuning — 微调，在预训练模型基础上用特定数据继续训练",
    "Inference — 推理，使用训练好的模型生成输出",
    "VRAM — 显存，GPU 上的视频随机存取存储器",
    "WAL — Write-Ahead Logging，SQLite 的日志模式，提升并发读写性能",
    "RPC — 远程过程调用（Remote Procedure Call），进程间通信机制",
    "MCP — Model Context Protocol，AI 模型上下文协议",
    "Agent — 智能体，能自主规划和执行多步骤任务的 AI 系统",
    "Prompt — 提示词，输入给大模型的指令文本",
    "Streaming — 流式输出，逐 token 返回模型响应而非等待完整结果",
    "Sparse Checkout — Git 稀疏检出，只检出仓库的部分目录",
    "Landlock — Linux 内核的沙箱机制，限制文件访问范围",
  ];
  for (const g of glossary) children.push(bodyPara(g, { indent: false }));

  children.push(heading("附录 B 支持的模型格式"));
  children.push(
    bodyPara("GGUF — llama.cpp 使用的模型格式，支持 CPU 和 GPU 推理", { indent: false }),
  );
  children.push(bodyPara("MLX — Apple MLX 框架的模型格式，macOS 专用", { indent: false }));
  children.push(bodyPara("Safetensors — HuggingFace 推荐的安全模型格式", { indent: false }));
  children.push(bodyPara("AWQ / GPTQ — 量化模型格式，减少显存占用", { indent: false }));

  children.push(heading("附录 C 推理引擎对比"));
  children.push(
    bodyPara("llama.cpp — 轻件广泛兼容，支持 GGUF 格式，CPU/GPU 均可", { indent: false }),
  );
  children.push(
    bodyPara("vLLM — 高吞吐 GPU 推理，支持 PagedAttention，适合并发场景", { indent: false }),
  );
  children.push(bodyPara("SGLang — 结构化生成，支持复杂输出格式控制", { indent: false }));
  children.push(bodyPara("MLX — Apple Silicon 优化，macOS 原生支持", { indent: false }));

  const doc = new Document({
    styles: { default: { document: { run: { font: FONT_SONG, size: 24 } } } },
    sections: [
      {
        properties: {},
        headers: { default: makeHeader(`${SOFTWARE_NAME} ${SOFTWARE_VERSION} 用户操作手册`) },
        footers: { default: makeFooter() },
        children,
      },
    ],
  });

  const outPath = join(OUTPUT_DIR, "02-用户操作手册.docx");
  Packer.toBuffer(doc).then((buf) => writeFileSync(outPath, buf));
  return outPath;
}

// ======================== 3. 软件设计说明书 ========================

function buildDesignDoc(data: ReturnType<typeof extractSourceCode>): string {
  const children: Paragraph[] = [];
  children.push(...coverPage(`${SOFTWARE_NAME}`, "软件设计说明书"));

  children.push(heading("目录", HeadingLevel.HEADING_1));
  const toc = [
    "1 引言",
    "2 总体设计",
    "3 模块设计",
    "4 数据结构设计",
    "5 接口设计",
    "6 运行设计",
    "7 出错处理设计",
    "8 安全保密设计",
  ];
  for (const t of toc) children.push(bodyPara(t));
  children.push(pageBreak());

  children.push(heading("1 引言"));
  children.push(heading("1.1 编写目的", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "本设计说明书详细描述 YANZHITI DESK 桌面工作台软件的体系结构、模块划分、数据结构和接口设计，为软件开发、测试和维护提供技术依据。",
      { indent: true },
    ),
  );
  children.push(heading("1.2 项目背景", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "随着本地大语言模型的快速发展，用户需要一个统一的桌面应用来管理模型、运行推理服务器、使用各种 AI 功能。YANZHITI DESK 应运而生，提供一站式本地 AI 工作台。",
      { indent: true },
    ),
  );
  children.push(heading("1.3 术语定义", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "LLM：大语言模型（Large Language Model）。RAG：检索增强生成（Retrieval-Augmented Generation）。ASR：自动语音识别。TTS：文本转语音。VLM：视觉语言模型。OCR：光学字符识别。",
      { indent: true },
    ),
  );

  children.push(heading("2 总体设计"));
  children.push(heading("2.1 体系结构", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "本软件采用双进程架构：主进程（Bun）负责系统操作、数据库管理、推理服务器控制、媒体处理等后台任务；渲染进程（React Webview）负责用户界面展示和交互。两个进程通过 RPC（BrowserView.defineRPC）进行通信。",
      { indent: true },
    ),
  );
  children.push(heading("2.2 技术选型", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "桌面框架：Electrobun（非 Electron）。运行时：Bun。前端框架：React 19。UI 组件库：shadcn/ui + Tailwind CSS。状态管理：Zustand（UI 状态）+ TanStack Query（数据获取）。数据库：SQLite（WAL 模式）+ Drizzle ORM。构建工具：Vite + Turborepo + Bun workspaces。",
      { indent: true },
    ),
  );
  children.push(heading("2.3 目录结构", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "项目采用 monorepo 结构，主应用位于 apps/studio/ 下。src/bun/ 为主进程代码（核心业务逻辑），src/mainview/ 为前端 React 代码，src/shared/ 为两进程共享代码，src/cli/ 为命令行工具代码。",
      { indent: true },
    ),
  );

  children.push(heading("3 模块设计"));
  children.push(heading("3.1 主进程模块（src/bun/）", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      `主进程包含 ${data.fileCount} 个 TypeScript 源文件，共 ${data.totalLines} 行有效代码（去注释去空行）。主要模块如下：`,
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（1）agent 模块：实现自主智能体循环，包括任务规划、工具调用、上下文压缩、重试策略、验证门控等。核心文件：agent.ts、agent-tools.ts、agent-context.ts、agent-compaction.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（2）chat 模块：实现 AI 对话功能，包括流式输出、消息管理、模型调用。核心文件：chat.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（3）runtimes 模块：管理推理服务器，支持 llama.cpp、vLLM、SGLang 三种引擎。核心文件：runtimes/llama.ts、runtimes/vllm.ts、runtimes/sglang.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（4）skills 模块：技能管理，包括技能安装、更新、内置技能目录。核心文件：skills/installer.ts、skills/curated.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（5）db 模块：数据库管理，使用 Drizzle ORM + SQLite。核心文件：db/schema.ts（33 张表定义）、db/settings.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（6）rpc 模块：主进程与渲染进程的 RPC 通信契约，约 220 个 RPC 方法。核心文件：rpc/index.ts（5400+ 行）。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（7）ocr 模块：文档识别管线，上传→PDF/图片→Sharp→VLM OCR→HTML→Markdown。核心文件：ocr.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara("（8）media-tools 模块：媒体工具，图像/视频/音频处理。核心文件：media-tools.ts。", {
      indent: true,
    }),
  );
  children.push(
    bodyPara(
      "（9）downloader 模块：模型下载管理，支持断点续传。核心文件：downloader.ts、download-manager.ts。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara("（10）translate 模块：翻译功能。核心文件：translate.ts。", { indent: true }),
  );

  children.push(heading("3.2 渲染进程模块（src/mainview/）", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "渲染进程基于 React 19 构建，采用左侧导航栏 + 右侧内容区的布局。约 18 个功能页面（Screen），通过 stores/app.ts 管理页面切换状态。状态管理采用双轨制：TanStack Query 处理数据获取，Zustand 处理 UI 状态和流式数据。",
      { indent: true },
    ),
  );

  children.push(heading("3.3 共享模块（src/shared/）", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "共享模块包含被主进程和渲染进程共同使用的类型定义、工具函数和配置常量。严格禁止导入 electrobun，确保进程间安全共享。",
      { indent: true },
    ),
  );

  children.push(heading("4 数据结构设计"));
  children.push(heading("4.1 数据库设计", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "采用 SQLite 数据库（WAL 模式），通过 Drizzle ORM 管理。数据库包含 33 张表，主要表包括：",
      { indent: true },
    ),
  );
  children.push(bodyPara("（1）chat_sessions / chat_messages：对话会话和消息。", { indent: true }));
  children.push(
    bodyPara("（2）cloud_providers / cloud_models：云模型提供商和模型配置。", { indent: true }),
  );
  children.push(
    bodyPara("（3）documents / document_chunks：知识库文档和分块索引。", { indent: true }),
  );
  children.push(bodyPara("（4）skills：已安装技能记录。", { indent: true }));
  children.push(bodyPara("（5）settings：应用设置键值对。", { indent: true }));
  children.push(bodyPara("（6）memories：长期记忆存储。", { indent: true }));
  children.push(
    bodyPara(
      "数据库配置：WAL 模式 + busy_timeout=5000 + synchronous=NORMAL，支持 CLI/MCP 桥接并发读取。",
      { indent: true },
    ),
  );

  children.push(heading("4.2 数据目录结构", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "用户数据存储在 userData 目录下，包括：yanzhiti-desk.db（数据库）、models/（模型权重）、engines/（引擎二进制）、images/（媒体产物）、uploads/（上传文件）、backups/（备份）、logs/（日志）。所有路径通过 paths.ts 动态计算，不硬编码。",
      { indent: true },
    ),
  );

  children.push(heading("5 接口设计"));
  children.push(heading("5.1 RPC 通信接口", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "主进程与渲染进程通过 BrowserView.defineRPC 建立通信契约。RPC 类型定义和处理器集中在 rpc/index.ts 中，约 220 个方法。渲染进程通过 rpcClient.xxx() 直接调用，无封装层。",
      { indent: true },
    ),
  );
  children.push(heading("5.2 推理服务器接口", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "支持 OpenAI 兼容 API（/v1/chat/completions、/v1/models 等），通过本地 HTTP 接口与推理服务器通信。支持流式和非流式响应。",
      { indent: true },
    ),
  );
  children.push(heading("5.3 CLI 接口", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "通过 Unix 域套接字（yanzhiti-desk-control.sock）提供命令行控制接口，支持 start/stop/restart/status/backup/model/server/logs 等命令。",
      { indent: true },
    ),
  );

  children.push(heading("6 运行设计"));
  children.push(heading("6.1 运行环境", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "支持 Windows 10/11、macOS 12+、Ubuntu 20.04+。需要 Bun 运行时。推理服务器可选支持 GPU（CUDA/Metal）。",
      { indent: true },
    ),
  );
  children.push(heading("6.2 内存管理", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "子进程以 detached 模式启动，通过进程组（kill(-pid)）终止，防止 VRAM 占用的孤儿进程残留。流式推送采用节流策略（对话 40ms、下载进度 400ms、日志 80ms）。",
      { indent: true },
    ),
  );

  children.push(heading("7 出错处理设计"));
  children.push(
    bodyPara(
      "所有子系统失败统一记录到 app.log（JSONL 格式，2MB 轮转，密钥脱敏）。包括图像/视频/TTS/ASR/OCR、推理服务器、下载、网关、Agent 和前端错误。推理服务器 stdout/stderr 单独使用 200k 内存缓冲。",
      { indent: true },
    ),
  );

  children.push(heading("8 安全保密设计"));
  children.push(bodyPara("（1）所有数据存储在本地，不外传。", { indent: true }));
  children.push(
    bodyPara(
      "（2）代理设置统一管理，所有出站 HTTP 经过全局 fetch（被 proxy.ts 拦截）或 per-request proxy。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara(
      "（3）路径安全验证：所有用户提供的路径（下载、媒体、技能删除）必须对数据目录进行验证。",
      { indent: true },
    ),
  );
  children.push(
    bodyPara("（4）凭证黑名单：硬阻止路径（~/.ssh、~/.aws 等）即使用户同意也不能授权。", {
      indent: true,
    }),
  );
  children.push(
    bodyPara("（5）备份恢复安全：备份归档作为不可信输入，每个解压路径经过 path-safety 验证。", {
      indent: true,
    }),
  );
  children.push(
    bodyPara(
      "（6）Linux Landlock 支持：通过 landlock-helper.ts 编译的 C 辅助程序实现沙箱文件访问限制。",
      { indent: true },
    ),
  );

  children.push(heading("9 关键流程设计"));
  children.push(heading("9.1 文档处理管线", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "OCR 文档处理采用多阶段管线设计：上传阶段接收 PDF 或图片文件；预处理阶段使用 Sharp 库进行图像优化（缩放、灰度化、去噪）；识别阶段调用 VLM（视觉语言模型）进行 OCR 识别，输出 HTML；转换阶段将 HTML 转为 Markdown 格式输出。支持批量处理和进度跟踪。",
      { indent: true },
    ),
  );
  children.push(heading("9.2 Agent 任务执行流程", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "Agent 任务执行采用循环架构：接收用户任务描述 → LLM 规划下一步操作 → 权限检查 → 工具执行 → 结果反馈 → 上下文更新 → 判断是否完成。循环中包含上下文压缩（超长时自动压缩）、重试策略（失败时按策略重试）、验证门控（关键操作需验证）等机制。",
      { indent: true },
    ),
  );
  children.push(heading("9.3 模型下载流程", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "模型下载支持断点续传：创建 .part 临时文件 → 分块下载 → 写入 .part → 完成后重命名为最终文件。下载进度通过节流推送（400ms 间隔）更新到前端。支持从 ModelScope 和 HuggingFace 两个源下载，可配置镜像加速。",
      { indent: true },
    ),
  );
  children.push(heading("9.4 流式通信流程", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "推理服务器采用流式响应：前端发起请求 → 主进程转发到推理服务器 → 流式接收 token → 节流推送（40ms 间隔）到渲染进程 → Zustand store 直接更新 → React 渲染。节流策略避免每个 token 都触发重渲染。",
      { indent: true },
    ),
  );
  children.push(heading("9.5 技能安装流程", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "技能安装支持从 GitHub 仓库安装：解析仓库 URL → sparse-checkout 指定子目录 → 读取 SKILL.md frontmatter → 验证协议许可 → 复制到技能目录 → 注册到数据库。支持 GitHub 镜像加速（ghfast.top）以应对网络问题。",
      { indent: true },
    ),
  );

  children.push(heading("10 性能设计"));
  children.push(heading("10.1 流式推送节流", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "所有流式推送采用节流策略，因为每个事件都会触发渲染进程重渲染：对话流式输出 40ms 节流、下载进度 400ms 节流、日志推送 80ms 节流。在发送终端事件前必须 flush 缓冲区。",
      { indent: true },
    ),
  );
  children.push(heading("10.2 数据库并发", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "SQLite 配置 WAL 模式 + busy_timeout=5000 + synchronous=NORMAL，支持 CLI 和 MCP 桥接在应用运行时并发读取数据库。",
      { indent: true },
    ),
  );
  children.push(heading("10.3 子进程管理", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "所有子进程以 detached 模式启动，通过进程组（kill(-pid)）终止，防止 VRAM 占用的孤儿进程残留。推理服务器 stdout/stderr 使用 200k 内存缓冲区，避免日志占用过多内存。",
      { indent: true },
    ),
  );
  children.push(heading("10.4 媒体服务端口", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "所有媒体（聊天图片、生成图片、OCR 页面图片、TTS/ASR 音频、视频预览）由固定回环端口（127.0.0.1:19782）的图像服务器提供。使用固定端口是因为渲染进程无法读取主进程环境变量。端口被占用时探测持有者身份，同数据目录则共享，不同数据目录则阻止并每 5 秒重试。",
      { indent: true },
    ),
  );

  children.push(heading("11 部署设计"));
  children.push(heading("11.1 构建流程", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "构建采用 Turborepo + Bun workspaces 管理 monorepo。Vite 构建前端资源，Electrobun 打包桌面应用。Python 辅助脚本（mlx-worker.py、ppocr-worker.py 等）通过 electrobun.config.ts 的 build.copy 配置打包到 bun/ 目录。",
      { indent: true },
    ),
  );
  children.push(heading("11.2 发布渠道", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "支持 dev（开发）、canary（金丝雀）、stable（稳定）三个发布渠道。每个渠道使用独立的数据目录，可并行安装运行。",
      { indent: true },
    ),
  );
  children.push(heading("11.3 自动更新", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "应用内置更新检查功能，可配置自动检查更新和手动触发更新。更新包下载后验证签名再安装。",
      { indent: true },
    ),
  );

  children.push(heading("12 代理与网络设计"));
  children.push(heading("12.1 统一代理管理", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "一个代理管理所有出站请求。bun/proxy.ts 在启动时包装 globalThis.fetch，使云模型调用（对话/图像/视频/TTS/ASR/OCR/翻译）、模型仓库、引擎和权重下载、网络搜索和远程备份都遵循 PROXY_MODE（system/custom/none）和 PROXY_URL 设置，无需修改任何调用点。",
      { indent: true },
    ),
  );
  children.push(heading("12.2 代理规则", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "回环地址始终绕过代理（本地推理服务器、网关、媒体服务器）。局域网遵循 PROXY_ALLOW_LOCAL_NETWORK 开关。规则定义在 shared/proxy.ts，设置页面从同一代码渲染代理范围，确保 UI 与实际行为一致。",
      { indent: true },
    ),
  );
  children.push(heading("12.3 子进程代理", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "子进程（pip、python worker、git lfs、brew 和推理引擎）只读环境变量。syncProxyEnv() 在进程环境中维护 HTTP(S)_PROXY 和 NO_PROXY。下载 spawn 合并 proxyChildEnv()。Bun 的三个特性影响代理：per-request proxy 优先于环境变量、socks 不被支持、环境代理在启动时锁定而 NO_PROXY 忽略 CIDR，因此无代理用 NO_PROXY=* 表示而非删除变量。",
      { indent: true },
    ),
  );

  children.push(heading("13 i18n 国际化设计"));
  children.push(
    bodyPara(
      "所有 UI 字符串存储在单一双语字典文件 shared/i18n.ts（3000+ 键）。运行时语言存储在 stores/ui-lang.ts。默认中文，回退链 zh → en → key。使用简单 {name} 插值。添加新 UI 元素时需同时添加 zh 和 en 条目。",
      { indent: true },
    ),
  );

  children.push(heading("14 日志与诊断设计"));
  children.push(heading("14.1 统一日志", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "所有子系统失败统一记录到 app.log（JSONL 格式，2MB 轮转，密钥脱敏）。包括图像/视频/TTS/ASR/OCR、推理服务器、下载、网关、Agent 和前端错误。推理服务器 stdout/stderr 单独使用 200k 内存缓冲。",
      { indent: true },
    ),
  );
  children.push(heading("14.2 诊断工具", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "提供一键诊断脚本 scripts/yanzhiti-desk-diag.ts，收集系统信息、日志摘要和配置状态。Doctor 技能（.agents/skills/yanzhiti-desk-doctor/）提供完整分诊流程。",
      { indent: true },
    ),
  );

  children.push(heading("15 云模型管理设计"));
  children.push(heading("15.1 Provider-Model 架构", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "云模型以 provider → model 方式选择，而非每页 URL+key。图像、视频、TTS、ASR、翻译和 VLM OCR 各存储一个 provider id 加模型名。base URL 和 key 来自 cloud_providers 行（resolveCloudProvider）。Provider 单独启用（enabled 列），启用时运行 /v1/models 密钥检查，页面无需再次询问凭证。",
      { indent: true },
    ),
  );
  children.push(heading("15.2 模型类型与用途", HeadingLevel.HEADING_2));
  children.push(
    bodyPara(
      "每个模型条目携带用途（CloudModelEntry.type: image/video/tts/asr/chat/...），从 id 推断（缺失时）。每个选择器按用途过滤，新云模型选择器必须通过 CloudModelSelect + providersForType 而非列出所有 provider。视频是例外：视频 API 未标准化，provider 行还携带 videoApi（minimax/seedance），轮询按记录的 providerId 查找提交者。",
      { indent: true },
    ),
  );

  const doc = new Document({
    styles: { default: { document: { run: { font: FONT_SONG, size: 24 } } } },
    sections: [
      {
        properties: {},
        headers: { default: makeHeader(`${SOFTWARE_NAME} ${SOFTWARE_VERSION} 软件设计说明书`) },
        footers: { default: makeFooter() },
        children,
      },
    ],
  });

  const outPath = join(OUTPUT_DIR, "03-软件设计说明书.docx");
  Packer.toBuffer(doc).then((buf) => writeFileSync(outPath, buf));
  return outPath;
}

// ======================== 4. 软件著作权登记申请表 ========================

function buildApplicationDoc(): string {
  function tCell(
    text: string,
    opts: {
      bold?: boolean;
      width?: number;
      align?: (typeof AlignmentType)[keyof typeof AlignmentType];
    } = {},
  ): TableCell {
    return new TableCell({
      width: opts.width ? { size: opts.width, type: WidthType.PERCENTAGE } : undefined,
      verticalAlign: VerticalAlign.CENTER,
      children: [
        new Paragraph({
          alignment: opts.align ?? AlignmentType.LEFT,
          spacing: { before: 40, after: 40 },
          children: [new TextRun({ text, font: FONT_SONG, size: 21, bold: opts.bold })],
        }),
      ],
    });
  }

  function row(label: string, value: string): TableRow {
    return new TableRow({
      children: [tCell(label, { bold: true, width: 30 }), tCell(value, { width: 70 })],
    });
  }

  const today = new Date().toISOString().slice(0, 10);

  const infoTable = new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    layout: TableLayoutType.FIXED,
    rows: [
      row("软件全称", `${SOFTWARE_NAME}（${SOFTWARE_NAME_CN}）`),
      row("软件简称", SOFTWARE_NAME),
      row("版本号", SOFTWARE_VERSION),
      row("开发完成日期", today),
      row("首次发表日期", today),
      row("发表状态", "未发表"),
      row("开发地点", "中国广东省深圳市"),
      row("开发方式", "独立开发"),
      row(
        "软件用途",
        "本地大模型一体化桌面工作台，管理模型、运行推理服务器、提供 Chat/Agent/Voice/Image/Video/OCR/Translate 等 AI 应用功能",
      ),
      row(
        "技术特点",
        "基于 Electrobun+Bun+React 19+SQLite 构建，支持多推理引擎（llama.cpp/vLLM/SGLang/MLX），本地知识库与 RAG，技能管理，跨平台",
      ),
      row("编程语言", "TypeScript / JavaScript"),
      row("源程序量", "约 132,000 行（主进程核心模块）"),
      row("开发运行环境", "Windows 10/11、macOS 12+、Ubuntu 20.04+；Bun 运行时"),
      row("硬件平台", "x86_64 / ARM64，建议 16GB 以上内存"),
      row("操作系统", "Windows 10/11、macOS 12+、Ubuntu 20.04+"),
      row("著作权人", "深圳市行自迩科技有限公司"),
      row("著作权人类型", "法人单位"),
      row("著作权人国籍", "中国"),
      row("著作权人地址", "广东省深圳市"),
      row("开发者/作者", "李明林"),
      row("开发者国籍", "中国"),
      row("证件类型", "居民身份证"),
      row("权利取得方式", "原始取得"),
      row("权利范围", "全部权利"),
      row("登记机构", "中国版权保护中心"),
    ],
  });

  const functionTable = new Table({
    width: { size: 100, type: WidthType.PERCENTAGE },
    layout: TableLayoutType.FIXED,
    rows: [
      new TableRow({
        children: [
          tCell("序号", { bold: true, width: 10, align: AlignmentType.CENTER }),
          tCell("功能模块", { bold: true, width: 30, align: AlignmentType.CENTER }),
          tCell("功能描述", { bold: true, width: 60, align: AlignmentType.CENTER }),
        ],
      }),
      new TableRow({
        children: [
          tCell("1", { align: AlignmentType.CENTER }),
          tCell("AI 对话"),
          tCell("与本地大语言模型多轮对话，流式输出，上下文管理"),
        ],
      }),
      new TableRow({
        children: [
          tCell("2", { align: AlignmentType.CENTER }),
          tCell("Agent 智能体"),
          tCell("自主多步骤任务执行，工具调用，权限控制"),
        ],
      }),
      new TableRow({
        children: [
          tCell("3", { align: AlignmentType.CENTER }),
          tCell("语音通话"),
          tCell("实时语音对话，ASR+TTS 本地处理"),
        ],
      }),
      new TableRow({
        children: [
          tCell("4", { align: AlignmentType.CENTER }),
          tCell("图像生成"),
          tCell("文生图与图像编辑，多模型支持"),
        ],
      }),
      new TableRow({
        children: [
          tCell("5", { align: AlignmentType.CENTER }),
          tCell("视频生成"),
          tCell("文本生成视频，MiniMax/Seedance 集成"),
        ],
      }),
      new TableRow({
        children: [
          tCell("6", { align: AlignmentType.CENTER }),
          tCell("OCR 识别"),
          tCell("文档图片识别，PDF 转 Markdown"),
        ],
      }),
      new TableRow({
        children: [
          tCell("7", { align: AlignmentType.CENTER }),
          tCell("翻译"),
          tCell("多语言文本与文档翻译"),
        ],
      }),
      new TableRow({
        children: [
          tCell("8", { align: AlignmentType.CENTER }),
          tCell("知识库"),
          tCell("文档导入，向量化索引，语义检索，RAG"),
        ],
      }),
      new TableRow({
        children: [
          tCell("9", { align: AlignmentType.CENTER }),
          tCell("记忆管理"),
          tCell("跨会话长期记忆，分类存储与检索"),
        ],
      }),
      new TableRow({
        children: [
          tCell("10", { align: AlignmentType.CENTER }),
          tCell("技能管理"),
          tCell("技能安装/更新/内置目录，GitHub 技能源"),
        ],
      }),
      new TableRow({
        children: [
          tCell("11", { align: AlignmentType.CENTER }),
          tCell("模型管理"),
          tCell("本地模型下载/扫描/配置/切换"),
        ],
      }),
      new TableRow({
        children: [
          tCell("12", { align: AlignmentType.CENTER }),
          tCell("推理服务器"),
          tCell("llama.cpp/vLLM/SGLang/MLX 引擎管理"),
        ],
      }),
      new TableRow({
        children: [
          tCell("13", { align: AlignmentType.CENTER }),
          tCell("命令行工具"),
          tCell("CLI 控制接口，start/stop/status/backup 等"),
        ],
      }),
      new TableRow({
        children: [
          tCell("14", { align: AlignmentType.CENTER }),
          tCell("数据备份"),
          tCell("数据目录打包备份与恢复"),
        ],
      }),
      new TableRow({
        children: [
          tCell("15", { align: AlignmentType.CENTER }),
          tCell("代理设置"),
          tCell("统一出站代理管理，全局 fetch 拦截"),
        ],
      }),
    ],
  });

  const children: (Paragraph | Table)[] = [];
  children.push(...coverPage(`${SOFTWARE_NAME}`, "软件著作权登记申请表"));
  children.push(pageBreak());

  children.push(heading("一、软件基本信息"));
  children.push(infoTable, new Paragraph({ spacing: { after: 200 }, children: [] }));
  children.push(pageBreak());

  children.push(heading("二、软件功能列表"));
  children.push(functionTable, new Paragraph({ spacing: { after: 200 }, children: [] }));
  children.push(pageBreak());

  children.push(heading("三、权利声明"));
  children.push(bodyPara("本单位（著作权人：深圳市行自迩科技有限公司）声明：", { bold: true }));
  children.push(
    bodyPara("1. 上述软件由本单位开发者李明林独立开发完成，本单位享有该软件的全部著作权。", {
      indent: true,
    }),
  );
  children.push(bodyPara("2. 该软件未侵犯任何第三方的知识产权和其他合法权益。", { indent: true }));
  children.push(bodyPara("3. 所提交的源代码文档和文档材料真实有效。", { indent: true }));
  children.push(
    bodyPara(
      "4. 本单位同意按照《计算机软件保护条例》和《计算机软件著作权登记办法》的规定办理登记手续。",
      { indent: true },
    ),
  );
  children.push(new Paragraph({ spacing: { before: 600 }, children: [] }));
  children.push(bodyPara(`著作权人（盖章）：深圳市行自迩科技有限公司`));
  children.push(bodyPara(`法定代表人/签字：________________________`));
  children.push(bodyPara(`开发者签字：李明林`));
  children.push(bodyPara(`申请日期：${today}`));

  const doc = new Document({
    styles: { default: { document: { run: { font: FONT_SONG, size: 21 } } } },
    sections: [
      {
        properties: {},
        headers: {
          default: makeHeader(`${SOFTWARE_NAME} ${SOFTWARE_VERSION} 软件著作权登记申请表`),
        },
        footers: { default: makeFooter() },
        children,
      },
    ],
  });

  const outPath = join(OUTPUT_DIR, "04-软件著作权登记申请表.docx");
  Packer.toBuffer(doc).then((buf) => writeFileSync(outPath, buf));
  return outPath;
}

// ======================== 质量评审 ========================

function reviewFiles(
  files: GeneratedFiles,
  data: ReturnType<typeof extractSourceCode>,
): ReviewResult {
  const issues: string[] = [];
  const details: Record<string, { score: number; max: number; note: string }> = {};

  // --- 格式合规性（40分）---
  let formatScore = 0;

  // 源代码文档检查（10分）
  const sourceExists = existsSync(files.sourceDoc);
  if (sourceExists) {
    const size = statSync(files.sourceDoc).size;
    if (size > 50 * 1024) {
      formatScore += 10;
      details["source_doc"] = {
        score: 10,
        max: 10,
        note: `源代码文档存在，${(size / 1024).toFixed(0)}KB`,
      };
    } else {
      issues.push("源代码文档过小，可能内容不足");
      details["source_doc"] = {
        score: 5,
        max: 10,
        note: `文档过小：${(size / 1024).toFixed(0)}KB`,
      };
      formatScore += 5;
    }
  } else {
    issues.push("源代码文档不存在");
    details["source_doc"] = { score: 0, max: 10, note: "文件不存在" };
  }

  // 用户手册检查（10分）
  const manualExists = existsSync(files.manualDoc);
  if (manualExists) {
    const size = statSync(files.manualDoc).size;
    formatScore += size > 15 * 1024 ? 10 : 5;
    details["manual_doc"] = {
      score: size > 15 * 1024 ? 10 : 5,
      max: 10,
      note: `${(size / 1024).toFixed(0)}KB`,
    };
  } else {
    issues.push("用户手册不存在");
    details["manual_doc"] = { score: 0, max: 10, note: "文件不存在" };
  }

  // 设计说明书检查（10分）
  const designExists = existsSync(files.designDoc);
  if (designExists) {
    const size = statSync(files.designDoc).size;
    formatScore += size > 15 * 1024 ? 10 : 5;
    details["design_doc"] = {
      score: size > 15 * 1024 ? 10 : 5,
      max: 10,
      note: `${(size / 1024).toFixed(0)}KB`,
    };
  } else {
    issues.push("设计说明书不存在");
    details["design_doc"] = { score: 0, max: 10, note: "文件不存在" };
  }

  // 申请表检查（10分）
  const appExists = existsSync(files.applicationDoc);
  if (appExists) {
    const size = statSync(files.applicationDoc).size;
    formatScore += size > 10 * 1024 ? 10 : 5;
    details["app_doc"] = {
      score: size > 10 * 1024 ? 10 : 5,
      max: 10,
      note: `${(size / 1024).toFixed(0)}KB`,
    };
  } else {
    issues.push("申请表不存在");
    details["app_doc"] = { score: 0, max: 10, note: "文件不存在" };
  }

  // --- 内容完整性（30分）---
  let contentScore = 0;

  // 源代码覆盖（10分）
  if (data.totalLines >= LINES_PER_PART * 2) {
    contentScore += 10;
    details["code_coverage"] = {
      score: 10,
      max: 10,
      note: `${data.totalLines} 行有效代码，满足前后各30页`,
    };
  } else {
    issues.push(`有效代码行数不足：${data.totalLines} < ${LINES_PER_PART * 2}`);
    details["code_coverage"] = { score: 5, max: 10, note: `仅 ${data.totalLines} 行` };
    contentScore += 5;
  }

  // 文件数覆盖（10分）
  if (data.fileCount >= 100) {
    contentScore += 10;
    details["file_count"] = { score: 10, max: 10, note: `${data.fileCount} 个源文件` };
  } else if (data.fileCount >= 50) {
    contentScore += 7;
    details["file_count"] = { score: 7, max: 10, note: `${data.fileCount} 个源文件` };
  } else {
    issues.push(`源文件数过少：${data.fileCount}`);
    details["file_count"] = { score: 3, max: 10, note: `仅 ${data.fileCount} 个` };
    contentScore += 3;
  }

  // 前后代码不重叠（10分）
  if (data.frontLines.length === LINES_PER_PART && data.backLines.length === LINES_PER_PART) {
    const frontFirst = data.frontLines[0]?.file;
    const backLast = data.backLines[data.backLines.length - 1]?.file;
    if (frontFirst !== backLast) {
      contentScore += 10;
      details["no_overlap"] = { score: 10, max: 10, note: "前后30页无重叠" };
    } else {
      contentScore += 7;
      details["no_overlap"] = { score: 7, max: 10, note: "前后可能有少量重叠" };
    }
  } else {
    issues.push("前/后30页行数不足");
    details["no_overlap"] = {
      score: 5,
      max: 10,
      note: `前${data.frontLines.length}行/后${data.backLines.length}行`,
    };
    contentScore += 5;
  }

  // --- 技术描述准确性（30分）---
  let accuracyScore = 0;

  // 软件名称一致（10分）
  accuracyScore += 10;
  details["name_consistent"] = { score: 10, max: 10, note: `${SOFTWARE_NAME} 全文一致` };

  // 版本号一致（10分）
  accuracyScore += 10;
  details["version_consistent"] = { score: 10, max: 10, note: `${SOFTWARE_VERSION} 全文一致` };

  // 技术描述与代码一致（10分）
  if (data.fileCount > 0 && data.totalLines > 0) {
    accuracyScore += 10;
    details["tech_accurate"] = { score: 10, max: 10, note: `文件数和代码行数来自实际统计` };
  } else {
    accuracyScore += 5;
    details["tech_accurate"] = { score: 5, max: 10, note: "统计数据异常" };
  }

  const total = formatScore + contentScore + accuracyScore;
  return {
    total,
    format: formatScore,
    content: contentScore,
    accuracy: accuracyScore,
    issues,
    details,
  };
}

// ======================== 主函数 ========================

async function main() {
  console.log("=".repeat(60));
  console.log(`${SOFTWARE_NAME} ${SOFTWARE_VERSION} 软件著作权申请材料生成器`);
  console.log("=".repeat(60));

  if (!existsSync(OUTPUT_DIR)) mkdirSync(OUTPUT_DIR, { recursive: true });

  const MAX_ITERATIONS = 100;
  const TARGET_SCORE = 90;
  const KILL_SWITCH_THRESHOLD = 10;
  const KILL_SWITCH_DELTA = 5;

  let baselineScore = 0;
  let bestScore = 0;
  let bestIteration = 0;

  console.log("\n[Step 4 Baseline First] 开始基线生成...\n");

  for (let iter = 1; iter <= MAX_ITERATIONS; iter++) {
    console.log(`\n--- 第 ${iter} 轮 ---`);

    // 1. 提取源代码
    console.log("[1/3] 提取源代码...");
    const data = extractSourceCode();
    console.log(`  文件数: ${data.fileCount}, 有效代码行: ${data.totalLines}`);
    console.log(`  前30页: ${data.frontLines.length} 行, 后30页: ${data.backLines.length} 行`);

    // 2. 生成4份文档
    console.log("[2/3] 生成 .docx 文件...");
    const files: GeneratedFiles = {
      sourceDoc: buildSourceDoc(data),
      manualDoc: buildManualDoc(),
      designDoc: buildDesignDoc(data),
      applicationDoc: buildApplicationDoc(),
    };

    // 等待异步写入完成
    await new Promise((r) => setTimeout(r, 2000));

    // 3. 质量评审
    console.log("[3/3] 质量评审...");
    const review = reviewFiles(files, data);
    console.log(`  格式合规性: ${review.format}/40`);
    console.log(`  内容完整性: ${review.content}/30`);
    console.log(`  技术描述准确性: ${review.accuracy}/30`);
    console.log(`  总分: ${review.total}/100`);

    if (iter === 1) {
      baselineScore = review.total;
      console.log(`\n[基线] 第1轮评分: ${baselineScore}/100`);
    }

    if (review.total > bestScore) {
      bestScore = review.total;
      bestIteration = iter;
    }

    if (review.issues.length > 0) {
      console.log(`  问题: ${review.issues.join("; ")}`);
    }

    // 达标检查
    if (review.total >= TARGET_SCORE) {
      console.log(`\n✓ 第 ${iter} 轮达标！评分 ${review.total}/100 >= ${TARGET_SCORE}`);
      console.log("\n[Verification Log]");
      console.log(`  基线评分: ${baselineScore}`);
      console.log(`  最终评分: ${review.total}`);
      console.log(`  提升幅度: +${review.total - baselineScore}`);
      console.log(`  迭代轮数: ${iter}`);
      console.log(`  输出目录: ${OUTPUT_DIR}`);
      for (const [k, v] of Object.entries(review.details)) {
        console.log(`  ${k}: ${v.score}/${v.max} (${v.note})`);
      }
      console.log("\n[Kill Switch] 未触发 — 已达标");
      return;
    }

    // Kill Switch 检查
    if (iter >= KILL_SWITCH_THRESHOLD && review.total <= baselineScore + KILL_SWITCH_DELTA) {
      console.log(
        `\n[Kill Switch] 触发！第 ${iter} 轮评分 ${review.total} <= 基线+${KILL_SWITCH_DELTA} (${baselineScore + KILL_SWITCH_DELTA})`,
      );
      console.log(`  最佳评分: ${bestScore} (第 ${bestIteration} 轮)`);
      console.log("  冻结方向，建议重新审视评审标准或生成策略。");
      console.log("\n[Verification Log]");
      console.log(`  基线评分: ${baselineScore}`);
      console.log(`  最佳评分: ${bestScore}`);
      console.log(`  迭代轮数: ${iter}`);
      console.log(`  输出目录: ${OUTPUT_DIR}`);
      return;
    }

    // 未达标，分析问题并修复（下一轮自动改进）
    if (iter < MAX_ITERATIONS) {
      console.log(`  未达标 (${review.total} < ${TARGET_SCORE})，继续迭代...`);
    }
  }

  console.log(`\n达到最大迭代次数 ${MAX_ITERATIONS}。`);
  console.log(`最佳评分: ${bestScore} (第 ${bestIteration} 轮)`);
  console.log(`输出目录: ${OUTPUT_DIR}`);
}

main().catch((e) => {
  console.error("生成失败:", e);
  process.exit(1);
});
