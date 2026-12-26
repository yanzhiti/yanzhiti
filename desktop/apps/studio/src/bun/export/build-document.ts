/**
 * 把 webview 交来的「已渲染 HTML 片段」加工成一份**自包含、离线可打开**的文档。
 *
 * 三种格式共用这一步的产物：HTML 直接写盘、PDF 交给无头浏览器分页、DOCX 用同一份
 * 片段做结构转换。这样「预览里看到什么」和「导出得到什么」永远一致。
 *
 * 安全约束（导出的 HTML 会脱离应用 CSP 被浏览器打开）：
 * - 剥掉脚本 / iframe / 事件属性 / 危险 URL；
 * - 本地图片服务 URL 换成 data URL，其它外链图片一律降级成占位文字，**不发起任何远程请求**；
 * - 图片路径一律经 safeJoin 限制在媒体目录内，禁止 ../ 逃逸。
 */
import { existsSync, readFileSync } from "fs";
import path from "path";
import { load } from "cheerio";

import { escapeHtml, sanitizeExportTitle } from "../../shared/export-document";
import { isLoopbackHost } from "../../shared/server-info";
import { safeJoin } from "../path-safety";
import { EXPORT_DOCUMENT_CSS } from "./styles";

/**
 * 图片根目录由主进程入口注入：导出内核本身保持纯函数，不 import image-server
 * （那个模块会连带初始化 DB / 账户体系，单测不该被它拖住）。
 */
let imagesBaseDirProvider: (() => string) | null = null;
export function setImagesBaseDirProvider(fn: () => string): void {
  imagesBaseDirProvider = fn;
}

/** 会被整体删除的标签：它们要么能执行代码，要么会拉起外部资源 / 交互控件。 */
const DROP_TAGS = [
  "script",
  "iframe",
  "object",
  "embed",
  "link",
  "meta",
  "base",
  "style",
  "noscript",
  "template",
  "form",
  "input",
  "button",
  "select",
  "textarea",
  "audio",
  "video",
  "canvas",
  "source",
  "track",
].join(",");

const IMAGE_MIME: Record<string, string> = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".bmp": "image/bmp",
  ".svg": "image/svg+xml",
  ".avif": "image/avif",
  ".ico": "image/x-icon",
};

function isUnsafeUrl(value: string): boolean {
  const v = value.trim().toLowerCase();
  return (
    v.startsWith("javascript:") ||
    v.startsWith("vbscript:") ||
    v.startsWith("data:text/html") ||
    v.startsWith("file:") ||
    v.includes("\0")
  );
}

/** 回环媒体服务 URL → data URL。无法解析 / 越界 / 文件不存在时返回 null。 */
function inlineLocalImage(src: string): string | null {
  let parsed: URL;
  try {
    parsed = new URL(src);
  } catch {
    return null;
  }
  const host = parsed.hostname;
  if (!(isLoopbackHost(host) || host === "[::1]" || host === "::1")) return null;
  const ref = decodeURIComponent(parsed.pathname).replace(/^\/+/, "");
  if (!ref || !imagesBaseDirProvider) return null;
  const abs = safeJoin(imagesBaseDirProvider(), ref);
  if (!abs || !existsSync(abs)) return null;
  const ext = path.extname(abs).toLowerCase();
  const mime = IMAGE_MIME[ext];
  if (!mime) return null;
  try {
    const bytes = readFileSync(abs);
    // SVG 里也可能夹脚本，转成 base64 前先剥掉危险标签。
    const payload =
      ext === ".svg" ? stripSvgScript(bytes.toString("utf8")) : bytes.toString("base64");
    const encoded = ext === ".svg" ? Buffer.from(payload, "utf8").toString("base64") : payload;
    return `data:${mime};base64,${encoded}`;
  } catch {
    return null;
  }
}

function stripSvgScript(svg: string): string {
  return svg
    .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, "")
    .replace(/\son[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)/gi, "")
    .replace(/javascript:/gi, "");
}

export type BuiltDocument = {
  /** 完整 HTML5 文档（自包含）。 */
  html: string;
  /** 清理后、图片已内联的正文片段，供 DOCX 转换器复用。 */
  bodyHtml: string;
  /** 成功内联的图片数。 */
  imageCount: number;
  /** 因外链 / 缺失而降级的图片数。 */
  droppedImages: number;
};

export type BuildDocumentOptions = {
  title: string;
  /** 正文中是否插入一行大标题（会话导出的 Markdown 自带 # 标题时关掉）。 */
  showTitle?: boolean;
  /** 副标题，例如会话导出时的「模型 · 消息数」。 */
  subtitle?: string;
};

