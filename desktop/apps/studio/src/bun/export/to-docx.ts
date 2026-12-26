/**
 * canonical HTML 片段 → DOCX（纯本地，不起浏览器、不访问网络）。
 *
 * 用已装依赖 `docx` 直接构建 OOXML AST，而不是引入 html-to-docx 之类的转换库：
 * 后者会为远程 <img> 走 axios 下载，与「导出内容一步都不出本机」的约束冲突，
 * 也不好控制公式 / Mermaid 的降级方式。
 *
 * 支持：标题、段落、粗斜体、行内代码、链接、有序/无序列表、引用、代码块、
 * 表格、水平线、图片（含 Mermaid SVG 转 PNG）；KaTeX 已在 build-document 里降级成 LaTeX 文本。
 */
import { load, type CheerioAPI } from "cheerio";

/**
 * cheerio 1.2 不再从入口重导出 domhandler 的 AnyNode，且 domhandler 没有提升到顶层
 * node_modules，无法直接 import。节点形状由下面的 nameOf/textOf 做 duck typing 判定，
 * 这里用 any 换回 $() 的重载匹配（cheerio 自己的泛型推导会得到 unknown，无法传参）。
 */
type AnyNode = any;
import sharp from "sharp";
import {
  AlignmentType,
  BorderStyle,
  Document,
  ExternalHyperlink,
  HeadingLevel,
  ImageRun,
  Packer,
  Paragraph,
  ShadingType,
  Table,
  TableCell,
  TableRow,
  TextRun,
  WidthType,
  type IParagraphOptions,
} from "docx";

type DocxInline = TextRun | ImageRun | ExternalHyperlink;
type DocxBlock = Paragraph | Table;

const BLOCK_TAGS = new Set([
  "address",
  "article",
  "aside",
  "blockquote",
  "details",
  "div",
  "dl",
  "fieldset",
  "figcaption",
  "figure",
  "footer",
  "form",
  "h1",
  "h2",
  "h3",
  "h4",
  "h5",
  "h6",
  "header",
  "hgroup",
  "hr",
  "main",
  "nav",
  "ol",
  "p",
  "pre",
  "section",
  "table",
  "ul",
]);

type NodeLike = { type?: string; name?: string; tagName?: string; data?: string };

function nameOf(node: AnyNode): string {
  const n = node as unknown as NodeLike;
  if (n.type === "text" || n.type === "comment") return n.type === "text" ? "#text" : "#comment";
  return (n.name ?? n.tagName ?? "").toLowerCase();
}

function textOf(node: AnyNode): string {
  return (node as unknown as NodeLike).data ?? "";
}

/** 从 inline style 里取颜色（Shiki 高亮用），只认 #rrggbb / rgb()，其余忽略。 */
function colorFromStyle(style: string | undefined): string | undefined {
  if (!style) return undefined;
  const hex = /color\s*:\s*#([0-9a-f]{6})/i.exec(style)?.[1];
  if (hex) return hex.toUpperCase();
  const rgb = /color\s*:\s*rgb\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*\)/i.exec(style);
  if (rgb) {
    const toHex = (v: string) =>
      Math.max(0, Math.min(255, Number(v)))
        .toString(16)
        .padStart(2, "0");
    return `${toHex(rgb[1]!)}${toHex(rgb[2]!)}${toHex(rgb[3]!)}`.toUpperCase();
  }
  return undefined;
}

function parseDataImage(src: string): Buffer | null {
  const match = /^data:image\/[^;]+;base64,([\s\S]+)$/i.exec(src.trim());
  if (!match) return null;
  try {
    return Buffer.from(match[1]!, "base64");
  } catch {
    return null;
  }
}

/** 图片统一转成 PNG 并等比缩到正文宽度，避免几百 MB 的原图把 docx 撑爆。 */
async function pngFromBytes(
  input: Buffer,
): Promise<{ data: Buffer; width: number; height: number } | null> {
  try {
    const png = await sharp(input, { failOn: "none" }).png().toBuffer();
    const meta = await sharp(png).metadata();
    const w = meta.width ?? 560;
    const h = meta.height ?? 320;
    const scale = Math.min(1, 560 / Math.max(1, w));
    return { data: png, width: Math.round(w * scale), height: Math.round(h * scale) };
  } catch {
    return null;
  }
}

