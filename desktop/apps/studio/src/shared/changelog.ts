/**
 * CHANGELOG.md 解析（纯函数，主进程与测试共用）。
 *
 * 为什么要有这个模块：用户更新完只看到版本号变了，不知道改了什么。
 * 「更新完弹一条通知、点开看本次更新内容」的前提是**安装包里带着这个版本的说明**，
 * 而说明的唯一事实来源就是仓库根目录的 CHANGELOG.md（发布时由
 * `scripts/lib/changelog-archive.mjs` 把 `[Unreleased]` 归档成 `[版本] - 日期`）。
 *
 * 只认 Keep a Changelog 的两级结构：
 *   ## [0.2.6] - 2026-12-03      ← 版本段
 *   ### Added / 新增             ← 分类
 *   - **标题**：说明             ← 一级条目（缩进的子条目只作为正文保留）
 * 解析只用于「按版本取区间」和「给通知生成一句摘要」，展示一律渲染原始 Markdown ——
 * 把 141KB 的变更记录逐条结构化既没必要，也会丢掉表格 / 代码块。
 */

/** 更新内容的分类（顺序即摘要里的展示顺序）。 */
export type ChangelogCategory = "added" | "fixed" | "changed" | "removed" | "security";

export type ChangelogSection = {
  /** 原始小节标题，如 `Added / 新增`、`Fixed / 修复`、`验证`。 */
  heading: string;
  /** 该小节下的一级条目（已去掉 markdown 修饰的纯文本）。 */
  bullets: string[];
};

export type ChangelogEntry = {
  /** 版本号（已去掉首尾空白；`Unreleased` 段不会出现在结果里）。 */
  version: string;
  /** 发布日期（`YYYY-MM-DD`）；CHANGELOG 里没写就是 null。 */
  date: string | null;
  /** 段落正文：去掉 `## [x]` 标题行之后、下一个版本段之前的原始 Markdown。 */
  body: string;
  sections: ChangelogSection[];
};

export type ChangelogSummary = {
  /** 各类别的条目数（只含非零项，按 category 固定顺序）。 */
  counts: { category: ChangelogCategory; count: number }[];
  /** 认不出分类时的兜底：第一条一级条目的纯文本（已截断）。 */
  hint: string;
};

/** `## [版本]` 或 `## [版本] - 日期`。`## Unreleased` 这类无方括号的写法不收。 */
const VERSION_HEADING_RE = /^##\s+\[([^\]]+)\]\s*(?:[-–—]\s*(.*))?$/;
const SECTION_HEADING_RE = /^###\s+(.+)$/;
/** 一级条目：行首的 `- `（缩进两格以上的是子条目，只留在正文里）。 */
const TOP_BULLET_RE = /^-\s+/;

const CATEGORY_MATCHERS: { category: ChangelogCategory; re: RegExp }[] = [
  { category: "added", re: /(^|\/)\s*(added|新增)/i },
  { category: "fixed", re: /(^|\/)\s*(fixed|修复)/i },
  { category: "changed", re: /(^|\/)\s*(changed|improved|优化|改进|变更)/i },
  { category: "removed", re: /(^|\/)\s*(removed|deprecated|移除|弃用)/i },
  { category: "security", re: /(^|\/)\s*(security|安全)/i },
];

/** 摘要里单条兜底文案的长度上限：通知气泡只有一行，长了会被截成省略号。 */
const HINT_MAX_CHARS = 60;

