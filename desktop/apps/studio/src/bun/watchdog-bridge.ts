/**
 * 主进程侧 Watchdog 桥接 —— 写心跳 + 拉起独立 Watchdog 进程 + 优雅停止。
 *
 * 心跳文件 `<dataDir>/watchdog.heartbeat` 是双方契约：
 * - 主进程每 5s 写 { pid, ts, version, status: "running" }
 * - Watchdog 进程每 2s 读，stale 超过 15s 触发二次确认
 * - 主进程正常退出时写 status: "shutdown"，Watchdog 见到就不告警
 *
 * Watchdog 进程通过 `Bun.spawn` detached + unref 拉起，主进程崩溃时它独立存活。
 * Windows 不能 detached + pipe（见 proc.ts:64-71 注释），故 stdio: "ignore"。
 */
import { existsSync, mkdirSync, writeFileSync } from "fs";
import { dirname, join } from "path";
import { getDataDir } from "./paths";
import { logEvent } from "./app-log";
import { spawn } from "./proc";

const HEARTBEAT_FILE = join(getDataDir(), "watchdog.heartbeat");
/** 主进程写心跳间隔（ms）。 */
const HEARTBEAT_INTERVAL_MS = 5_000;
/** Watchdog 进程 spawn 失败后的重试间隔。 */
const RESPAWN_INTERVAL_MS = 10_000;
const RESPAWN_MAX_RETRIES = 3;
/** Watchdog 存活多久后才把连续失败计数清零（ms）。 */
const RESPAWN_STABLE_RESET_MS = 30_000;

type Heartbeat = {
  pid: number;
  ts: number;
  version?: string;
  status: "running" | "shutdown" | "suspended";
};

let heartbeatTimer: ReturnType<typeof setInterval> | null = null;
let watchdogProc: ReturnType<typeof Bun.spawn> | null = null;
let heartbeatStatus: Heartbeat["status"] = "running";
let currentVersion: string | undefined;
let respawnRetryCount = 0;
let stopped = false;
/** 当前 watchdog 子进程的拉起时间：异常退出时用存活时长区分「刚起就挂」与「跑了很久被外部杀掉」。 */
let watchdogSpawnedAt = 0;

function writeHeartbeat(): void {
  try {
    const dir = dirname(HEARTBEAT_FILE);
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true });
    const hb: Heartbeat = {
      pid: process.pid,
      ts: Date.now(),
      version: currentVersion,
      status: heartbeatStatus,
    };
    writeFileSync(HEARTBEAT_FILE, JSON.stringify(hb));
  } catch (err) {
    // 心跳写失败不阻断主进程，但记日志（磁盘满 / 权限问题）
    logEvent({
      level: "warn",
      source: "watchdog",
      event: "watchdog.heartbeat_write_failed",
      message: err instanceof Error ? err.message : String(err),
    });
  }
}

/** 拉起独立 Watchdog 进程。失败重试，最多 RESPAWN_MAX_RETRIES 次。 */
function spawnWatchdog(): void {
  if (stopped) return;
  try {
    // 用当前 Bun 解释器跑 watchdog.ts
    const watchdogPath = join(import.meta.dir, "watchdog.ts");
    if (!existsSync(watchdogPath)) {
      logEvent({
        level: "warn",
        source: "watchdog",
        event: "watchdog.script_missing",
        message: `Watchdog 脚本不存在: ${watchdogPath}（打包 copy 漏了？）`,
      });
      return;
    }

    const env: Record<string, string> = {
      ...process.env,
      YANZHITI_DATA_DIR: getDataDir(),
    };

    watchdogProc = spawn([process.execPath, watchdogPath], {
      env,
      stdin: "ignore",
      stdout: "ignore",
      stderr: "ignore",
      // Windows 也要 detached：不继承父进程的控制台，控制台宿主消失时不会被
      // 连坐强杀（实测旧行为是主进程退出前 1ms，watchdog 先以 code=58 消失）。
      detached: true,
      windowsHide: true,
    });
    watchdogSpawnedAt = Date.now();

    // detached 进程 unref，主进程退出不阻塞
    watchdogProc.unref?.();

    logEvent({
      level: "info",
      source: "watchdog",
      event: "watchdog.spawned",
      message: `独立 Watchdog 进程已拉起 (pid=${watchdogProc.pid})`,
      detail: { watchdogPid: watchdogProc.pid, mainPid: process.pid },
    });

    // 监听 watchdog 进程退出（异常退出则重试）
    void watchdogProc.exited
      .then((code) => {
        if (stopped) return;
        if (code !== 0) {
          logEvent({
            level: "warn",
            source: "watchdog",
            event: "watchdog.exited_unexpected",
            message: `Watchdog 进程异常退出 (code=${code})`,
            detail: {
              code,
              respawnRetryCount,
              uptimeMs: watchdogSpawnedAt ? Date.now() - watchdogSpawnedAt : null,
              mainRssMb: Math.round(process.memoryUsage().rss / 1048576),
              heartbeatStatus,
            },
          });
          scheduleRespawn();
        }
      })
      .catch((e) => {
        logEvent({
          level: "warn",
          source: "watchdog",
          event: "watchdog.exited_rejected",
          message: `Watchdog exited promise rejected：${e instanceof Error ? e.message : String(e)}`,
        });
      });

    // 连续失败计数只在「稳定存活」后清零。之前在 spawn 成功时就清零，
    // 而 spawn 成功 ≠ 能跑起来（缺依赖时 20ms 内 exit 1）—— 计数永远到不了
    // RESPAWN_MAX_RETRIES，实测演变成每 10s 一次、全天数千次的无限重启循环。
    const spawnedProc = watchdogProc;
    setTimeout(() => {
      if (stopped || watchdogProc !== spawnedProc) return;
      respawnRetryCount = 0;
    }, RESPAWN_STABLE_RESET_MS).unref?.();
  } catch (err) {
    logEvent({
      level: "warn",
      source: "watchdog",
      event: "watchdog.spawn_failed",
      message: err instanceof Error ? err.message : String(err),
      detail: { respawnRetryCount },
    });
    scheduleRespawn();
  }
}

