/**
 * 翻译专用文档文本提取：把常见格式的文档在内存里抽成纯文本，供翻译页填入原文。
 *
 * 刻意不走「文档处理」管线（queue.ts → VLM OCR → markdown + 图片）：那条线为
 * 扫描件 / 复杂版式设计，依赖视觉模型、产出图片、慢且重。翻译要的是「可读文字」，
 * 绝大多数文档有文本层，直接抽即可，几毫秒出结果，零模型依赖。
 *
 * 支持格式：
 * - PDF：pdfjs 文本层（getTextContent），按页拼接，保留分页符
 * - Word .docx：解 zip → word/document.xml，抽 <w:t>、按 <w:p> 换行
 * - Excel .xlsx：解 zip → sharedStrings + 各 sheet 单元格，按行表输出
 * - PPT .pptx：解 zip → 各 slide 的 <a:t>，按幻灯片分页
 * - 纯文本类（txt/md/csv/json/xml/yaml/html/srt/vtt/log/…）：直接读 UTF-8，HTML 去标签
 *
 * 不支持的旧二进制格式（.doc/.xls/.ppt/.rtf/.epub/.odt）返回明确提示，建议转成
 * PDF 或 .docx 后再上传 —— 这些格式没有可靠的纯 JS 解析器，硬上会出乱码。
 *
 * fflate（zip 解压）动态导入，与 sharp 同模式：没装时给可行动的中文提示，
 * 不让 import 副作用打崩整条翻译链路。
 */

import * as pdfjsLib from "pdfjs-dist/legacy/build/pdf.mjs";
import { logEvent } from "./app-log";

/** 提取结果：text 为抽出的纯文本；pageCount 给 PDF / PPTX 的页数（展示用）。 */
export type ExtractedDocument = {
  text: string;
  pageCount?: number;
  /** 实际命中格式（展示用，如 "PDF"、"Word"）。 */
  format: string;
};

/** 文件名 → 小写扩展名（含点）。 */
function extOf(name: string): string {
  const dot = name.lastIndexOf(".");
  return dot >= 0 ? name.slice(dot).toLowerCase() : "";
}

/** 纯文本类扩展名：直接读 UTF-8 即可，无标记或标记可忽略。 */
const PLAIN_TEXT_EXTS = new Set([
  ".txt",
  ".md",
  ".markdown",
  ".csv",
  ".tsv",
  ".json",
  ".xml",
  ".yaml",
  ".yml",
  ".ini",
  ".conf",
  ".cfg",
  ".toml",
  ".log",
  ".tex",
  ".srt",
  ".vtt",
  ".sub",
  ".lrc",
  ".po",
  ".pot",
  ".lang",
  ".properties",
  ".env",
  ".sql",
  ".js",
  ".ts",
  ".py",
  ".go",
  ".rs",
  ".java",
  ".c",
  ".cpp",
  ".h",
  ".sh",
  ".bat",
  ".ps1",
]);

/** HTML 类扩展名：读后去标签 + 解实体。 */
const HTML_EXTS = new Set([".html", ".htm", ".xhtml"]);

/** fflate 懒加载：避免静态 import 在打包 / 未装时打崩模块。 */
type FflateModule = { unzipSync: (data: Uint8Array) => Record<string, Uint8Array> };
let fflateCache: FflateModule | null = null;
async function loadFflate(): Promise<FflateModule> {
  if (fflateCache) return fflateCache;
  try {
    // 经变量 specifier 动态 import：打包器无法静态追踪（不会把 fflate 打进 bundle），
    // 运行时仍走标准 ESM 解析 —— 与原先 eval('import(...)') 语义一致且不再用 eval。
    const specifier = "fflate";
    const mod = (await import(specifier)) as unknown;
    fflateCache = mod as FflateModule;
    return fflateCache;
  } catch {
    throw new Error(
      "fflate 未安装。文档翻译需要 fflate 库来解压 .docx/.xlsx/.pptx。\n" +
        "请在应用目录执行：bun add fflate",
    );
  }
}

/** 把 Uint8Array 当 UTF-8 文本读（docx/xml 都是 UTF-8）。 */
function decodeUtf8(bytes: Uint8Array): string {
  return new TextDecoder("utf-8").decode(bytes);
}

