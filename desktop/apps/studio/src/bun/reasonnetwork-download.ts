/**
 * Reason Network CLI 的按需下载 / 校验 / 解包 / 许可随附。
 *
 * 与 Craft Anything 下载器的三处实质差别：
 * 1. **逐资产校验**：官方没有 SHA256SUMS.txt，每个资产配一个 `<name>.sha256`；
 * 2. **归档里只有一个 exe**：LICENSE-MIT / LICENSE-APACHE / NOTICE 必须从仓库单独下载
 *    并放进托管目录，否则 MIT/Apache-2.0 的再分发条件不满足；
 * 3. **装完要关自更新**：ensureReasonNetworkState() 写 auto_update=false，
 *    否则二进制会自行替换、破坏版本锁定与此处的 SHA256 校验链。
 *
 * 其它（多源回退、无进度看门狗、断点续传、400ms 节流、旧文件移入 .trash 留底）
 * 与 craftanything-download.ts 同构。所有失败路径都落 logEvent。
 */

import { createHash } from "crypto";
import {
  copyFileSync,
  existsSync,
  mkdirSync,
  readdirSync,
  renameSync,
  statSync,
  writeFileSync,
} from "fs";
import path from "path";
import { spawnSync } from "child_process";

import {
  REASON_NETWORK_CLI_NAME,
  REASON_NETWORK_DOWNLOAD_DIR,
  REASON_NETWORK_EMIT_THROTTLE_MS,
  REASON_NETWORK_INSTALL_DIR,
  REASON_NETWORK_LICENSE_FILES,
  REASON_NETWORK_NO_PROGRESS_TIMEOUT_MS,
  REASON_NETWORK_TAG,
  REASON_NETWORK_VERSION,
  parseReasonNetworkSha,
  reasonNetworkAsset,
  reasonNetworkAssetUrls,
  reasonNetworkLicenseUrls,
  type ReasonNetworkDownloadState,
} from "../shared/reasonnetwork";
import { getDataDir } from "./paths";
import { downloadWithResume } from "./downloader";
import { logEvent } from "./app-log";
import { ensureReasonNetworkState } from "./reasonnetwork-install";
import { extractArchive } from "./extract-archive";

let state: ReasonNetworkDownloadState = {
  phase: "idle",
  received: 0,
  total: null,
  percent: null,
  speed: 0,
};
let abort: AbortController | null = null;
let session = 0;
const listeners = new Set<(s: ReasonNetworkDownloadState) => void>();
let lastEmit = 0;

function emit(force = false) {
  const now = Date.now();
  if (!force && now - lastEmit < REASON_NETWORK_EMIT_THROTTLE_MS) return;
  lastEmit = now;
  const snapshot = { ...state };
  for (const fn of listeners) {
    try {
      fn(snapshot);
    } catch {
      /* 单个监听器炸了不影响其它 */
    }
  }
}

function patchState(patch: Partial<ReasonNetworkDownloadState>, force = true) {
  state = { ...state, ...patch };
  emit(force);
}

export function getReasonNetworkDownloadState(): ReasonNetworkDownloadState {
  return { ...state };
}

export function onReasonNetworkDownloadChanged(
  fn: (s: ReasonNetworkDownloadState) => void,
): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function logFailure(event: string, message: string, detail?: Record<string, unknown>) {
  logEvent({ level: "error", source: "app", event, message, detail });
}

/** 流式 sha256（资产 8–10 MB，仍按大文件处理，避免一次吃进内存）。 */
export async function reasonNetworkSha256File(filePath: string): Promise<string> {
  const hash = createHash("sha256");
  const stream = Bun.file(filePath).stream();
  for await (const chunk of stream) hash.update(chunk);
  return hash.digest("hex");
}

