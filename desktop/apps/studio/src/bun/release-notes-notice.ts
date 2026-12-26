/**
 * 「升级后首次启动」的更新说明通知。
 *
 * 背景：以前更新完只会看到版本号变了，不知道改了什么 —— 用户在通知里能看到的
 * 只有「回合跑完 / 需要授权」这类运行期事件。这里把「这次装进来的版本改了什么」
 * 变成一条**通知中心里的未读消息**，点开是弹窗（通知的 action = changelog）。
 *
 * 判定只用一条规则：`LAST_RUN_VERSION`（上次成功启动的版本）与当前 bundle 版本不等
 * 且**当前更新**。由此得到几个必须的边界行为：
 *   - 首次安装：上次版本为空 → 不提示（这不是「更新」）；
 *   - 同版本重启：不提示（每次开机都弹就是骚扰）；
 *   - 降级 / 回滚：不提示（提示「已更新到更旧的版本」毫无意义）；
 *   - 源码运行：没有 version.json，版本为空 → 不提示（开发时不该有这条噪音）。
 *
 * 无论是否提示，版本标记都会落盘：否则同一版本每次启动都会重新判定一次。
 */
import { getSetting, updateSettings } from "./db/settings";
import { currentAppVersion, previousReleaseVersion, summarizeReleaseNote } from "./changelog";
import type { ChangelogSummary } from "../shared/changelog";
import { notify, type NotificationAction } from "./notifications";
import { compareVersions, normalizeVersion } from "../shared/version";
import { resolveUILang } from "../shared/i18n";
import { logEvent } from "./app-log";

type Lang = "zh" | "en";

/** 可注入的依赖：默认走真实的设置表 / 通知中心，测试里换成纯函数。 */
export type AnnounceUpdateNotesDeps = {
  currentVersion?: () => string;
  readLastRunVersion?: () => string;
  writeLastRunVersion?: (version: string) => void;
  /** 这台机器此前是否真的用过本应用（SETUP_COMPLETE），用于区分「全新安装」与「老安装升级」。 */
  hasRunBefore?: () => boolean;
  /** 比当前版本旧的最新版本段，用作「起点未知」时的 since。 */
  previousVersion?: (version: string) => string | null;
  language?: () => Lang;
  summaryFor?: (version: string) => ChangelogSummary | null;
  emit?: (input: {
    kind: "update";
    title: string;
    body: string;
    action: NotificationAction;
  }) => void;
};

export type AnnounceUpdateNotesResult = {
  notified: boolean;
  from?: string;
  to?: string;
};

const CATEGORY_LABELS: Record<string, { zh: string; en: string }> = {
  added: { zh: "新增", en: "added" },
  fixed: { zh: "修复", en: "fixed" },
  changed: { zh: "改进", en: "changed" },
  removed: { zh: "移除", en: "removed" },
  security: { zh: "安全", en: "security" },
};

/** 通知只有一行正文，所以摘要必须是「能被一眼看完的一句话」。 */
function buildBody(lang: Lang, summary: ChangelogSummary | null, version: string): string {
  const counts = (summary?.counts ?? [])
    .map((item) => {
      const label = CATEGORY_LABELS[item.category];
      return label ? { text: lang === "zh" ? `${label.zh} ${item.count}` : `${item.count} ${label.en}` } : null;
    })
    .filter((item): item is { text: string } => item !== null)
    .map((item) => item.text);

  if (counts.length > 0) {
    const joined = counts.join(lang === "zh" ? "、" : " · ");
    return lang === "zh"
      ? `本次更新：${joined}。点击查看详情。`
      : `What's new: ${joined}. Click for details.`;
  }
  const hint = summary?.hint ?? "";
  if (hint) {
    return lang === "zh" ? `本次更新：${hint}` : `What's new: ${hint}`;
  }
  return lang === "zh"
    ? `点击查看 v${version} 的更新内容。`
    : `Click to see what changed in v${version}.`;
}

