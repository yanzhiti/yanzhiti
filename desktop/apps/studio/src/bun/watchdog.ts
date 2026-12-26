/**
 * 独立 Watchdog 进程 —— 监督主进程心跳，主进程崩溃时独立存活并记录/告警。
 *
 * 设计要点（对齐 DeepSeek Super-agent 外部 Watchdog + 文档 P2 第 10 条）：
 * - 完全独立进程，主进程崩溃同死时它仍存活，能把崩溃现场落进 app.log
 * - 通过心跳文件 `<dataDir>/watchdog.heartbeat` 监督，不依赖 IPC（IPC 随主进程死）
 * - 二次确认走 control socket ping，避免心跳 stale 误判（磁盘满 / 临时挂起）
 * - 默认只记录 + 通知，不自动重启（自动重启需用户显式开启，避免崩溃循环）
 *
 * 启动方式：主进程 `Bun.spawn([bunExe, watchdogPath], { env: { YANZHITI_DATA_DIR, ... }, detached, stdio: "ignore" }).unref()`
 * 也可 CLI 手动起：`bun apps/studio/src/bun/watchdog.ts`（设 YANZHITI_DATA_DIR）
 */
import { existsSync, readFileSync, unlinkSync, writeFileSync } from "fs";
import { join } from "path";
import { getDataDir } from "./paths";
import { pingControlSocket } from "./control-socket-ping";
import { logEvent } from "./app-log";
import { detachFromConsole, readConsoleHost } from "./console-host";
import { detectStaleThresholdMs } from "./watchdog-stale-threshold-detector";
import { isTickTimeJump } from "./watchdog-time-jump-detector";

const HEARTBEAT_FILE = join(getDataDir(), "watchdog.heartbeat");
const WATCHDOG_STATE_FILE = join(getDataDir(), "watchdog.state");

/** 巡检间隔（ms）。 */
const TICK_INTERVAL_MS = 2_000;
/** 二次确认超时（ms）：ping control socket 的最大等待。 */
const PING_TIMEOUT_MS = 3_000;
/** 连续可疑次数达到此值才判定崩溃（避免单次 GC 暂停误判）。 */
const SUSPECT_THRESHOLD = 3;
/** 单次运行最大巡检次数（0 = 无限）。用于测试。 */
const MAX_TICKS = process.env.WATCHDOG_MAX_TICKS ? parseInt(process.env.WATCHDOG_MAX_TICKS, 10) : 0;
/** 上轮巡检时刻：用于检测巡检间隔跳变（系统睡眠唤醒）。模块内变量即可 ——
 * watchdog 重启后首轮必然判不出跳变（lastTickAt 从 0 开始），无需持久化。 */
let lastTickAt = 0;

type Heartbeat = {
  pid: number;
  ts: number;
  version?: string;
  status: "running" | "shutdown" | "suspended";
};

type WatchdogState = {
  watchdogPid: number;
  startedAt: number;
  lastOkTs: number;
  lastIncidentTs: number | null;
  incidentCount: number;
  suspectStreak: number;
  /** 每轮巡检时的进程 RSS（MB）：进程被外部杀掉后，从 state 文件能看出死前内存水位。 */
  rssMb?: number;
  uptimeMs?: number;
};

function readHeartbeat(): Heartbeat | null {
  try {
    if (!existsSync(HEARTBEAT_FILE)) return null;
    const raw = readFileSync(HEARTBEAT_FILE, "utf8");
    const parsed = JSON.parse(raw) as Heartbeat;
    if (typeof parsed.pid !== "number" || typeof parsed.ts !== "number") return null;
    return parsed;
  } catch {
    return null;
  }
}