async function inlineImage($: CheerioAPI, node: AnyNode): Promise<ImageRun | null> {
  if (nameOf(node) === "svg") {
    const svg = $.html(node);
    const converted = await pngFromBytes(Buffer.from(svg, "utf8"));
    return converted
      ? new ImageRun({
          data: converted.data,
          transformation: { width: converted.width, height: converted.height },
          type: "png",
        })
      : null;
  }
  const src = $(node).attr("src") ?? "";
  const bytes = parseDataImage(src);
  if (!bytes) return null;
  const converted = await pngFromBytes(bytes);
  return converted
    ? new ImageRun({
        data: converted.data,
        transformation: { width: converted.width, height: converted.height },
        type: "png",
      })
    : null;
}

type InlineStyle = {
  bold?: boolean;
  italics?: boolean;
  strike?: boolean;
  code?: boolean;
  color?: string;
  link?: string;
};

/** 递归展开 inline 节点 → TextRun / ImageRun / 超链接。 */
async function inlineChildren(
  $: CheerioAPI,
  node: AnyNode,
  inherited: InlineStyle = {},
): Promise<DocxInline[]> {
  const out: DocxInline[] = [];
  for (const child of $(node).contents().toArray()) {
    const name = nameOf(child);
    if (name === "#comment") continue;
    if (name === "#text") {
      const value = textOf(child);
      if (!value) continue;
      out.push(
        new TextRun({
          text: value,
          bold: inherited.bold,
          italics: inherited.italics,
          strike: inherited.strike,
          ...(inherited.code ? { font: "Consolas", size: 19, color: "B4232F" } : {}),
          ...(inherited.color ? { color: inherited.color } : {}),
        }),
      );
      continue;
    }
    if (name === "br") {
      out.push(new TextRun({ text: "", break: 1 }));
      continue;
    }
    if (name === "img" || name === "svg") {
      const image = await inlineImage($, child);
      if (image) out.push(image);
      else out.push(new TextRun({ text: "[图片]", italics: true, color: "59636E" }));
      continue;
    }
    if (name === "script" || name === "iframe" || name === "style") continue;

    const style: InlineStyle = { ...inherited };
    if (name === "strong" || name === "b") style.bold = true;
    if (name === "em" || name === "i") style.italics = true;
    if (name === "del" || name === "s") style.strike = true;
    if (name === "code" || name === "kbd" || name === "samp") style.code = true;
    const color = colorFromStyle($(child).attr("style"));
    if (color) style.color = color;
    const href = name === "a" ? $(child).attr("href") : undefined;
    if (href && /^https?:\/\//i.test(href)) style.link = href;

    const nested = await inlineChildren($, child, style);
    if (style.link) {
      out.push(
        new ExternalHyperlink({
          link: style.link,
          children: nested.filter((item): item is TextRun => item instanceof TextRun),
        }),
      );
    } else {
      out.push(...nested);
    }
  }
  return out.length > 0 ? out : [new TextRun("")];
}

function paragraph(children: DocxInline[], opts: IParagraphOptions = {}): Paragraph {
  return new Paragraph({ ...opts, children: children.length > 0 ? children : [new TextRun("")] });
}

/** 代码块：Shiki 每行一个 <span class="line">，没有时才按 \n 拆。 */
function codeLines($: CheerioAPI, node: AnyNode): string[] {
  const lines = $(node).find(".line").toArray();
  if (lines.length > 0) return lines.map((line) => $(line).text());
  return $(node).text().replace(/\r\n/g, "\n").split("\n");
}

async function blockFromNode($: CheerioAPI, node: AnyNode, depth = 0): Promise<DocxBlock[]> {
  if (depth > 12) return [];
  const name = nameOf(node);
  if (name === "#comment") return [];
  if (name === "#text") {
    const value = textOf(node).trim();
    return value ? [paragraph([new TextRun(value)])] : [];
  }
  if (name === "script" || name === "iframe" || name === "style" || name === "head") return [];

  const el = $(node);
  switch (name) {
    case "h1":
    case "h2":
    case "h3":
    case "h4":
    case "h5":
    case "h6": {
      const level = Number(name.slice(1));
      const headings = [
        HeadingLevel.HEADING_1,
        HeadingLevel.HEADING_2,
        HeadingLevel.HEADING_3,
        HeadingLevel.HEADING_4,
        HeadingLevel.HEADING_5,
        HeadingLevel.HEADING_6,
      ] as const;
      return [
        paragraph(await inlineChildren($, node), { heading: headings[Math.min(5, level - 1)] }),
      ];
    }
    case "p":
      return [paragraph(await inlineChildren($, node), { spacing: { after: 140 } })];
    case "hr":
      return [
        paragraph([new TextRun("")], {
          border: { bottom: { style: BorderStyle.SINGLE, size: 4, color: "D1D9E0" } },
        }),
      ];
    case "pre": {
      const lines = codeLines($, node);
      return lines.map((line) =>
        paragraph([new TextRun({ text: line || " ", font: "Consolas", size: 18 })], {
          shading: { type: ShadingType.CLEAR, fill: "F6F8FA" },
          spacing: { after: 0, line: 260 },
          indent: { left: 160 },
        }),
      );
    }
    case "blockquote": {
      const inner = await blocksOf($, node, depth + 1);
      return inner
        .map((block) =>
          block instanceof Table
            ? block
            : paragraph([new TextRun({ text: el.text().trim(), italics: true, color: "59636E" })], {
                indent: { left: 360 },
                border: { left: { style: BorderStyle.SINGLE, size: 12, color: "D1D9E0" } },
                spacing: { after: 140 },
              }),
        )
        .slice(0, 1);
    }
    case "ul":
    case "ol": {
      const items = el.children("li").toArray();
      const result: DocxBlock[] = [];
      for (let i = 0; i < items.length; i += 1) {
        const children = await inlineChildren($, items[i]!);
        if (name === "ol") {
          result.push(
            paragraph([new TextRun(`${i + 1}. `), ...children], {
              indent: { left: 360 },
              spacing: { after: 60 },
            }),
          );
        } else {
          result.push(paragraph(children, { bullet: { level: 0 }, spacing: { after: 60 } }));
        }
      }
      return result;
    }
    case "table": {
      const rows: TableRow[] = [];
      const trs = el.find("tr").toArray();
      for (const tr of trs) {
        const cells: TableCell[] = [];
        for (const cell of $(tr).children("th, td").toArray()) {
          const isHeader = nameOf(cell) === "th";
          const childBlocks = await blocksOf($, cell, depth + 1);
          const paragraphs = childBlocks.filter((b): b is Paragraph => b instanceof Paragraph);
          cells.push(
            new TableCell({
              children:
                paragraphs.length > 0
                  ? paragraphs
                  : [paragraph([new TextRun($(cell).text().trim())])],
              shading: isHeader ? { type: ShadingType.CLEAR, fill: "F6F8FA" } : undefined,
            }),
          );
        }
        if (cells.length > 0)
          rows.push(new TableRow({ children: cells, tableHeader: rows.length === 0 }));
      }
      return rows.length > 0
        ? [new Table({ rows, width: { size: 100, type: WidthType.PERCENTAGE } })]
        : [];
    }
    case "img":
    case "svg": {
      const image = await inlineImage($, node);
      return [
        paragraph(
          image ? [image] : [new TextRun({ text: "[图片]", italics: true, color: "59636E" })],
          { alignment: AlignmentType.CENTER },
        ),
      ];
    }
    default: {
      // 容器 / 未知标签：有块级子节点就递归，否则按一个段落收拢 inline 内容。
      const kids = el.contents().toArray();
      const hasBlock = kids.some((kid) => BLOCK_TAGS.has(nameOf(kid)));
      if (hasBlock) return blocksOf($, node, depth + 1);
      const text = el.text().trim();
      return text ? [paragraph(await inlineChildren($, node), { spacing: { after: 100 } })] : [];
    }
  }
}

async function blocksOf($: CheerioAPI, node: AnyNode, depth: number): Promise<DocxBlock[]> {
  const out: DocxBlock[] = [];
  for (const child of $(node).contents().toArray()) {
    out.push(...(await blockFromNode($, child, depth)));
  }
  return out;
}

/** HTML 片段 → DOCX 字节。 */
export async function htmlToDocx(bodyHtml: string): Promise<Uint8Array> {
  const $ = load(bodyHtml || "", {}, false);
  const children = await blocksOf($, $.root()[0] as AnyNode, 0);
  const doc = new Document({
    creator: "YANZHITI DESK",
    title: "Exported document",
    styles: {
      default: {
        document: {
          run: { font: "Microsoft YaHei", size: 21 },
          paragraph: { spacing: { line: 320 } },
        },
      },
    },
    sections: [
      {
        properties: { page: { margin: { top: 1200, right: 1100, bottom: 1200, left: 1100 } } },
        children: children.length > 0 ? children : [paragraph([new TextRun("(空文档)")])],
      },
    ],
  });
  const buffer = await Packer.toBuffer(doc);
  return new Uint8Array(buffer);
}
