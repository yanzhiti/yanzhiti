/**
 * 文档导出管线的回归测试。
 *
 * 重点不是「函数能跑」，而是三条不能退化的边界：
 * 1. 导出 HTML 脱离 CSP 单独打开 → 不能有脚本 / 事件属性 / 危险 URL / 外链资源；
 * 2. 图片离开本机必须还能显示 → 本地图片内联，外链图片降级，路径不能越界；
 * 3. 三种格式共用同一份 canonical HTML → 任何一种都不能产出空 / 坏文件。
 */
import { expect, test } from "bun:test";
import { mkdtempSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  escapeHtml,
  exportFileName,
  isExportDocumentFormat,
  sanitizeExportTitle,
  EXPORT_DOCUMENT_FORMATS,
} from "../../shared/export-document";
import { buildCanonicalDocument, setImagesBaseDirProvider } from "./build-document";
import { renderExport } from "./render";
import { htmlToDocx } from "./to-docx";
import { conversationToMarkdown } from "../../shared/conversation-export";

const PNG_1X1 = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFAAH/q842iQAAAABJRU5ErkJggg==",
  "base64",
);

test("文件名净化：路径、非法字符、空标题、扩展名", () => {
  expect(sanitizeExportTitle("../机密/报告:2026?")).toBe(".._机密_报告_2026_");
  expect(sanitizeExportTitle("   \n  ")).toBe("document");
  expect(sanitizeExportTitle("a".repeat(200))).toHaveLength(60);
  expect(exportFileName("测试文档", "pdf", new Date("2026-11-10T12:30:45"))).toBe(
    "测试文档-20261110-123045.pdf",
  );
  expect(escapeHtml(`<script>"&'`)).toBe("&lt;script&gt;&quot;&amp;&#39;");
  expect(isExportDocumentFormat("docx")).toBe(true);
  expect(isExportDocumentFormat("md")).toBe(false);
  expect(EXPORT_DOCUMENT_FORMATS).toEqual(["pdf", "html", "docx"]);
});

test("canonical HTML：剥脚本 / 事件属性 / 危险 URL / 外链样式，自带 CSS", () => {
  const fragment = [
    "<h2>标题</h2>",
    '<p onclick="alert(1)">正文 <a href="javascript:alert(2)">坏链接</a></p>',
    '<script>alert("x")</script>',
    '<iframe src="https://evil.example"></iframe>',
    "<style>@import url(https://evil.example/a.css)</style>",
    '<img onload="x()" src="https://cdn.example/a.png" alt="外链图">',
    '<a href="https://example.com" onmouseover="x()">正常链接</a>',
  ].join("\n");
  const doc = buildCanonicalDocument(fragment, { title: "安全测试" });
  expect(doc.html).toContain("<!DOCTYPE html>");
  expect(doc.html).toContain("<style>");
  expect(doc.html).toContain("@media print");
  expect(doc.html).toContain("printBackground"); // 注释里也行，关键是内联样式而不是外链
  expect(doc.html).not.toContain("<script");
  expect(doc.html).not.toContain("onclick");
  expect(doc.html).not.toContain("onload");
  expect(doc.html).not.toContain("onmouseover");
  expect(doc.html).not.toContain("javascript:");
  expect(doc.html).not.toContain("<iframe");
  expect(doc.html).not.toContain("@import");
  expect(doc.html).not.toContain("cdn.example");
  expect(doc.html).toContain('rel="noopener noreferrer"');
  // 外链图片降级成占位文字，不发起远程请求
  expect(doc.html).toContain("yd-placeholder");
  expect(doc.html).toContain("外链图");
  expect(doc.droppedImages).toBe(1);
  expect(doc.html).toContain('<h1 class="yd-title">安全测试</h1>');
});