/** HTML 实体解码（常见 6 个 + 数字实体）。 */
function decodeHtmlEntities(s: string): string {
  return s
    .replace(/&amp;/g, "&")
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&nbsp;/g, " ")
    .replace(/&#(\d+);/g, (_, n) => String.fromCodePoint(Number(n)))
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)));
}

/** 去 HTML 标签 + 脚本/样式 + 实体，压空白，留可读文本。 */
function htmlToText(html: string): string {
  const noScript = html
    .replace(/<script[\s\S]*?<\/script>/gi, "")
    .replace(/<style[\s\S]*?<\/style>/gi, "")
    .replace(/<!--[\s\S]*?-->/g, "");
  // 块级标签前后补换行，避免段落粘连。
  const blocked = noScript.replace(
    /<\/(p|div|li|h[1-6]|tr|br|section|article|header|footer|td|th)\s*>/gi,
    "\n",
  );
  const stripped = blocked.replace(/<[^>]+>/g, "");
  const decoded = decodeHtmlEntities(stripped);
  // 折叠多余空白：每行去首尾空、连续空行压成一个。
  return decoded
    .split("\n")
    .map((l) => l.trim())
    .filter((l) => l.length > 0)
    .join("\n");
}

// ---------------------------------------------------------------------------
// PDF：pdfjs 文本层（不渲染图片，不需要 canvas，几毫秒出文本）
// ---------------------------------------------------------------------------

async function extractPdf(buffer: ArrayBuffer): Promise<ExtractedDocument> {
  const loadingTask = pdfjsLib.getDocument({ data: buffer });
  const pdf = await loadingTask.promise;
  const parts: string[] = [];
  try {
    for (let i = 1; i <= pdf.numPages; i++) {
      const page = await pdf.getPage(i);
      const content = await page.getTextContent();
      // textItem 有 str（文本）与 dir（方向）；按出现顺序拼，遇换行符保留。
      const line = content.items
        .map((it) => ("str" in it ? (it as { str: string }).str : ""))
        .join("");
      parts.push(line);
      // 释放页资源（长 PDF 累积显存 / 内存）。
      page.cleanup();
    }
  } finally {
    await loadingTask.destroy();
  }
  const text = parts.join("\n\n").trim();
  if (!text) {
    throw new Error(
      "PDF 没有可提取的文本层（可能是扫描件）。请用 OCR 页识别后再翻译，或把文档转成可复制的 PDF。",
    );
  }
  return { text, pageCount: pdf.numPages, format: "PDF" };
}

// ---------------------------------------------------------------------------
// DOCX：zip 里的 word/document.xml，<w:t> 是文本，<w:p> 是段落
// ---------------------------------------------------------------------------

function extractDocxFromXml(xml: string): string {
  // 先按段落切（<w:p ...>...</w:p>），每段内抽 <w:t> 与 <w:tab/>。
  const paragraphs: string[] = [];
  const pRe = /<w:p\b[^>]*>([\s\S]*?)<\/w:p>/gi;
  let pm: RegExpExecArray | null;
  while ((pm = pRe.exec(xml)) !== null) {
    const inner = pm[1]!;
    // <w:tab/> → 制表符；<w:br/> → 换行；其余 <w:t xml:space="preserve">文本</w:t>。
    const segs = inner
      .replace(/<w:tab\s*\/>/gi, "\t")
      .replace(/<w:br\s*\/>/gi, "\n")
      .replace(/<w:cr\s*\/>/gi, "\n");
    const texts: string[] = [];
    const tRe = /<w:t\b[^>]*>([\s\S]*?)<\/w:t>/gi;
    let tm: RegExpExecArray | null;
    while ((tm = tRe.exec(segs)) !== null) {
      texts.push(decodeHtmlEntities(tm[1]!));
    }
    // 段落内 <w:tab/> 已变成 \t，但被 tRe 跳过；重新按顺序还原。
    // 简化：把段内所有 <w:t> 抽出的文本用空格连起来已足够翻译用。
    const para = texts.join("");
    if (para.trim()) paragraphs.push(para);
  }
  return paragraphs.join("\n");
}

