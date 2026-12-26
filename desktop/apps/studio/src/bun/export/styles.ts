/**
 * 导出文档的自包含样式表。
 *
 * 界面上的 Markdown 靠 Tailwind + 应用内 CSS，导出的文件会脱离应用 CSP 单独打开，
 * 所以这里自带一份「文档样式」：只用元素 / 少量稳定 class 选择器，不依赖任何外链字体、
 * CDN 或脚本。中文走系统字体栈（微软雅黑 / PingFang SC / Noto Sans CJK），不嵌 CJK 字体。
 */
export const EXPORT_DOCUMENT_CSS = `
:root {
  --yd-fg: #1f2328;
  --yd-muted: #59636e;
  --yd-border: #d1d9e0;
  --yd-soft: #f6f8fa;
  --yd-link: #0969da;
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0;
  padding: 0;
  background: #fff;
  color: var(--yd-fg);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", "微软雅黑",
    "PingFang SC", "Hiragino Sans GB", "Noto Sans CJK SC", "Source Han Sans SC", sans-serif;
  font-size: 15px;
  line-height: 1.75;
}
.yd-doc {
  max-width: 860px;
  margin: 0 auto;
  padding: 32px 28px 64px;
  overflow-wrap: anywhere;
}
.yd-title {
  margin: 0 0 8px;
  font-size: 26px;
  font-weight: 700;
  line-height: 1.35;
  border-bottom: 1px solid var(--yd-border);
  padding-bottom: 12px;
}
.yd-meta {
  margin: 0 0 28px;
  color: var(--yd-muted);
  font-size: 12px;
}
.yd-doc h1, .yd-doc h2, .yd-doc h3, .yd-doc h4, .yd-doc h5, .yd-doc h6 {
  margin: 1.6em 0 0.6em;
  font-weight: 700;
  line-height: 1.35;
  break-after: avoid;
  page-break-after: avoid;
}
.yd-doc h1 { font-size: 1.9em; border-bottom: 1px solid var(--yd-border); padding-bottom: .3em; }
.yd-doc h2 { font-size: 1.5em; border-bottom: 1px solid var(--yd-border); padding-bottom: .3em; }
.yd-doc h3 { font-size: 1.25em; }
.yd-doc h4 { font-size: 1.1em; }
.yd-doc h5, .yd-doc h6 { font-size: 1em; color: var(--yd-muted); }
.yd-doc p { margin: 0 0 1em; }
.yd-doc a { color: var(--yd-link); text-decoration: underline; }
.yd-doc strong { font-weight: 700; }
.yd-doc em { font-style: italic; }
.yd-doc del { text-decoration: line-through; color: var(--yd-muted); }
.yd-doc ul, .yd-doc ol { margin: 0 0 1em; padding-left: 2em; }
.yd-doc li { margin: .25em 0; }
.yd-doc li > ul, .yd-doc li > ol { margin: .25em 0; }
.yd-doc blockquote {
  margin: 0 0 1em;
  padding: .2em 1em;
  border-left: 4px solid var(--yd-border);
  color: var(--yd-muted);
  background: var(--yd-soft);
  break-inside: avoid;
  page-break-inside: avoid;
}
.yd-doc blockquote > :last-child { margin-bottom: 0; }
.yd-doc hr { border: 0; border-top: 1px solid var(--yd-border); margin: 2em 0; }
.yd-doc code, .yd-doc .yd-math {
  font-family: "JetBrains Mono", "Cascadia Code", Consolas, "SFMono-Regular", Menlo, monospace;
  font-size: .88em;
  background: var(--yd-soft);
  border-radius: 4px;
  padding: .15em .35em;
}
.yd-doc pre {
  margin: 0 0 1.2em;
  padding: 14px 16px;
  border-radius: 8px;
  overflow-x: auto;
  font-size: 12.5px;
  line-height: 1.6;
  background: var(--yd-soft);
  border: 1px solid var(--yd-border);
  white-space: pre;
  break-inside: avoid;
  page-break-inside: avoid;
}
/* Shiki 自己带 inline background/color，这里只兜住没高亮的裸 pre。 */
.yd-doc pre[class*="shiki"] { color: inherit; }
.yd-doc pre code { background: none; border: 0; padding: 0; font-size: inherit; }
.yd-doc table {
  width: 100%;
  border-collapse: collapse;
  margin: 0 0 1.2em;
  font-size: 14px;
  break-inside: avoid;
  page-break-inside: avoid;
}
.yd-doc th, .yd-doc td { border: 1px solid var(--yd-border); padding: 7px 10px; text-align: left; }
.yd-doc th { background: var(--yd-soft); font-weight: 700; }
.yd-doc tr:nth-child(even) td { background: #fbfcfd; }
.yd-doc img { max-width: 100%; height: auto; border-radius: 6px; }
.yd-doc .yd-image { display: block; margin: 0 auto 1em; }
.yd-doc svg { max-width: 100%; height: auto; }
.yd-doc .yd-diagram { margin: 0 0 1.2em; text-align: center; break-inside: avoid; page-break-inside: avoid; }
.yd-doc .yd-math-block { display: block; margin: 0 0 1.2em; text-align: center; }
.yd-doc .yd-placeholder {
  color: var(--yd-muted); font-style: italic; border: 1px dashed var(--yd-border);
  padding: 8px 12px; border-radius: 6px; margin: 0 0 1em;
}
.yd-doc [data-streamdown] { max-width: 100%; }

@page { size: A4; margin: 16mm 14mm 18mm; }
@media print {
  html, body { background: #fff !important; }
  .yd-doc { max-width: none; padding: 0; }
  .yd-doc a { color: var(--yd-link); }
  .yd-doc pre, .yd-doc table, .yd-doc blockquote, .yd-doc .yd-diagram, .yd-doc img {
    break-inside: avoid;
    page-break-inside: avoid;
  }
  .yd-doc h1, .yd-doc h2, .yd-doc h3, .yd-doc h4, .yd-doc h5, .yd-doc h6 {
    break-after: avoid;
    page-break-after: avoid;
  }
  /* printBackground 打开后代码块底色才会跟着出来 */
  * { -webkit-print-color-adjust: exact !important; print-color-adjust: exact !important; }
}
`;