function scheduleRespawn(): void {
  if (stopped) return;
  if (respawnRetryCount >= RESPAWN_MAX_RETRIES) {
    logEvent({
      level: "error",
      source: "watchdog",
      event: "watchdog.respawn_exhausted",
      message: `Watchdog 重试 ${RESPAWN_MAX_RETRIES} 次仍失败，放弃（主进程仍运行，仅失去外部监督）`,
    });
    return;
  }
  respawnRetryCount += 1;
  setTimeout(() => spawnWatchdog(), RESPAWN_INTERVAL_MS).unref?.();
}

/** 暂停心跳（用于主进程主动进入长时间不可响应状态，如备份恢复）。 */
export function suspendHeartbeat(): void {
  heartbeatStatus = "suspended";
  writeHeartbeat();
}

/** 恢复心跳。 */
export function resumeHeartbeat(): void {
  heartbeatStatus = "running";
  writeHeartbeat();
}

/** 获取 Watchdog 状态（供 RPC 查询前端展示）。 */
export function getWatchdogStatus(): {
  enabled: boolean;
  mainPid: number;
  watchdogPid: number | null;
  heartbeatStatus: Heartbeat["status"];
  heartbeatFile: string;
} {
  return {
    enabled: watchdogProc !== null && !stopped,
    mainPid: process.pid,
    watchdogPid: watchdogProc?.pid ?? null,
    heartbeatStatus,
    heartbeatFile: HEARTBEAT_FILE,
  };
}

/**
 * 启动 Watchdog 桥接：开始写心跳 + 拉起独立 Watchdog 进程。
 *
 * @param version 应用版本（写入心跳，便于崩溃后日志识别是哪个版本挂了）
 */
export function startWatchdogBridge(version?: string): void {
  if (heartbeatTimer) return; // 已启动
  currentVersion = version;
  stopped = false;

  // 立即写一次心跳，避免 watchdog 起来时心跳还没落地
  writeHeartbeat();

  heartbeatTimer = setInterval(writeHeartbeat, HEARTBEAT_INTERVAL_MS);
  heartbeatTimer.unref?.();

  spawnWatchdog();

  logEvent({
    level: "info",
    source: "watchdog",
    event: "watchdog.bridge_started",
    message: "Watchdog 桥接已启动（心跳 + 独立进程）",
    detail: { mainPid: process.pid, heartbeatIntervalMs: HEARTBEAT_INTERVAL_MS },
  });
}

/** 停止 Watchdog 桥接：写 shutdown 心跳 + 停定时器 + 杀 watchdog 进程。 */
export function stopWatchdogBridge(): void {
  stopped = true;
  // 写 shutdown 心跳，watchdog 见到就不告警
  heartbeatStatus = "shutdown";
  writeHeartbeat();

  if (heartbeatTimer) {
    clearInterval(heartbeatTimer);
    heartbeatTimer = null;
  }

  if (watchdogProc && watchdogProc.pid) {
    try {
      // 优雅退出：先 SIGTERM，让 watchdog 落退出日志
      process.kill(watchdogProc.pid, "SIGTERM");
    } catch {
      // 进程可能已退出
    }
    watchdogProc = null;
  }

  logEvent({
    level: "info",
    source: "watchdog",
    event: "watchdog.bridge_stopped",
    message: "Watchdog 桥接已停止",
  });
}