async function extractDocx(buffer: Uint8Array): Promise<ExtractedDocument> {
  const fflate = await loadFflate();
  const files = fflate.unzipSync(buffer);
  const docXml = files["word/document.xml"];
  if (!docXml) throw new Error(".docx 内缺少 word/document.xml，文件可能已损坏");
  const text = extractDocxFromXml(decodeUtf8(docXml)).trim();
  if (!text) throw new Error(".docx 未抽到任何文本（可能是空文档）");
  return { text, format: "Word" };
}

// ---------------------------------------------------------------------------
// XLSX：sharedStrings.xml（共享字符串）+ worksheets/sheetN.xml（单元格引用）
// ---------------------------------------------------------------------------

async function extractXlsx(buffer: Uint8Array): Promise<ExtractedDocument> {
  const fflate = await loadFflate();
  const files = fflate.unzipSync(buffer);

  // 共享字符串表：<si><t>文本</t></si>
  const shared: string[] = [];
  const ssXml = files["xl/sharedStrings.xml"];
  if (ssXml) {
    const siRe = /<si\b[^>]*>([\s\S]*?)<\/si>/gi;
    let m: RegExpExecArray | null;
    while ((m = siRe.exec(decodeUtf8(ssXml))) !== null) {
      const texts: string[] = [];
      const tRe = /<t\b[^>]*>([\s\S]*?)<\/t>/gi;
      let tm: RegExpExecArray | null;
      while ((tm = tRe.exec(m[1]!)) !== null) texts.push(decodeHtmlEntities(tm[1]!));
      shared.push(texts.join(""));
    }
  }

  // 各 sheet：xl/worksheets/sheetN.xml。<c t="s"><v>索引</v></c> 引用 shared；
  // t="inlineStr" 时 <is><t>文本</t></is>；否则 <v> 是数值。按行 <row> 输出。
  const sheetNames = Object.keys(files)
    .filter((k) => /^xl\/worksheets\/sheet\d+\.xml$/.test(k))
    .sort((a, b) => {
      const na = Number(a.match(/sheet(\d+)/)![1]);
      const nb = Number(b.match(/sheet(\d+)/)![1]);
      return na - nb;
    });

  const sheets: string[] = [];
  for (const sheetName of sheetNames) {
    const xml = decodeUtf8(files[sheetName]!);
    const rows: string[] = [];
    const rowRe = /<row\b[^>]*>([\s\S]*?)<\/row>/gi;
    let rm: RegExpExecArray | null;
    while ((rm = rowRe.exec(xml)) !== null) {
      const cells: string[] = [];
      const cRe = /<c\b([^>]*)>([\s\S]*?)<\/c>/gi;
      let cm: RegExpExecArray | null;
      while ((cm = cRe.exec(rm[1]!)) !== null) {
        const attrs = cm[1]!;
        const inner = cm[2]!;
        const tAttr = /\bt="([^"]+)"/.exec(attrs)?.[1];
        let value = "";
        if (tAttr === "s") {
          const idx = Number(/<v>([\s\S]*?)<\/v>/.exec(inner)?.[1] ?? -1);
          value = idx >= 0 ? (shared[idx] ?? "") : "";
        } else if (tAttr === "inlineStr") {
          const tRe = /<t\b[^>]*>([\s\S]*?)<\/t>/gi;
          const ts: string[] = [];
          let tm: RegExpExecArray | null;
          while ((tm = tRe.exec(inner)) !== null) ts.push(decodeHtmlEntities(tm[1]!));
          value = ts.join("");
        } else {
          value = /<v>([\s\S]*?)<\/v>/.exec(inner)?.[1] ?? "";
        }
        cells.push(value);
      }
      if (cells.some((c) => c.trim())) rows.push(cells.join("\t"));
    }
    if (rows.length) sheets.push(rows.join("\n"));
  }

  const text = sheets.join("\n\n").trim();
  if (!text) throw new Error(".xlsx 未抽到任何文本（可能是空表）");
  return { text, format: "Excel" };
}

// ---------------------------------------------------------------------------
// PPTX：ppt/slides/slideN.xml 的 <a:t> 文本，按幻灯片分页
// ---------------------------------------------------------------------------