/** 带无进度看门狗的单源下载；换源前必须掐掉旧内核，避免并发写同一份 dest。 */
export async function attemptReasonNetworkDownload(
  url: string,
  dest: string,
  opts: {
    signal: AbortSignal;
    noProgressMs?: number;
    onProgress?: (p: { received: number; total: number | null; percent: number | null }) => void;
  },
): Promise<{ path: string; size: number }> {
  const noProgressMs = opts.noProgressMs ?? REASON_NETWORK_NO_PROGRESS_TIMEOUT_MS;
  let watchdog: ReturnType<typeof setTimeout> | null = null;
  const ac = new AbortController();
  const forwardAbort = () => ac.abort();
  if (opts.signal.aborted) ac.abort();
  else opts.signal.addEventListener("abort", forwardAbort, { once: true });

  return new Promise<{ path: string; size: number }>((resolve, reject) => {
    const arm = () => {
      if (watchdog) clearTimeout(watchdog);
      watchdog = setTimeout(() => {
        ac.abort();
        reject(new Error(`${Math.round(noProgressMs / 1000)} 秒无任何下载进度`));
      }, noProgressMs);
    };
    arm();
    downloadWithResume(url, dest, {
      signal: ac.signal,
      idleTimeoutMs: 20_000,
      partAttempts: 2,
      rounds: 1,
      onProgress: (p) => {
        arm();
        opts.onProgress?.({ received: p.received, total: p.total, percent: p.percent });
      },
    }).then(resolve, reject);
  }).finally(() => {
    if (watchdog) clearTimeout(watchdog);
    opts.signal.removeEventListener("abort", forwardAbort);
  });
}

