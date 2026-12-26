import { expect, test } from "bun:test";
import { extractProseHtml, fetchMarketSkillMarkdown, htmlToMarkdown, looksChinese } from "./market-detail";

const PAGE = `<html><body>
  <div class="wrap"><span>SKILL.md</span></div>
  <div class="prose prose-invert max-w-none">
    <h1>Example Skill</h1>
    <h2>When To Use</h2>
    <ul><li>First <strong>item</strong></li><li>Second</li></ul>
    <p>Read <a href="https://example.com/doc">the doc</a> first.</p>
    <pre><code>echo &lt;hi&gt;</code></pre>
    <div><p>Nested div body</p></div>
  </div>
  <footer>not part of the skill</footer>
</body></html>`;

test("只取 SKILL.md 之后包含嵌套 div 的 prose 容器", () => {
  const prose = extractProseHtml(PAGE);
  expect(prose).not.toBeNull();
  expect(prose).toContain("Nested div body");
  expect(prose).not.toContain("not part of the skill");
  expect(extractProseHtml("<html>no skill doc</html>")).toBeNull();
});

test("正文转成带标题、列表、链接与代码块的 Markdown", () => {
  const markdown = htmlToMarkdown(extractProseHtml(PAGE) ?? "");
  expect(markdown).toContain("# Example Skill");
  expect(markdown).toContain("## When To Use");
  expect(markdown).toContain("- First **item**");
  expect(markdown).toContain("[the doc](https://example.com/doc)");
  expect(markdown).toContain("```");
  expect(markdown).toContain("echo <hi>");
  expect(markdown).not.toContain("<li>");
});

test("代码块里的语法高亮标签被剥掉，转义文本保留", () => {
  // skills.sh 的 code 内部是 <span class="code-line">…</span> 行结构。
  const markdown = htmlToMarkdown(
    '<pre><code><span class="code-line">NO FIXES WITHOUT ROOT CAUSE</span><span class="code-line">echo &lt;hi&gt;</span></code></pre>',
  );
  expect(markdown).toContain("NO FIXES WITHOUT ROOT CAUSE");
  expect(markdown).toContain("echo <hi>");
  expect(markdown).not.toContain("<span");
  expect(markdown).not.toContain("code-line");
});

test("looksChinese：中文占比达到阈值判中文，纯英文不判", () => {
  expect(looksChinese("系统化调试方法：先收集证据。")).toBe(true);
  expect(looksChinese("Systematic debugging: collect evidence first.")).toBe(false);
  expect(looksChinese("")).toBe(false);
});

test("非法来源或技能名直接拒绝，不会变成任意 URL", async () => {
  expect(await fetchMarketSkillMarkdown("https://evil.com/x", "skill")).toEqual({ markdown: null });
  expect(await fetchMarketSkillMarkdown("owner/repo/../secret", "skill")).toEqual({ markdown: null });
  expect(await fetchMarketSkillMarkdown("owner/repo", "../secret")).toEqual({ markdown: null });
});