/**
 * 判定并推送「本次更新了什么」。返回是否真的推送了，便于日志与测试断言。
 *
 * 注意调用时机：必须在设置表可用（设备库迁移完成）之后，且**早于**用户在意的
 * 任何操作 —— 它只做一次内存里的事情，不需要等 webview。
 */
export function announceUpdateNotes(deps: AnnounceUpdateNotesDeps = {}): AnnounceUpdateNotesResult {
  const readCurrent = deps.currentVersion ?? currentAppVersion;
  const readLast = deps.readLastRunVersion ?? (() => getSetting("LAST_RUN_VERSION"));
  const writeLast = deps.writeLastRunVersion ?? ((version: string) => updateSettings({ LAST_RUN_VERSION: version }));
  const language = deps.language ?? (() => resolveUILang(getSetting("UI_LANG")));
  const summaryFor = deps.summaryFor ?? summarizeReleaseNote;
  const emit = deps.emit ?? ((input) => notify(input));

  const current = normalizeVersion(readCurrent());
  const last = normalizeVersion(readLast());

  // 源码运行 / 版本未知：没有「上一个版本」的概念，不提示。
  if (!current || current === "0.0.0") return { notified: false };

  if (last === current) return { notified: false };

  // 先落盘再判断是否提示：写入失败也不能阻断启动（通知只是锦上添花）。
  try {
    writeLast(current);
  } catch (error) {
    logEvent({
      level: "warn",
      source: "update",
      event: "update.last_run_version.write_failed",
      message: "记录上次运行版本失败，下次启动可能重复提示更新内容",
      detail: { current, error: error instanceof Error ? error.message : String(error) },
    });
  }

  // 决定「从哪个版本看起」（since）：
  //   - 有上次版本 → 就是它（跳版本升级会把中间版本一起列出）；
  //   - 没有记录（本功能上线前的老安装）→ 用上一版当起点，只列当前这一段；
  //   - 降级 / 回滚 → 不提示。
  let since: string | undefined;
  if (last) {
    if (compareVersions(current, last) <= 0) return { notified: false };
    since = last;
  } else {
    /**
     * 「没记录」不等于「刚安装」：本功能上线那一次发布，所有老用户的
     * LAST_RUN_VERSION 都是空的 —— 按首次安装处理的话，这批人升级到这个版本
     * 依然什么都看不到（正是这个功能要解决的问题）。用「设置向导走完过没有」
     * 区分：走完过 = 老安装，只是起点未知。
     */
    const runBefore = (deps.hasRunBefore ?? (() => getSetting("SETUP_COMPLETE") === "1"))();
    if (!runBefore) return { notified: false };
    since = (deps.previousVersion ?? previousReleaseVersion)(current) ?? undefined;
  }

  const lang = language();
  const title = lang === "zh" ? `已更新到 v${current}` : `Updated to v${current}`;
  const summary = summaryFor(current);
  const body = buildBody(lang, summary, current);
  const action: NotificationAction = { type: "changelog", ...(since ? { since } : {}), version: current };

  try {
    emit({ kind: "update", title, body, action });
  } catch (error) {
    logEvent({
      level: "warn",
      source: "update",
      event: "update.notes.notify_failed",
      message: "推送更新内容通知失败",
      detail: { from: last || null, to: current, error: error instanceof Error ? error.message : String(error) },
    });
    return { notified: false, ...(last ? { from: last } : {}), to: current };
  }

  logEvent({
    level: "info",
    source: "update",
    event: "update.notes.announced",
    message: last
      ? `已更新到 v${current}（v${last} → v${current}），通知中心已推送本次更新内容`
      : `已更新到 v${current}（起点未知，按 ${since ? `v${since}` : "最近记录"} 展示），通知中心已推送本次更新内容`,
    detail: { from: last || null, to: current, since: since ?? null, summary },
  });
  return { notified: true, ...(last ? { from: last } : {}), to: current };
}
