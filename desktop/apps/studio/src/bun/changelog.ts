/**
 * 更新说明（CHANGELOG）的运行时读取层：定位文件、按版本区间取条目、给通知算摘要。
 *
 * 文件来源只有一条：**安装包里打进去的 CHANGELOG.md**。不走网络 ——
 * 「刚更新完想知道改了什么」正是最不该依赖网络的时候（更新源在国内网络下
 * 超时是常态，见 updates.ts 的说明）。
 *
 * 路径要同时兼顾两种运行形态（与 `windows-identity.ts` 的 resolveIconPath 同思路）：
 *   - 打包后：主进程被合成 `Resources/bun/index.js`，`import.meta.dir` = `Resources/bun`，
 *     文件由 electrobun.config.ts 的 copy 落到 `bun/CHANGELOG.md`；
 *   - 源码运行：`src/bun` → 仓库根目录 `../../../../CHANGELOG.md`。
 * 漏了 copy 这一步，打包应用会静默变成「该版本未提供更新说明」—— 所以
 * `src/bun/changelog-package.test.ts` 用文本门禁把 copy 表钉死。
 */
import { existsSync, readFileSync } from "fs";
import { join } from "path";

import { parseChangelog, summarizeEntry, type ChangelogEntry, type ChangelogSummary } from "../shared/changelog";
import { compareVersions } from "../shared/version";
import { getBundleVersion } from "./paths";
import { logEvent } from "./app-log";

export type ReleaseNoteEntry = ChangelogEntry;

export type ReleaseNotesResult = {
  /** 当前运行的版本（仅打包环境可得；源码运行是空字符串）。 */
  currentVersion: string;
  entries: ReleaseNoteEntry[];
  /** 是否读到了 CHANGELOG 文件。 */
  available: boolean;
  /** true = 当前版本没有独立段落，返回的是最近几条（前端要显式说明「不是本版本说明」）。 */
  fallback: boolean;
};

/** `since` 兜底时最多回看几条：够让用户看到「最近在做什么」，又不至于淹掉弹窗。 */
const FALLBACK_ENTRIES = 3;
/** 默认最多返回多少条版本段（完整历史页也够用）。 */
const DEFAULT_LIMIT = 20;

/** 候选路径：打包形态优先，其次是源码运行的暂存副本与仓库根。 */
export function changelogSearchPaths(): string[] {
  return [
    join(import.meta.dir, "CHANGELOG.md"),
    // 构建期由 electrobun.config.ts 从仓库根复制过来（dev 下也会生成）。
    join(import.meta.dir, "../../.changelog/CHANGELOG.md"),
    join(import.meta.dir, "../../../../CHANGELOG.md"),
    join(process.cwd(), "../../CHANGELOG.md"),
    join(process.cwd(), "CHANGELOG.md"),
  ];
}

let cachedEntries: ChangelogEntry[] | null = null;
let missingLogged = false;

/** 测试用：丢掉已解析的缓存（改了 CHANGELOG 或换了数据目录时）。 */
export function resetChangelogCache(): void {
  cachedEntries = null;
  missingLogged = false;
}

/** 读取并解析 CHANGELOG；找不到文件返回空数组（并只在首次告警一次）。 */
function loadEntries(): ChangelogEntry[] {
  if (cachedEntries) return cachedEntries;
  for (const path of changelogSearchPaths()) {
    if (!existsSync(path)) continue;
    try {
      cachedEntries = parseChangelog(readFileSync(path, "utf8"));
      return cachedEntries;
    } catch (error) {
      logEvent({
        level: "warn",
        source: "update",
        event: "update.changelog.read_failed",
        message: `读取更新日志失败：${path}`,
        detail: { error: error instanceof Error ? error.message : String(error) },
      });
    }
  }
  if (!missingLogged) {
    missingLogged = true;
    logEvent({
      level: "warn",
      source: "update",
      event: "update.changelog.missing",
      message: "未找到 CHANGELOG.md，更新说明将显示为空",
      detail: { candidates: changelogSearchPaths() },
    });
  }
  cachedEntries = [];
  return cachedEntries;
}

/** 当前运行版本：bundle 的 version.json 读不到（源码运行）时返回空字符串。 */
export function currentAppVersion(): string {
  return getBundleVersion() ?? "";
}

/**
 * 按版本区间挑条目（纯函数，测试直接喂 entries）。
 *
 * `since` = 升级前用户跑着的版本：只返回**比它新**的版本段，
 * 这样「0.2.3 直接升到 0.2.5」也能把 0.2.4 一起看到（跳版本升级不漏看）。
 */
export function selectReleaseNotes(
  entries: ChangelogEntry[],
  opts?: { since?: string; limit?: number },
): { entries: ChangelogEntry[]; fallback: boolean } {
  const limit = Math.max(1, opts?.limit ?? DEFAULT_LIMIT);
  const since = (opts?.since ?? "").trim();

  if (since) {
    const newer = entries.filter((entry) => compareVersions(entry.version, since) > 0);
    if (newer.length > 0) return { entries: newer.slice(0, limit), fallback: false };
    // 当前版本没写进 CHANGELOG（发布时漏了归档）：退回最近几条，
    // 由前端说明「这是最近更新记录，不是本版本说明」——比空白有用，也不撒谎。
    return { entries: entries.slice(0, Math.min(limit, FALLBACK_ENTRIES)), fallback: entries.length > 0 };
  }
  return { entries: entries.slice(0, limit), fallback: false };
}

/** 读取安装包内的更新说明；`since` 为升级前的版本。 */
export function listReleaseNotes(opts?: { since?: string; limit?: number }): ReleaseNotesResult {
  const all = loadEntries();
  const { entries, fallback } = selectReleaseNotes(all, opts);
  return {
    currentVersion: currentAppVersion(),
    entries,
    available: all.length > 0,
    fallback,
  };
}

/** 某个版本的摘要（给通知中心用）；找不到该版本返回 null。 */
export function summarizeReleaseNote(version: string): ChangelogSummary | null {
  const entry = loadEntries().find((item) => compareVersions(item.version, version) === 0);
  return entry ? summarizeEntry(entry) : null;
}

/**
 * 比 `version` 旧的最新版本段。
 *
 * 用途：「确实更新过，但不知道从哪个版本升上来」—— 本功能上线前的最后一批用户
 * 没有 `LAST_RUN_VERSION` 标记，这时用它当 `since`，弹窗就只列当前版本这一段，
 * 而不是把整部历史摊开、也不是什么都不显示。
 */
export function previousReleaseVersion(version: string): string | null {
  let best: string | null = null;
  for (const entry of loadEntries()) {
    if (compareVersions(entry.version, version) >= 0) continue;
    if (!best || compareVersions(entry.version, best) > 0) best = entry.version;
  }
  return best;
}