/** 多源下载小文本文件（校验文件 / 许可声明），带内容形状校验，防代理返回错误页。 */
export async function fetchReasonNetworkSmallText(
  urls: string[],
  signal: AbortSignal,
  validate: (text: string) => boolean,
): Promise<string> {
  let lastError: unknown = null;
  for (const url of urls) {
    try {
      const res = await fetch(url, {
        signal: AbortSignal.any([signal, AbortSignal.timeout(20_000)]),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const text = await res.text();
      if (!validate(text)) throw new Error("内容形状不符合预期");
      return text;
    } catch (e) {
      lastError = e;
      logEvent({
        level: "warn",
        source: "app",
        event: "reasonNetwork.download",
        message: `小文件下载源失败，尝试下一个：${url}`,
        detail: { error: e instanceof Error ? e.message : String(e) },
      });
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError));
}

function findInTree(root: string, fileName: string): string | null {
  const direct = path.join(root, fileName);
  if (existsSync(direct)) return direct;
  const stack = [root];
  while (stack.length) {
    const dir = stack.pop()!;
    let entries: string[] = [];
    try {
      entries = readdirSync(dir);
    } catch {
      continue;
    }
    for (const entry of entries) {
      const full = path.join(dir, entry);
      let st;
      try {
        st = statSync(full);
      } catch {
        continue;
      }
      if (st.isDirectory()) stack.push(full);
      else if (entry === fileName) return full;
    }
  }
  return null;
}

/**
 * 把 CLI 与许可文件落到托管目录。
 * licenseDir 是单独下载的 LICENSE/NOTICE 所在目录（归档里没有这些文件）。
 */
export function stageReasonNetworkInstall(
  extractDir: string,
  installDir: string,
  licenseDir: string,
): { cliPath: string; licensesPresent: boolean } {
  const cli = findInTree(extractDir, REASON_NETWORK_CLI_NAME);
  if (!cli) throw new Error(`解包产物里找不到 ${REASON_NETWORK_CLI_NAME}`);

  mkdirSync(installDir, { recursive: true });
  const cliDest = path.join(installDir, REASON_NETWORK_CLI_NAME);
  if (existsSync(cliDest)) {
    const trashDir = path.join(
      path.dirname(installDir),
      ".trash",
      new Date().toISOString().slice(0, 10),
    );
    mkdirSync(trashDir, { recursive: true });
    const backup = path.join(trashDir, `${REASON_NETWORK_CLI_NAME}.${Date.now()}`);
    try {
      renameSync(cliDest, backup);
    } catch (e) {
      throw new Error(
        `旧 CLI 正在使用或无法备份，请先关闭 Reason Network 会话再升级：${String(e)}`,
        { cause: e },
      );
    }
  }
  const tmp = `${cliDest}.tmp`;
  copyFileSync(cli, tmp);
  renameSync(tmp, cliDest);
  if (process.platform !== "win32") {
    try {
      spawnSync("chmod", ["+x", cliDest], { timeout: 5_000 });
    } catch {
      /* 非 POSIX 环境忽略 */
    }
  }

  let licensesPresent = true;
  for (const name of REASON_NETWORK_LICENSE_FILES) {
    const src = path.join(licenseDir, name);
    if (existsSync(src)) {
      try {
        copyFileSync(src, path.join(installDir, name));
      } catch {
        licensesPresent = false;
      }
    } else {
      licensesPresent = false;
    }
  }
  return { cliPath: cliDest, licensesPresent };
}

function licenseValidator(file: string): (text: string) => boolean {
  if (file === "LICENSE-MIT") return (t) => t.includes("MIT License") && t.includes("Copyright");
  if (file === "LICENSE-APACHE") return (t) => t.includes("Apache License") && t.length > 5000;
  return (t) => t.includes("Reason Network") || t.includes("Reason Machines");
}

/** 启动下载 → 校验 → 许可 → 解包 → 安装（同屏只跑一个），错误落在 state.error。 */
export function startReasonNetworkDownload(): { ok: boolean; error?: string } {
  if (["downloading", "verifying", "extracting"].includes(state.phase)) {
    return { ok: false, error: "已有下载进行中" };
  }
  const asset = reasonNetworkAsset();
  if (!asset) return { ok: false, error: `不支持的平台/架构：${process.platform}/${process.arch}` };

  const downloadDir = getDataDir(REASON_NETWORK_DOWNLOAD_DIR);
  mkdirSync(downloadDir, { recursive: true });
  const dest = path.join(downloadDir, asset.name);
  const extractDir = path.join(downloadDir, `extract-${REASON_NETWORK_VERSION}`);
  const licenseDir = path.join(downloadDir, "licenses");
  const installDir = getDataDir(REASON_NETWORK_INSTALL_DIR);

  abort = new AbortController();
  session++;
  patchState({
    phase: "downloading",
    received: 0,
    total: null,
    percent: null,
    speed: 0,
    fileName: asset.name,
    error: undefined,
  });

  void (async () => {
    const mySession = session;
    const stale = () => mySession !== session;
    let lastReceived = 0;
    let lastAt = Date.now();
    let lastError: unknown = null;

    logEvent({
      level: "info",
      source: "app",
      event: "reasonNetwork.download",
      message: `开始下载 Reason Network CLI（${asset.name}）`,
      detail: { asset: asset.name, dest, tag: REASON_NETWORK_TAG },
    });

    const urls = reasonNetworkAssetUrls(asset.name);
    let downloaded = false;
    for (const [index, url] of urls.entries()) {
      logEvent({
        level: "info",
        source: "app",
        event: "reasonNetwork.download",
        message: `尝试下载源 ${index + 1}/${urls.length}`,
        detail: { url },
      });
      try {
        await attemptReasonNetworkDownload(url, dest, {
          signal: abort!.signal,
          onProgress: ({ received, total, percent }) => {
            const now = Date.now();
            const dt = (now - lastAt) / 1000;
            if (dt > 0.2) {
              patchState(
                {
                  received,
                  total,
                  percent,
                  speed: Math.max(0, Math.round((received - lastReceived) / dt)),
                },
                false,
              );
              lastReceived = received;
              lastAt = now;
              emit();
            }
          },
        });
        downloaded = true;
        break;
      } catch (e) {
        if (stale()) return;
        if (abort?.signal.aborted) {
          patchState({ phase: "idle", received: 0, total: null, percent: null, speed: 0 });
          logEvent({
            level: "info",
            source: "app",
            event: "reasonNetwork.download",
            message: "Reason Network 下载已取消",
          });
          return;
        }
        lastError = e;
        logEvent({
          level: "warn",
          source: "app",
          event: "reasonNetwork.download",
          message: `下载源失败，尝试下一个：${url}`,
          detail: { error: e instanceof Error ? e.message : String(e) },
        });
      }
    }
    if (!downloaded) {
      const msg = lastError instanceof Error ? lastError.message : String(lastError);
      patchState({ phase: "failed", error: msg });
      logFailure("reasonNetwork.download", "Reason Network 下载失败（全部下载源）", { error: msg });
      return;
    }

    // ---- 逐资产 .sha256 校验（不通过绝不解包） ----
    patchState({ phase: "verifying", percent: 100 });
    try {
      const shaText = await fetchReasonNetworkSmallText(
        reasonNetworkAssetUrls(asset.shaName),
        abort!.signal,
        (t) => Boolean(parseReasonNetworkSha(t)),
      );
      const expected = parseReasonNetworkSha(shaText);
      if (!expected) throw new Error(`${asset.shaName} 里没有合法的 SHA256`);
      const actual = await reasonNetworkSha256File(dest);
      if (actual.toLowerCase() !== expected) {
        throw new Error(`SHA256 不匹配：期望 ${expected}，实际 ${actual}`);
      }
      logEvent({
        level: "info",
        source: "app",
        event: "reasonNetwork.verify",
        message: "Reason Network 资产 SHA256 校验通过",
        detail: { asset: asset.name, sha256: actual },
      });
    } catch (e) {
      if (stale()) return;
      const msg = e instanceof Error ? e.message : String(e);
      patchState({ phase: "failed", error: msg });
      logFailure("reasonNetwork.verify", "Reason Network 校验失败，已阻止解包", {
        error: msg,
        dest,
      });
      return;
    }

    // ---- 单独下载许可文件（归档内不含） ----
    mkdirSync(licenseDir, { recursive: true });
    let licensesDownloaded = true;
    for (const file of REASON_NETWORK_LICENSE_FILES) {
      try {
        const text = await fetchReasonNetworkSmallText(
          reasonNetworkLicenseUrls(file),
          abort!.signal,
          licenseValidator(file),
        );
        writeFileSync(path.join(licenseDir, file), text, "utf8");
      } catch (e) {
        licensesDownloaded = false;
        logEvent({
          level: "warn",
          source: "app",
          event: "reasonNetwork.license",
          message: `许可文件下载失败：${file}（再分发前必须补齐）`,
          detail: { error: e instanceof Error ? e.message : String(e) },
        });
      }
    }

    // ---- 解包 + 安装 ----
    patchState({ phase: "extracting" });
    try {
      if (existsSync(extractDir)) {
        const trashDir = path.join(downloadDir, ".trash", new Date().toISOString().slice(0, 10));
        mkdirSync(trashDir, { recursive: true });
        renameSync(
          extractDir,
          path.join(trashDir, `extract-${REASON_NETWORK_VERSION}-${Date.now()}`),
        );
      }
      extractArchive(dest, extractDir, asset.kind);
      if (stale()) return;
      const staged = stageReasonNetworkInstall(extractDir, installDir, licenseDir);
      const stateInfo = ensureReasonNetworkState();
      logEvent({
        level: "info",
        source: "app",
        event: "reasonNetwork.install",
        message: "Reason Network CLI 已安装到托管目录",
        detail: {
          cliPath: staged.cliPath,
          licensesPresent: staged.licensesPresent,
          updatesOff: stateInfo.updatesOff,
          version: REASON_NETWORK_VERSION,
        },
      });
      if (!staged.licensesPresent || !licensesDownloaded) {
        logEvent({
          level: "warn",
          source: "app",
          event: "reasonNetwork.install",
          message: "部分许可文件未随附，再分发前必须补齐 LICENSE-MIT / LICENSE-APACHE / NOTICE",
          detail: { asset: asset.name },
        });
      }
      patchState({ phase: "completed", error: undefined });
    } catch (e) {
      if (stale()) return;
      const msg = e instanceof Error ? e.message : String(e);
      patchState({ phase: "failed", error: msg });
      logFailure("reasonNetwork.install", "Reason Network 解包/安装失败", { error: msg, dest });
    }
  })();

  return { ok: true };
}

export function cancelReasonNetworkDownload(): boolean {
  if (!["downloading", "verifying"].includes(state.phase) || !abort) return false;
  const mySession = session;
  abort.abort();
  setTimeout(() => {
    if (!["downloading", "verifying"].includes(state.phase)) return;
    if (mySession !== session) return;
    patchState({ phase: "idle", received: 0, total: null, percent: null, speed: 0 });
  }, 3_000);
  return true;
}

/** 测试钩子：重置进程内状态。 */
export function resetReasonNetworkDownloadForTests() {
  state = { phase: "idle", received: 0, total: null, percent: null, speed: 0 };
  abort = null;
  session++;
  listeners.clear();
  lastEmit = 0;
}
