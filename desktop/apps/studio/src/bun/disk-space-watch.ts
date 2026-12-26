/**
 * 磁盘空间巡检 + 低空间提醒（白泽气泡 + 通知中心）。
 *
 * 背景（2026-11 客户现场）：磁盘写满后全是**写失败才被动发现**——数据库
 * 写失败（database or disk is full / usage.record.failed）、git 快照失败、
 * 更新失败。巡检把发现提到前面：剩余空间低于阈值时白泽开口 + 通知中心
 * 各提醒一次。
 *
 * 防刷屏（状态机，不是每次都喊）：
 * - 只在**等级升级**时提醒（normal→warn / →critical），同级重复巡检静默；
 * - 恢复到 normal 只记日志，不出声——用户已经清完了，再喊就是噪音；
 * - 通知中心本身还有未读同内容去重（notifications.ts）兜底。
 *
 * 提醒通道：宠物/岛气泡（audioB64=null 纯气泡，不烧 TTS）+ 应用内通知中心。
 * 气泡不可达（岛/宠物窗都没开）时通知中心兜底，两路都丢也只是丢一次提醒，
 * 下一轮巡检不会重复喊（状态已变更）。
 *
 * 巡检位置：getUserDataDir()（模型 / 数据库 / 日志都落在它所在盘），那只盘
 * 写满才是应用的实际风险；工作区在别的盘属于用户自己的项目管理问题。
 */
import { statfsSync } from "fs";

import { logEvent } from "./app-log";
import { notify } from "./notifications";
import { petSpeakStatusNotice } from "./pet-speech";
import { getUserDataDir } from "./paths";
import { diskLevel, shouldAnnounce, type DiskLevel } from "./disk-space-level";

export {
  DISK_CRITICAL_FREE_BYTES,
  DISK_WARN_FREE_BYTES,
  diskLevel,
  shouldAnnounce,
} from "./disk-space-level";
export type { DiskLevel } from "./disk-space-level";

const ANNOUNCEMENTS: Record<
  Exclude<DiskLevel, "normal">,
  { title: string; body: string; pet: string }
> = {
  warn: {
    title: "磁盘空间不足",
    body: `数据盘剩余空间不到 2GB：模型下载、应用更新、聊天文件转存可能失败，建议清理后再下载大文件。`,
    pet: "磁盘快满啦，剩不到 2GB 了——下载模型或更新可能会失败，记得清理一下哦。",
  },
  critical: {
    title: "磁盘空间严重不足",
    body: `数据盘剩余空间不到 500MB：数据库与日志随时可能写入失败（聊天记录、用量统计会丢）。请立即清理磁盘。`,
    pet: "磁盘只剩不到 500MB 了！再不清理数据库就要写不进去啦，快清理一下吧！",
  },
};

// ── 巡检状态机 ──────────────────────────────────────────────────────

let timer: ReturnType<typeof setInterval> | null = null;
let lastLevel: DiskLevel | null = null;

function readFreeBytes(): number | null {
  try {
    const fs = statfsSync(getUserDataDir());
    return fs.bavail * fs.bsize;
  } catch {
    // statfs 不可用（老内核 / 权限）：判不了就不提醒，宁缺毋滥。
    return null;
  }
}

/**
 * 一次提醒：白泽气泡 + 通知中心 + 统一日志。两处调用点共用，避免
 * "首轮已经满了"和"巡检升级到 critical"喊法不一致。
 */
function announce(
  severity: Exclude<DiskLevel, "normal">,
  freeBytes: number,
  prev: DiskLevel | null,
): void {
  const copy = ANNOUNCEMENTS[severity];
  const spoken = petSpeakStatusNotice(copy.pet);
  notify({
    kind: severity === "critical" ? "error" : "info",
    title: copy.title,
    body: copy.body,
  });
  logEvent({
    level: severity === "critical" ? "error" : "warn",
    source: "app",
    event: `disk.space.${severity}`,
    message: `${copy.title}：剩余 ${(freeBytes / 1024 / 1024 / 1024).toFixed(2)}GB`,
    detail: { freeBytes, prevLevel: prev, petSpoke: spoken },
  });
}

/** 巡检一次。可独立调用（测试 / 手动触发）。 */
export function checkDiskSpace(): void {
  const free = readFreeBytes();
  if (free == null) return;
  const level = diskLevel(free);
  const prev = lastLevel;
  lastLevel = level;
  if (prev === null) {
    // 首轮只记录基准：warn 等级启动时弹窗打扰远比晚 5 分钟知道要糟。
    // 但 critical 例外 —— 客户现场就是"启动即满"，再等 5 分钟只会让用户
    // 在"显示运行中但任务推不动"的状态里多卡 5 分钟，必须立刻喊。
    logEvent({
      level: level === "normal" ? "info" : "warn",
      source: "app",
      event: "disk.space.baseline",
      message: `数据盘剩余 ${(free / 1024 / 1024 / 1024).toFixed(1)}GB（${level}）`,
      detail: { freeBytes: free, level },
    });
    if (level === "critical") announce("critical", free, prev);
    return;
  }
  if (!shouldAnnounce(prev, level)) {
    if (level === "normal" && prev !== "normal") {
      logEvent({
        level: "info",
        source: "app",
        event: "disk.space.recovered",
        message: "数据盘空间已恢复",
        detail: { freeBytes: free },
      });
    }
    return;
  }

  const severity = level as Exclude<DiskLevel, "normal">;
  announce(severity, free, prev);
}

/** 默认巡检间隔：5 分钟。 */
const DEFAULT_CHECK_INTERVAL_MS = 5 * 60_000;

export function startDiskSpaceWatch(intervalMs = DEFAULT_CHECK_INTERVAL_MS): void {
  if (timer) return;
  checkDiskSpace();
  timer = setInterval(() => {
    try {
      checkDiskSpace();
    } catch {
      // 巡检异常不杀定时器（与进化巡检同一规矩）。
    }
  }, intervalMs);
  (timer as unknown as { unref?: () => void }).unref?.();
  logEvent({
    level: "info",
    source: "app",
    event: "disk.space.watch_started",
    message: `磁盘空间巡检已启动（间隔 ${Math.round(intervalMs / 1000)} 秒，警告 2GB / 严重 500MB）`,
  });
}

export function stopDiskSpaceWatch(): void {
  if (!timer) return;
  clearInterval(timer);
  timer = null;
}

/** 测试用：重置内存态。 */
export function resetDiskSpaceWatch(): void {
  stopDiskSpaceWatch();
  lastLevel = null;
}