export function buildCanonicalDocument(
  fragment: string,
  options: BuildDocumentOptions,
): BuiltDocument {
  const $ = load(fragment || "", {}, false);
  let imageCount = 0;
  let droppedImages = 0;

  // 1) 危险节点与属性（做两次：删标签前后都可能有残留属性）。
  $(DROP_TAGS).remove();

  // 2) KaTeX → LaTeX 源码文本。KaTeX 的完整排版依赖外部 woff2 字体，
  //    内联 CSS 也救不回来；降级成源码反而保证离线可读、可复制。
  $(".katex, .katex-display").each((_, el) => {
    const node = $(el);
    // 从里向外替换：先处理 display 容器，避免重复处理同一棵子树。
    if (node.parent().hasClass("katex-display") || node.parent().hasClass("katex")) return;
    const tex = node.find('annotation[encoding="application/x-tex"]').first().text().trim();
    if (!tex) {
      node.remove();
      return;
    }
    const isBlock = node.hasClass("katex-display") || node.find(".katex-display").length > 0;
    const code = `<code class="yd-math">${escapeHtml(tex)}</code>`;
    node.replaceWith(isBlock ? `<div class="yd-math-block">${code}</div>` : code);
  });

  // 3) 图片：本地内联 / 外链降级。
  $("img").each((_, el) => {
    const node = $(el);
    const src = (node.attr("src") ?? "").trim();
    const alt = (node.attr("alt") ?? "").trim();
    node
      .removeAttr("srcset")
      .removeAttr("loading")
      .removeAttr("crossorigin")
      .removeAttr("data-src");
    node.removeAttr("onerror").removeAttr("onload");
    let inlined: string | null = null;
    if (src) {
      if (isUnsafeUrl(src)) {
        inlined = null;
      } else if (/^data:image\//i.test(src)) {
        inlined = src.startsWith("data:image/svg") ? stripDataSvg(src) : src;
      } else {
        inlined = inlineLocalImage(src);
      }
    }
    if (inlined) {
      node.attr("src", inlined);
      node.addClass("yd-image");
      imageCount += 1;
    } else {
      droppedImages += 1;
      node.replaceWith(
        `<span class="yd-placeholder">[图片${alt ? `：${escapeHtml(alt)}` : ""}]</span>`,
      );
    }
  });

  // 4) 内联 SVG（Mermaid 图）：保留矢量，去掉其中的脚本与事件属性。
  $("svg").each((_, el) => {
    const node = $(el);
    node.find("script, foreignObject script, iframe, object").remove();
    node.addClass("yd-diagram");
    // SVG 里的 class 可能是 Mermaid 自己的，保留无妨。
  });

  // 5) 全局属性清理：事件处理器、危险 URL、以及会触发外部请求的 srcset/poster。
  $("*").each((_, el) => {
    const attribs = (el as { attribs?: Record<string, string> }).attribs;
    if (!attribs) return;
    for (const name of Object.keys(attribs)) {
      const lower = name.toLowerCase();
      const value = attribs[name] ?? "";
      if (
        lower === "srcset" ||
        lower === "poster" ||
        lower === "srcdoc" ||
        lower === "formaction"
      ) {
        $(el).removeAttr(name);
        continue;
      }
      if (lower.startsWith("on")) {
        $(el).removeAttr(name);
        continue;
      }
      if ((lower === "href" || lower === "src" || lower === "xlink:href") && isUnsafeUrl(value)) {
        $(el).removeAttr(name);
        continue;
      }
      if (lower === "href" && value.startsWith("http")) {
        $(el).attr("rel", "noopener noreferrer").attr("target", "_blank");
      }
    }
  });

  // 6) 再删一次：替换过程中可能引入新的 <script>（理论上不该有，兜底）。
  $(DROP_TAGS).remove();

  const title = sanitizeExportTitle(options.title);
  const header = [
    options.showTitle === false ? "" : `<h1 class="yd-title">${escapeHtml(title)}</h1>`,
    options.subtitle ? `<p class="yd-meta">${escapeHtml(options.subtitle)}</p>` : "",
  ].join("");
  const bodyHtml = `${header}${$.html()}`;

  const html = [
    "<!DOCTYPE html>",
    '<html lang="zh-CN">',
    "<head>",
    '<meta charset="utf-8">',
    '<meta name="viewport" content="width=device-width, initial-scale=1">',
    '<meta name="generator" content="YANZHITI DESK">',
    `<title>${escapeHtml(title)}</title>`,
    `<style>${EXPORT_DOCUMENT_CSS}</style>`,
    "</head>",
    "<body>",
    `<article class="yd-doc">${bodyHtml}</article>`,
    "</body>",
    "</html>",
  ].join("\n");

  return { html, bodyHtml, imageCount, droppedImages };
}

/** data:image/svg+xml 里的脚本也要清掉，再重新编码回 data URL。 */
function stripDataSvg(src: string): string {
  const comma = src.indexOf(",");
  if (comma < 0) return src;
  const prefix = src.slice(0, comma + 1);
  const rest = src.slice(comma + 1);
  let svg = rest;
  try {
    if (/;base64/i.test(prefix)) svg = Buffer.from(rest, "base64").toString("utf8");
    else svg = decodeURIComponent(rest);
  } catch {
    return src;
  }
  const cleaned = stripSvgScript(svg);
  // 统一按 base64 输出：原 URL 可能是不带 ;base64 的 URL 编码形式，直接拼回前缀会解码错。
  return `data:image/svg+xml;base64,${Buffer.from(cleaned, "utf8").toString("base64")}`;
}