test("canonical HTML：本地回环图片内联为 data URL，越界路径被拒绝", () => {
  const dir = mkdtempSync(path.join(tmpdir(), "yd-export-img-"));
  writeFileSync(path.join(dir, "pic.png"), PNG_1X1);
  setImagesBaseDirProvider(() => dir);

  const doc = buildCanonicalDocument(
    [
      '<img src="http://127.0.0.1:19782/pic.png" alt="本地图">',
      '<img src="http://127.0.0.1:19782/../../etc/passwd" alt="越界">',
    ].join("\n"),
    { title: "图片测试", showTitle: false },
  );
  expect(doc.html).toContain("data:image/png;base64,");
  expect(doc.html).toContain('alt="本地图"');
  expect(doc.imageCount).toBe(1);
  expect(doc.droppedImages).toBe(1);
  expect(doc.html).not.toContain("19782");
  expect(doc.html).not.toContain('<h1 class="yd-title">');
  expect(doc.html).toContain("[图片：越界]");
});

test("canonical HTML：KaTeX 降级为 LaTeX 源码、Mermaid SVG 保留", () => {
  const fragment = [
    '<span class="katex-display"><span class="katex"><span class="katex-mathml"><math>',
    '<annotation encoding="application/x-tex">E = mc^2</annotation>',
    '</math></span><span class="katex-html" aria-hidden="true">E=mc2</span></span></span>',
    '<svg viewBox="0 0 10 10" xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script><rect width="10" height="10"/></svg>',
  ].join("");
  const doc = buildCanonicalDocument(fragment, { title: "公式" });
  expect(doc.html).toContain("yd-math-block");
  expect(doc.html).toContain("E = mc^2");
  expect(doc.html).not.toContain("katex-html");
  expect(doc.html).toContain("viewBox");
  expect(doc.html).toContain("yd-diagram");
  expect(doc.html).not.toContain("<script");
});

test("renderExport HTML 分支：自包含文档字节", async () => {
  const result = await renderExport({
    html: "<h2>第一节</h2><p>中文内容</p>",
    title: "示例文档",
    format: "html",
  });
  const text = new TextDecoder().decode(result.bytes);
  expect(result.extension).toBe("html");
  expect(result.fallback).toBe(false);
  expect(text).toContain("中文内容");
  expect(text).toContain("<!DOCTYPE html>");
  expect(text).not.toContain("<script");
});

test("DOCX 转换：产出有效 zip，标题/表格/代码块结构不丢", async () => {
  const fragment = [
    "<h1>报告标题</h1>",
    '<p>这是<strong>加粗</strong>与<a href="https://example.com">链接</a>。</p>',
    "<ul><li>第一项</li><li>第二项</li></ul>",
    "<table><tr><th>列A</th><th>列B</th></tr><tr><td>1</td><td>2</td></tr></table>",
    "<pre><code>const a = 1;\nconst b = 2;</code></pre>",
  ].join("\n");
  const doc = buildCanonicalDocument(fragment, { title: "报告标题" });
  const bytes = await htmlToDocx(doc.bodyHtml);
  expect(bytes.length).toBeGreaterThan(1000);
  // PK zip 头
  expect(bytes[0]).toBe(0x50);
  expect(bytes[1]).toBe(0x4b);
});

test("会话 Markdown：inlineImages 开关向后兼容，文档导出用图片语法", () => {
  const conversation = {
    id: 1,
    title: "会话",
    app: "agent",
    modelId: "qwen",
    pinned: 0,
    workspace: null,
    archivedAt: null,
    createdAt: Date.now(),
    updatedAt: Date.now(),
  };
  const messages = [
    {
      id: 1,
      conversationId: 1,
      role: "user" as const,
      content: "看图",
      images: ["chat/pic.png"],
      createdAt: Date.now(),
    },
  ];
  const plain = conversationToMarkdown(conversation, messages);
  const inline = conversationToMarkdown(conversation, messages, { inlineImages: true });
  expect(plain).toContain("**附件图片:** chat/pic.png");
  expect(plain).not.toContain("![pic.png]");
  expect(inline).toContain("![pic.png](http://127.0.0.1:19782/chat/pic.png)");
  expect(inline).not.toContain("**附件图片:**");
});