/** 判断进程是否存活（跨平台）。 */
function isProcessAlive(pid: number): boolean {
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function readState(): WatchdogState {
  try {
    if (existsSync(WATCHDOG_STATE_FILE)) {
      return JSON.parse(readFileSync(WATCHDOG_STATE_FILE, "utf8")) as WatchdogState;
    }
  } catch {
    // fallthrough
  }
  return {
    watchdogPid: process.pid,
    startedAt: Date.now(),
    lastOkTs: Date.now(),
    lastIncidentTs: null,
    incidentCount: 0,
    suspectStreak: 0,
  };
}

function writeState(state: WatchdogState): void {
  try {
    writeFileSync(WATCHDOG_STATE_FILE, JSON.stringify(state));
  } catch {
    // 状态落盘失败不阻断巡检
  }
}

async function tick(state: WatchdogState): Promise<WatchdogState> {
  // 巡检间隔跳变 = watchdog 自己也被系统挂起过（睡眠/休眠）。唤醒后心跳 stale
  // 的时长 ≈ 睡眠时长，是挂起的自然结果而非主进程假死 —— 跳过本轮判定并清空
  // 可疑计数（真死的话下一轮起 3 次 tick 照常判定，最多晚 ~6s 发现）。
  const now = Date.now();
  const sinceLastTick = lastTickAt > 0 ? now - lastTickAt : 0;
  lastTickAt = now;
  if (isTickTimeJump(sinceLastTick)) {
    state.suspectStreak = 0;
    logEvent({
      level: "info",
      source: "watchdog",
      event: "watchdog.resume_after_time_jump",
      message: `巡检间隔跳变 ${Math.round(sinceLastTick / 1000)}s（系统睡眠唤醒），本轮跳过判定`,
      detail: { sinceLastTickMs: sinceLastTick },
    });
    return state;
  }

  const hb = readHeartbeat();

  // 心跳文件不存在：主进程可能尚未启动或已正常退出（删了心跳）
  if (!hb) {
    state.suspectStreak = 0;
    return state;
  }

  // 主进程已写 shutdown：正常退出，不告警
  if (hb.status === "shutdown") {
    state.suspectStreak = 0;
    return state;
  }

  const age = Date.now() - hb.ts;
  if (age < detectStaleThresholdMs(hb.status)) {
    // 心跳新鲜
    state.suspectStreak = 0;
    state.lastOkTs = Date.now();
    return state;
  }

  // 心跳 stale —— 二次确认
  const alive = isProcessAlive(hb.pid);
  const pingOk = alive ? await pingControlSocket(PING_TIMEOUT_MS) : false;

  if (pingOk) {
    // 心跳 stale 但 ping 通：主进程在跑但心跳写卡了（GC / 磁盘满）—— 降级记日志
    state.suspectStreak = 0;
    logEvent({
      level: "warn",
      source: "watchdog",
      event: "watchdog.heartbeat_stale_but_alive",
      message: `心跳 stale ${age}ms 但 control socket ping 通，疑似 GC 暂停或磁盘满`,
      detail: { pid: hb.pid, age, suspectStreak: state.suspectStreak },
    });
    return state;
  }

  // 真可疑：进程不在 或 ping 不通
  state.suspectStreak += 1;

  if (state.suspectStreak < SUSPECT_THRESHOLD) {
    logEvent({
      level: "warn",
      source: "watchdog",
      event: "watchdog.suspect",
      message: `主进程可疑（连续 ${state.suspectStreak}/${SUSPECT_THRESHOLD}）：pid=${hb.pid} age=${age}ms alive=${alive}`,
      detail: { pid: hb.pid, age, alive, suspectStreak: state.suspectStreak },
    });
    return state;
  }

  // 判定崩溃
  state.incidentCount += 1;
  state.lastIncidentTs = Date.now();
  state.suspectStreak = 0;

  logEvent({
    level: "error",
    source: "watchdog",
    event: "watchdog.main_crashed",
    message: `主进程判定崩溃：pid=${hb.pid} age=${age}ms alive=${alive} pingOk=false`,
    detail: {
      pid: hb.pid,
      age,
      alive,
      incidentCount: state.incidentCount,
      lastOkTs: state.lastOkTs,
      version: hb.version,
    },
  });

  // 清理 stale 心跳，避免反复告警
  try {
    unlinkSync(HEARTBEAT_FILE);
  } catch {
    // 删不掉无所谓，下次 tick 会重新读
  }

  // 自动重启由用户显式开启（WATCHDOG_AUTO_RESTART=1），默认只记录
  if (process.env.WATCHDOG_AUTO_RESTART === "1") {
    logEvent({
      level: "info",
      source: "watchdog",
      event: "watchdog.auto_restart_disabled",
      message: "自动重启未实现（需主进程入口配合），仅记录崩溃",
    });
  }

  return state;
}

async function main(): Promise<void> {
  // 控制台归属 + 双保险脱离：主进程按 `detached: true` 拉起 watchdog，
  // 但若 spawn 选项被平台忽略，watchdog 会继承控制台，控制台宿主消失时
  // 第一个被连坐强杀（历史日志里是主进程退出前 1ms、code=58）。
  const consoleHost = readConsoleHost();
  if (consoleHost) {
    logEvent({
      level: "info",
      source: "watchdog",
      event: "watchdog.console_state",
      message: consoleHost.attached
        ? `watchdog 附着控制台（pids: ${consoleHost.consolePids.join(",")}）`
        : "watchdog 未附着控制台",
      detail: consoleHost,
    });
    if (consoleHost.attached) detachFromConsole();
  }

  logEvent({
    level: "info",
    source: "watchdog",
    event: "watchdog.start",
    message: "独立 Watchdog 进程启动",
    detail: {
      pid: process.pid,
      heartbeatFile: HEARTBEAT_FILE,
      staleThresholdMs: detectStaleThresholdMs("running"),
      tickIntervalMs: TICK_INTERVAL_MS,
      dataDir: getDataDir(),
    },
  });

  let state = readState();
  state.watchdogPid = process.pid;
  state.startedAt = Date.now();
  writeState(state);

  let tickCount = 0;
  // tickRunning 防重叠：pingControlSocket 超时 3s > 巡检间隔 2s，心跳 stale 时
  // 上一轮 tick 还在 ping，下一轮 setInterval 回调就进来了。两轮并发各自基于
  // 同一个 state 快照，后完成者覆盖前者的 suspectStreak 更新，致漏判崩溃。
  let tickRunning = false;
  const interval = setInterval(async () => {
    if (tickRunning) return;
    tickRunning = true;
    try {
      state = await tick(state);
      state.rssMb = Math.round(process.memoryUsage().rss / 1048576);
      state.uptimeMs = Date.now() - state.startedAt;
      writeState(state);
    } catch (err) {
      // 单轮异常不杀定时器（对齐 agent-evolve.ts 的容错约定）
      logEvent({
        level: "error",
        source: "watchdog",
        event: "watchdog.tick_error",
        message: err instanceof Error ? err.message : String(err),
      });
    } finally {
      tickRunning = false;
    }
    tickCount += 1;
    if (MAX_TICKS > 0 && tickCount >= MAX_TICKS) {
      clearInterval(interval);
      logEvent({
        level: "info",
        source: "watchdog",
        event: "watchdog.max_ticks_reached",
        message: `达到最大巡检次数 ${MAX_TICKS}，退出`,
      });
      process.exit(0);
    }
  }, TICK_INTERVAL_MS);

  // 优雅退出
  const stop = (sig: string) => {
    clearInterval(interval);
    logEvent({
      level: "info",
      source: "watchdog",
      event: "watchdog.stop",
      message: `Watchdog 收到 ${sig} 退出`,
      detail: { incidentCount: state.incidentCount, uptimeMs: Date.now() - state.startedAt },
    });
    process.exit(0);
  };
  process.on("SIGTERM", () => stop("SIGTERM"));
  process.on("SIGINT", () => stop("SIGINT"));
  // 进程真正退出时落一条：code 非 0 时能区分「自己 exit(code)」与「被外部强杀」
  // （TerminateProcess 杀掉时本回调不执行，main 侧只会看到 exited_unexpected）。
  process.on("exit", (code) => {
    try {
      logEvent({
        level: code === 0 ? "info" : "warn",
        source: "watchdog",
        event: "watchdog.exit",
        message: `Watchdog 进程退出 code=${code}`,
        detail: {
          code,
          pid: process.pid,
          uptimeMs: Date.now() - state.startedAt,
          incidentCount: state.incidentCount,
          rssMb: Math.round(process.memoryUsage().rss / 1048576),
        },
      });
    } catch {
      // 退出路径上不再抛
    }
  });
  process.on("unhandledRejection", (reason) => {
    logEvent({
      level: "error",
      source: "watchdog",
      event: "watchdog.unhandled_rejection",
      message: reason instanceof Error ? reason.message : String(reason),
    });
  });
  process.on("uncaughtException", (err) => {
    logEvent({
      level: "error",
      source: "watchdog",
      event: "watchdog.uncaught",
      message: err instanceof Error ? err.message : String(err),
      detail: { error: err },
    });
  });
}

void main();
