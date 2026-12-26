import { Updater } from "electrobun";
import { getWindowRef } from "./window";
import { refreshMenu } from "./menu";
import { logEvent } from "./app-log";
import {
  discardPreparedUpdate,
  loadPreparedUpdateRecord,
  verifyPreparedUpdatePayload,
} from "./update-verify";
import { getDataDir } from "./paths";
// 版本比较与「更新日志按版本区间取条目」共用同一条规则，别再各写一份。
import { compareVersions } from "../shared/version";

type UpdateStatus =
  | "checking"
  | "downloading"
  | "update-ready"
  | "applying"
  | "no-update"
  | "error";

export interface UpdateInfo {
  status: UpdateStatus;
  currentVersion: string;
  newVersion?: string;
  error?: string;
  /** 下载进度（0-100，hutch 运行时非终值封顶 99）；仅 downloading 状态携带。 */
  progress?: number;
  /** applying 内的细分阶段：preparing=校验/收敛多实例，handoff=移交系统更新器，exit=即将退出。 */
  phase?: "preparing" | "handoff" | "exit";
}

// Update state
export const updateState: UpdateInfo = {
  status: "checking",
  currentVersion: "0.0.0",
};

export const broadcastUpdateStatus = () => {
  getWindowRef().webview.rpc!.send.updateStatus(updateState);
  refreshMenu();
};

// Check for updates
/**
 * 自动更新的「检查 + 下载」总尝试次数：更新源在国内网络下超时是常态而非异常，
 * 单次失败不声张、间隔递增重试；连续 3 次都失败才放弃，且**静默**——
 * 不进 error 状态、不弹横幅（下次启动会再试），只记一条 app log。
 * error 状态只留给用户主动点「立即更新」之后的安装失败（见 initUpdateStatusBridge
 * 与 rpc 的 applyUpdate），那些是用户在等的操作，失败必须可见。
 */
const UPDATE_MAX_ATTEMPTS = 3;
const UPDATE_RETRY_BASE_MS = 3000;

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

export const checkForUpdate = async (opts?: { retryDelayMs?: number }) => {
  const retryDelayMs = opts?.retryDelayMs ?? UPDATE_RETRY_BASE_MS;

  let localVersion = "0.0.0";
  try {
    const localInfo = await Updater.getLocalInfo();
    localVersion = localInfo.version;
  } catch (err: any) {
    // 连本地版本信息都读不到属于极端异常：后台增强不该拿错误打扰用户，同样静默。
    logEvent({
      level: "warn",
      source: "update",
      event: "update.auto.local_info_failed",
      message: `读取本地版本信息失败：${err?.message ?? err}`,
    });
    updateState.status = "no-update";
    updateState.error = undefined;
    broadcastUpdateStatus();
    return;
  }

  updateState.currentVersion = localVersion;
  updateState.status = "checking";
  broadcastUpdateStatus();

  console.log(`Current version: ${localVersion}`);

  let lastError = "";
  for (let attempt = 1; attempt <= UPDATE_MAX_ATTEMPTS; attempt++) {
    try {
      const updateInfo = await Updater.checkForUpdate();

      if (updateInfo.error) {
        lastError = updateInfo.error;
        console.log(
          `Update check error (attempt ${attempt}/${UPDATE_MAX_ATTEMPTS}): ${updateInfo.error}`,
        );
      } else if (updateInfo.updateAvailable) {
        // electrobun Updater 仅按 hash 判断更新，不看版本号高低。
        // 当本地版本 ≥ 远程版本时，即使 hash 不同也不应提示"有更新"（避免降级误报）。
        const remoteVersion = updateInfo.version || "";
        if (remoteVersion && compareVersions(localVersion, remoteVersion) >= 0) {
          console.log(
            `Local ${localVersion} >= remote ${remoteVersion}, skipping downgrade (remote hash: ${updateInfo.hash})`,
          );
          updateState.status = "no-update";
          updateState.error = undefined;
          broadcastUpdateStatus();
          return;
        }

        console.log(`Update available: ${updateInfo.version}`);
        updateState.status = "downloading";
        updateState.newVersion = updateInfo.version;
        broadcastUpdateStatus();

        await Updater.downloadUpdate();

        if (Updater.updateInfo().updateReady) {
          // 下载就绪 ≠ 可以放心退出：SDK 侧只查「文件存在且非空」，限流窗口里
          // 被截断的包也能混过来，helper 会在应用退出后拒绝它（现场证据：
          // validating_payload / InvalidUpdatePath，应用已退出无法兜底）。
          // 退出前先做同样的校验：坏包就地丢弃、记日志、下次检查重新下载。
          const verify = await verifyPreparedPayloadAfterDownload(
            updateInfo.version || "",
            `v${updateInfo.version}`,
          );
          if (!verify.ok) {
            updateState.status = "no-update";
            updateState.progress = undefined;
            updateState.error = undefined;
            broadcastUpdateStatus();
            return;
          }
          console.log("Update downloaded and ready to install");
          updateState.status = "update-ready";
          updateState.progress = undefined;
          updateState.error = undefined;
          broadcastUpdateStatus();
          return;
        }
        lastError = "Download failed";
        console.log(`Update download failed (attempt ${attempt}/${UPDATE_MAX_ATTEMPTS})`);
      } else {
        console.log("No update available");
        updateState.status = "no-update";
        updateState.error = undefined;
        broadcastUpdateStatus();
        return;
      }
    } catch (err: any) {
      lastError = err?.message || String(err);
      console.log(`Update attempt ${attempt}/${UPDATE_MAX_ATTEMPTS} failed: ${lastError}`);
    }

    if (attempt < UPDATE_MAX_ATTEMPTS) {
      await sleep(retryDelayMs * attempt);
    }
  }

  // 3 次均失败：静默放弃（不弹错误横幅），下次启动再试。
  logEvent({
    level: "warn",
    source: "update",
    event: "update.auto.give_up",
    message: `自动更新连续 ${UPDATE_MAX_ATTEMPTS} 次失败，本轮静默跳过（下次启动再试）`,
    detail: { error: lastError, currentVersion: localVersion },
  });
  updateState.status = "no-update";
  updateState.progress = undefined;
  updateState.error = undefined;
  broadcastUpdateStatus();
};