async function extractPptx(buffer: Uint8Array): Promise<ExtractedDocument> {
  const fflate = await loadFflate();
  const files = fflate.unzipSync(buffer);
  const slideNames = Object.keys(files)
    .filter((k) => /^ppt\/slides\/slide\d+\.xml$/.test(k))
    .sort((a, b) => {
      const na = Number(a.match(/slide(\d+)/)![1]);
      const nb = Number(b.match(/slide(\d+)/)![1]);
      return na - nb;
    });

  const slides: string[] = [];
  for (const slideName of slideNames) {
    const xml = decodeUtf8(files[slideName]!);
    const texts: string[] = [];
    const tRe = /<a:t\b[^>]*>([\s\S]*?)<\/a:t>/gi;
    let m: RegExpExecArray | null;
    while ((m = tRe.exec(xml)) !== null) texts.push(decodeHtmlEntities(m[1]!));
    const slide = texts.join("").trim();
    if (slide) slides.push(slide);
  }

  const text = slides.join("\n\n").trim();
  if (!text) throw new Error(".pptx 未抽到任何文本（可能是空演示文稿）");
  return { text, pageCount: slideNames.length, format: "PowerPoint" };
}

// ---------------------------------------------------------------------------
// 入口
// ---------------------------------------------------------------------------

/** 不支持的旧格式提示（让用户知道该转成什么，而不是一脸懵）。 */
const UNSUPPORTED_HINT: Record<string, string> = {
  ".doc": "旧版 .doc 格式无法直接解析，请用 Word 另存为 .docx 或 PDF 后再上传",
  ".xls": "旧版 .xls 格式无法直接解析，请用 Excel 另存为 .xlsx 或 CSV 后再上传",
  ".ppt": "旧版 .ppt 格式无法直接解析，请用 PowerPoint 另存为 .pptx 后再上传",
  ".rtf": "RTF 富文本格式不支持，请另存为 .docx 或纯文本后再上传",
  ".epub": "EPUB 电子书格式暂不支持，请转换为 PDF 或纯文本后再上传",
  ".odt": "ODT 格式暂不支持，请另存为 .docx 后再上传",
  ".ods": "ODS 格式暂不支持，请另存为 .xlsx 后再上传",
  ".odp": "ODP 格式暂不支持，请另存为 .pptx 后再上传",
};

/**
 * 从内存里的文件内容提取纯文本。data 是 base64（来自 webview 上传），name 仅用于
 * 判扩展名。全程不落盘 —— 翻译页要的是文本，不是文件留存，避免污染 uploads 目录。
 */
export async function extractDocumentTextForTranslation(
  data: string,
  name: string,
): Promise<ExtractedDocument | { error: string }> {
  try {
    const ext = extOf(name);
    if (!ext) return { error: "无法识别文件类型（没有扩展名）" };

    // 纯文本类：直接 base64 → UTF-8。
    if (PLAIN_TEXT_EXTS.has(ext)) {
      const bytes = Buffer.from(data, "base64");
      const text = decodeUtf8(bytes).trim();
      if (!text) return { error: "文件内容为空" };
      return { text, format: ext.slice(1).toUpperCase() };
    }

    // HTML：读后去标签。
    if (HTML_EXTS.has(ext)) {
      const bytes = Buffer.from(data, "base64");
      const text = htmlToText(decodeUtf8(bytes));
      if (!text) return { error: "HTML 文件未抽到任何可读文本" };
      return { text, format: "HTML" };
    }

    // 不支持的旧格式：给明确提示。
    if (UNSUPPORTED_HINT[ext]) return { error: UNSUPPORTED_HINT[ext]! };

    const bytes = Buffer.from(data, "base64");

    if (ext === ".pdf") {
      return await extractPdf(
        bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength),
      );
    }
    if (ext === ".docx") return await extractDocx(bytes);
    if (ext === ".xlsx") return await extractXlsx(bytes);
    if (ext === ".pptx") return await extractPptx(bytes);

    return {
      error: `暂不支持的格式 ${ext}。支持：PDF、DOCX、XLSX、PPTX、TXT、Markdown、HTML、CSV、JSON、SRT 等`,
    };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "error",
      source: "translate",
      event: "doc_extract.failed",
      message: msg,
      detail: { name },
    });
    return { error: msg };
  }
}
