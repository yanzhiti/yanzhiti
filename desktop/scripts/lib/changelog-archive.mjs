/**
 * 发布时把 CHANGELOG 顶部的 `[Unreleased]` 归档成本次发布的版本段：
 *
 *   ## [Unreleased]              →      ## [Unreleased]
 *   ### Added / 新增                    (空)
 *   - 某某功能                          ## [0.2.6] - 2026-12-03
 *                                       ### Added / 新增
 *                                       - 某某功能
 *
 * 为什么必须自动化：客户端「更新完点开看改了什么」读的是安装包里 CHANGELOG 中
 * **版本号与当前 bundle 完全匹配**的那一段（见 apps/studio/src/bun/changelog.ts）。
 * 归档靠人工就容易漏 —— 漏了不会报错，只会让所有用户更新完看到一个空弹窗，
 * 而「更新完不知道改了什么」正是这个功能要解决的问题本身。
 *
 * 幂等：该版本段已存在时不动文件（重跑发布、`--force` 重发都安全）。
 * 只做纯文本处理，不引入 markdown 依赖 —— 发布脚本必须能在任何机器上裸跑。
 */

const UNRELEASED_HEADING = /^##\s+\[unreleased\]\s*$/i;
const VERSION_HEADING = /^##\s+\[([^\]]+)\]/;
const ANY_H2 = /^##\s+/;

/** 去掉 `v` 前缀再比较：tag 可能写 `v0.2.6`，CLI 传的是 `0.2.6`。 */
function sameVersion(a, b) {
  return String(a).trim().replace(/^[vV]/, "") === String(b).trim().replace(/^[vV]/, "");
}

/**
 * @param {string} markdown 原始 CHANGELOG 文本（保留 BOM 与行尾风格）
 * @param {{ version: string, date: string }} options date 形如 `2026-12-03`
 * @returns {{ text: string, archived: boolean, reason: "archived" | "no-unreleased" | "already-archived" | "empty" }}
 */
export function archiveUnreleased(markdown, { version, date }) {
  if (!version) throw new Error("archiveUnreleased 需要版本号");
  if (!date) throw new Error("archiveUnreleased 需要发布日期（YYYY-MM-DD）");

  const source = String(markdown ?? "");
  const eol = source.includes("\r\n") ? "\r\n" : "\n";
  const lines = source.split(/\r?\n/);

  const unreleasedIndex = lines.findIndex((line) => UNRELEASED_HEADING.test(line.replace(/\r$/, "")));
  if (unreleasedIndex < 0) {
    return { text: source, archived: false, reason: "no-unreleased" };
  }

  // 已经归档过（重跑发布）：保持原样，别把已发布的段落再搬一次。
  const archivedVersions = lines
    .map((line) => line.match(VERSION_HEADING)?.[1]?.trim())
    .filter((value) => Boolean(value) && !/^unreleased$/i.test(value));
  if (archivedVersions.some((value) => sameVersion(value, version))) {
    return { text: source, archived: false, reason: "already-archived" };
  }

  // 段落正文到下一个二级标题为止。
  let end = lines.length;
  for (let i = unreleasedIndex + 1; i < lines.length; i++) {
    if (ANY_H2.test(lines[i])) {
      end = i;
      break;
    }
  }
  const body = lines.slice(unreleasedIndex + 1, end);
  if (!body.some((line) => line.trim() !== "")) {
    return { text: source, archived: false, reason: "empty" };
  }

  const archivedHeading = `## [${version}] - ${date}`;
  const next = [
    ...lines.slice(0, unreleasedIndex),
    "## [Unreleased]",
    "",
    archivedHeading,
    ...body,
    ...lines.slice(end),
  ];

  return { text: next.join(eol), archived: true, reason: "archived" };
}