/** 去掉 markdown 修饰，得到能给通知 / 摘要用的纯文本。 */
export function stripMarkdownInline(text: string): string {
  return text
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/`{1,3}([^`]*)`{1,3}/g, "$1")
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/__([^_]+)__/g, "$1")
    .replace(/~~([^~]+)~~/g, "$1")
    .replace(/\s+/g, " ")
    .trim();
}

function normalizeDate(raw: string | undefined): string | null {
  const text = (raw ?? "").trim();
  if (!text) return null;
  const m = text.match(/^(\d{4}-\d{2}-\d{2})/);
  return m ? m[1]! : text;
}

/**
 * 把整份 CHANGELOG 切成版本段，按文件顺序返回（Keep a Changelog 约定新的在上）。
 *
 * `[Unreleased]` 跳过：那是**还没发布**的内容，装到用户机器上的版本里不存在，
 * 混进来会让「本次更新了什么」变成「将来会有什么」。
 */
export function parseChangelog(markdown: string): ChangelogEntry[] {
  const lines = String(markdown ?? "").split(/\r?\n/);
  const entries: ChangelogEntry[] = [];

  let current: { version: string; date: string | null; lines: string[] } | null = null;

  const flush = () => {
    if (!current) return;
    const bodyLines = current.lines;
    // 去掉尾部空行，头部空行保留一位即可（渲染时不影响，便于断言）。
    while (bodyLines.length > 0 && bodyLines[bodyLines.length - 1]!.trim() === "") bodyLines.pop();
    while (bodyLines.length > 0 && bodyLines[0]!.trim() === "") bodyLines.shift();
    entries.push({
      version: current.version,
      date: current.date,
      body: bodyLines.join("\n"),
      sections: parseSections(bodyLines),
    });
    current = null;
  };

  for (const line of lines) {
    const heading = line.match(VERSION_HEADING_RE);
    if (heading) {
      flush();
      const version = heading[1]!.trim();
      // Unreleased 不参与：它不是安装包里的版本。
      if (/^unreleased$/i.test(version)) continue;
      current = { version, date: normalizeDate(heading[2]), lines: [] };
      continue;
    }
    // 其它 `## ` 标题视为当前版本段的结束边界（防止正文吃到别人的段落里）。
    if (/^##\s+/.test(line)) {
      flush();
      continue;
    }
    if (current) current.lines.push(line);
  }
  flush();

  return entries;
}

/** 按 `###` 小节切开正文，并收集每个小节的一级条目。 */
function parseSections(lines: string[]): ChangelogSection[] {
  const sections: ChangelogSection[] = [];
  let current: ChangelogSection | null = null;

  for (const line of lines) {
    const heading = line.match(SECTION_HEADING_RE);
    if (heading) {
      if (current) sections.push(current);
      current = { heading: heading[1]!.trim(), bullets: [] };
      continue;
    }
    if (!current) continue;
    if (TOP_BULLET_RE.test(line)) {
      const text = stripMarkdownInline(line.replace(TOP_BULLET_RE, ""));
      if (text) current.bullets.push(text);
    }
  }
  if (current) sections.push(current);
  return sections;
}

function categoryOf(heading: string): ChangelogCategory | null {
  for (const matcher of CATEGORY_MATCHERS) {
    if (matcher.re.test(heading)) return matcher.category;
  }
  return null;
}

/**
 * 给通知中心生成一句摘要数据（不含文案语言：中文/英文由调用方决定）。
 *
 * 认得出 `### Added / 新增` 这类小节就按类别计数（"新增 2 · 修复 3"），
 * 认不出就退回第一条条目的纯文本 —— 宁可给一句具体的话，也不要「已更新」这种空话。
 */
export function summarizeEntry(entry: ChangelogEntry): ChangelogSummary {
  const tally = new Map<ChangelogCategory, number>();
  for (const section of entry.sections) {
    const category = categoryOf(section.heading);
    if (!category) continue;
    if (section.bullets.length === 0) continue;
    tally.set(category, (tally.get(category) ?? 0) + section.bullets.length);
  }

  const counts = CATEGORY_MATCHERS.map((m) => m.category)
    .filter((category) => (tally.get(category) ?? 0) > 0)
    .map((category) => ({ category, count: tally.get(category)! }));

  const firstBullet = entry.sections.flatMap((s) => s.bullets)[0] ?? "";
  const hint = firstBullet.length > HINT_MAX_CHARS
    ? `${firstBullet.slice(0, HINT_MAX_CHARS - 1)}…`
    : firstBullet;

  return { counts, hint };
}
