import { describe, expect, test } from "bun:test";

import { parseChangelog, stripMarkdownInline, summarizeEntry } from "./changelog";

const SAMPLE = `# Changelog / 更新日志

All notable changes are documented here.

## [Unreleased]

### Added / 新增

- **还没发的东西**：不该出现在更新内容里。

## [0.2.6] - 2026-12-03

升级后首次启动会告诉你这次改了什么。

### Added / 新增

- **更新内容通知**：更新完在通知中心留一条未读消息。
- **更新内容弹窗**：点开就是本次版本的修复与新增列表。

### Fixed / 修复

- **旧版本静默**：不再出现更新完什么都没有的情况。
  - 这是子条目，不该被算成第 4 条。

### 验证

- tsc 通过。

## [0.2.5] - 2026-12-01

### Changed / 优化

- 其它改进。
`;

describe("parseChangelog", () => {
  test("按 ## [版本] 切段，[Unreleased] 不收", () => {
    const entries = parseChangelog(SAMPLE);
    expect(entries.map((entry) => entry.version)).toEqual(["0.2.6", "0.2.5"]);
    expect(entries[0]!.date).toBe("2026-12-03");
    expect(entries.some((entry) => /unreleased/i.test(entry.version))).toBe(false);
  });

  test("段落正文从标题行之后开始、到下一个版本段为止", () => {
    const entries = parseChangelog(SAMPLE);
    const body = entries[0]!.body;
    expect(body.startsWith("升级后首次启动")).toBe(true);
    expect(body).not.toContain("## [0.2.6]");
    expect(body).not.toContain("其它改进");
  });

  test("只把行首 `- ` 当一级条目，缩进子条目只留在正文里", () => {
    const entries = parseChangelog(SAMPLE);
    const fixed = entries[0]!.sections.find((section) => section.heading.includes("修复"));
    expect(fixed?.bullets.length).toBe(1);
    expect(entries[0]!.body).toContain("这是子条目");
  });

  test("没有日期的版本段 date 为 null", () => {
    const entries = parseChangelog("## [1.0.0]\n\n### Added\n\n- 首个版本\n");
    expect(entries[0]!.date).toBeNull();
  });

  test("空正文不报错，sections 为空", () => {
    const entries = parseChangelog("## [1.0.1] - 2026-01-01\n\n## [1.0.0] - 2025-12-01\n\n- 旧\n");
    expect(entries[0]!.version).toBe("1.0.1");
    expect(entries[0]!.body).toBe("");
    expect(entries[0]!.sections).toEqual([]);
  });

  test("CRLF 文本同样能解析", () => {
    const crlf = "## [1.2.0] - 2026-02-02\r\n\r\n### Fixed\r\n\r\n- 修好了\r\n";
    const entries = parseChangelog(crlf);
    expect(entries).toHaveLength(1);
    expect(entries[0]!.sections[0]!.bullets).toEqual(["修好了"]);
  });
});

describe("stripMarkdownInline", () => {
  test("去掉加粗 / 链接 / 行内代码", () => {
    expect(stripMarkdownInline("**标题**：见 [文档](https://x.y) 与 `code`")).toBe(
      "标题：见 文档 与 code",
    );
  });
});

describe("summarizeEntry", () => {
  test("按类别计数（认中英双语小节标题）", () => {
    const entry = parseChangelog(SAMPLE)[0]!;
    const summary = summarizeEntry(entry);
    expect(summary.counts).toEqual([
      { category: "added", count: 2 },
      { category: "fixed", count: 1 },
    ]);
    expect(summary.hint).toContain("更新内容通知");
  });

  test("认不出小节时退回第一条条目文本并截断", () => {
    const long = "很长的说明".repeat(30);
    const entry = parseChangelog(`## [2.0.0]\n\n### 杂项\n\n- ${long}\n`)[0]!;
    const summary = summarizeEntry(entry);
    expect(summary.counts).toEqual([]);
    expect(summary.hint.endsWith("…")).toBe(true);
    expect(summary.hint.length).toBeLessThanOrEqual(60);
  });
});