/**
 * 下载就绪后的载荷校验门（修复「坏包让 helper 在应用退出后拒绝、无兜底」）：
 * prepared 记录缺失时跳过（测试替身 / dev 通道本就没有记录），存在则校验 tar——
 * 失败就地丢弃并记 error 日志，返回 false 让 checkForUpdate 保持 no-update。
 */
export async function verifyPreparedPayloadAfterDownload(
  version: string,
  label = "更新包",
): Promise<{ ok: true } | { ok: false; error: string }> {
  // 走 getDataDir（而非 getUserDataDir）：YANZHITI_DATA_DIR 环境变量必须被尊重，
  // 测试隔离与 CLI 直连都依赖它。
  const channelRoot = getDataDir();
  const record = loadPreparedUpdateRecord(channelRoot);
  if (!record.ok) return { ok: true }; // 无记录（测试替身 / dev 通道）：无从校验，放行
  const verify = await verifyPreparedUpdatePayload(channelRoot, record.record);
  if (verify.ok) return { ok: true };
  discardPreparedUpdate(channelRoot);
  logEvent({
    level: "error",
    source: "update",
    event: "update.payload.verify_failed",
    message: `${label}校验失败，已丢弃载荷（下次检查更新将重新下载）：${verify.error}`,
    detail: { version: version || record.record.version, error: verify.error },
  });
  return { ok: false, error: verify.error };
}
/**
 * 把 Updater 内部状态机的「安装阶段 / 失败」翻译成用户能看懂、可操作的提示。 */
function translateUpdateFailure(message: string): string {
  if (/AccessDenied|EACCES|EPERM|sharing violation/i.test(message)) {
    return `更新失败：程序文件被占用（通常是其他 YANZHITI 窗口或安全软件）。请关闭所有 YANZHITI 窗口后重试；若仍失败，重启电脑后再试。`;
  }
  return message;
}

const APPLYING_STATUSES = new Set([
  "applying",
  "extracting",
  "replacing-app",
  "launching-new-version",
]);

/**
 * 订阅 Electrobun Updater 的状态流：
 * - download-progress → 更新 progress 字段广播给前端（横幅显示下载百分比）。
 *   hutch 运行时自身已有 250ms 节流，这里再按项目惯例（下载进度 400ms）压一层，
 *   终值 100（完整落盘后才会发）始终放行。节流基于事件自带的 timestamp（单调），
 *   不依赖本地时钟。
 * - applying / extracting / replacing-app / launching-new-version 中间态 → applying。
 * - error → 失败文案（含下次启动 reconcile 出的「上次更新失败」）。
 * 不订阅的话，用户点完「重启更新」横幅就停在 update-ready，下载期间也毫无反馈。
 */
const UPDATE_PROGRESS_THROTTLE_MS = 400;
let lastProgressPushAt = 0;

export const initUpdateStatusBridge = () => {
  // 重新初始化时一并复位节流状态（生产只调用一次；测试里每个用例各自重置）。
  lastProgressPushAt = 0;
  Updater.onStatusChange((entry) => {
    // 状态流全程落日志（下载进度除外，400ms 节流仍会刷屏）：apply 链路里
    // SDK 内部步骤原来零日志，2026-10-30 的「退出后不再打开」排查全靠磁盘考古。
    if (entry.status !== "download-progress") {
      logEvent({
        level: entry.status === "error" ? "warn" : "info",
        source: "update",
        event: "update.status",
        message: `[Updater] ${entry.status}${entry.message ? `：${entry.message}` : ""}`,
        detail: { status: entry.status, message: entry.message, details: entry.details },
      });
    }
    if (entry.status === "download-progress") {
      const progress = entry.details?.progress;
      if (typeof progress !== "number") return;
      const final = progress >= 100;
      const t = entry.timestamp;
      if (
        !final &&
        t >= lastProgressPushAt &&
        t - lastProgressPushAt < UPDATE_PROGRESS_THROTTLE_MS
      ) {
        return;
      }
      lastProgressPushAt = Math.max(lastProgressPushAt, t);
      updateState.status = "downloading";
      updateState.progress = final ? 100 : Math.max(0, Math.min(99, Math.floor(progress)));
      broadcastUpdateStatus();
      return;
    }
    if (APPLYING_STATUSES.has(entry.status)) {
      // applying 内部再细分阶段（驱动前端遮罩的步骤清单）：SDK 的 applying 是
      // 「准备移交」（拷 helper、注册计划任务），launching-new-version 是
      // 「移交完毕、即将退出」。阶段推进必须再广播，否则遮罩停在第一步。
      const phase: UpdateInfo["phase"] =
        entry.status === "launching-new-version" ? "exit" : "handoff";
      if (updateState.status !== "applying" || updateState.phase !== phase) {
        updateState.status = "applying";
        updateState.progress = undefined;
        updateState.phase = phase;
        broadcastUpdateStatus();
      }
      return;
    }
    if (entry.status === "error") {
      updateState.status = "error";
      updateState.progress = undefined;
      updateState.phase = undefined;
      updateState.error = translateUpdateFailure(entry.message);
      broadcastUpdateStatus();
    }
  });
};
