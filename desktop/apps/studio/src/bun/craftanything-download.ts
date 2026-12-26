/**
 * Craft Anything CLI 的按需下载 / 校验 / 解包。
 *
 * 与 solidcraft-download.ts 同构（多源 + 无进度看门狗 + 断点续传 + 400ms 节流），
 * 但有三点不同：
 * 1. 跨平台资产（win zip / macos CLI zip / linux tar.gz），不是 Windows-only MSI；
 * 2. 下载后强制用官方 SHA256SUMS.txt 校验，不匹配绝不解包（供应链边界）；
 * 3. 解包后必须保留 LICENSE-MIT / LICENSE-APACHE / NOTICE / OFL-*.txt ——
 *    MIT / Apache-2.0 与字体 OFL 都要求随再分发保留声明（docs/licences.md）。
 *
 * 所有失败路径都落 logEvent（AGENTS.md：没有 logEvent 的失败路径是 bug）。
 * 下载走 downloadWithResume → 全局 fetch（被 bun/proxy.ts patch），自动遵循用户代理设置。
 */

import { createHash } from "crypto";
import { existsSync, mkdirSync, readdirSync, statSync, copyFileSync, renameSync } from "fs";
import path from "path";
import { spawnSync } from "child_process";

import {
  CRAFT_ANYTHING_CLI_NAME,
  CRAFT_ANYTHING_DOWNLOAD_DIR,
  CRAFT_ANYTHING_EMIT_THROTTLE_MS,
  CRAFT_ANYTHING_INSTALL_DIR,
  CRAFT_ANYTHING_NO_PROGRESS_TIMEOUT_MS,
  CRAFT_ANYTHING_REPO,
  CRAFT_ANYTHING_TAG,
  CRAFT_ANYTHING_VERSION,
  craftAnythingAsset,
  craftAnythingAssetUrls,
  craftAnythingSumsUrls,
  parseSha256Sums,
  type CraftAnythingDownloadState,
} from "../shared/craftanything";
import { getDataDir } from "./paths";
import { downloadWithResume } from "./downloader";
import { logEvent } from "./app-log";
import { extractArchive } from "./extract-archive";

/** 再分发必须随附的许可文件（缺失即判定安装不完整）。 */
const REQUIRED_LICENSE_FILES = ["LICENSE-MIT", "LICENSE-APACHE", "NOTICE"];

let state: CraftAnythingDownloadState = {
  phase: "idle",
  received: 0,
  total: null,
  percent: null,
  speed: 0,
};
let abort: AbortController | null = null;
let session = 0;
const listeners = new Set<(s: CraftAnythingDownloadState) => void>();
let lastEmit = 0;

function emit(force = false) {
  const now = Date.now();
  if (!force && now - lastEmit < CRAFT_ANYTHING_EMIT_THROTTLE_MS) return;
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

function patchState(patch: Partial<CraftAnythingDownloadState>, force = true) {
  state = { ...state, ...patch };
  emit(force);
}

export function getCraftAnythingDownloadState(): CraftAnythingDownloadState {
  return { ...state };
}

export function onCraftAnythingDownloadChanged(
  fn: (s: CraftAnythingDownloadState) => void,
): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function logFailure(event: string, message: string, detail?: Record<string, unknown>) {
  logEvent({ level: "error", source: "app", event, message, detail });
}

/** 全量 sha256（文件 26–69 MB，流式读避免一次吃进内存）。 */
export async function sha256File(filePath: string): Promise<string> {
  const hash = createHash("sha256");
  const stream = Bun.file(filePath).stream();
  for await (const chunk of stream) hash.update(chunk);
  return hash.digest("hex");
}

/**
 * 带无进度看门狗的单源下载。看门狗超时必须掐掉本次下载内核，
 * 否则换源后旧内核仍并发写同一份 dest（solidcraft-download.ts 的教训）。
 */
export async function attemptCraftAnythingDownload(
  url: string,
  dest: string,
  opts: {
    signal: AbortSignal;
    noProgressMs?: number;
    onProgress?: (p: { received: number; total: number | null; percent: number | null }) => void;
  },
): Promise<{ path: string; size: number }> {
  const noProgressMs = opts.noProgressMs ?? CRAFT_ANYTHING_NO_PROGRESS_TIMEOUT_MS;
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
        opts.onProgress?.({
          received: p.received,
          total: p.total,
          percent: p.percent,
        });
      },
    }).then(resolve, reject);
  }).finally(() => {
    if (watchdog) clearTimeout(watchdog);
    opts.signal.removeEventListener("abort", forwardAbort);
  });
}

/** 多源下载一个小文本文件（校验清单），返回内容；全部失败抛错。 */
async function fetchSmallText(urls: string[], signal: AbortSignal): Promise<string> {
  let lastError: unknown = null;
  for (const url of urls) {
    try {
      // 走全局 fetch（proxy patched）；清单只有 5 KB，不需要断点续传。
      const res = await fetch(url, {
        signal: AbortSignal.any([signal, AbortSignal.timeout(20_000)]),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const text = await res.text();
      if (!text.includes("craft-anything")) throw new Error("校验清单内容异常");
      return text;
    } catch (e) {
      lastError = e;
      logEvent({
        level: "warn",
        source: "app",
        event: "craftanything.download",
        message: `校验清单下载源失败，尝试下一个：${url}`,
        detail: { error: e instanceof Error ? e.message : String(e) },
      });
    }
  }
  throw lastError instanceof Error ? lastError : new Error(String(lastError));
}

/**
 * 解包到临时目录，再把 CLI 与许可文件落到托管目录。
 * 用 extractArchive（见 ./extract-archive.ts，Windows 强制用 System32 bsdtar，
 * 避开 Git msys tar 把 `C:` 当主机的坑）。
 */

/** 在解包目录里递归找 CLI 与许可文件。 */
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
 * 把解包产物装进托管目录：
 * - CLI 落到 <dataDir>/craft-anything/bin/<cliName>；
 * - LICENSE/NOTICE/OFL 全部复制到同目录（再分发合规）；
 * - 用临时目录 + rename 保证「装到一半」不会被误判为已安装。
 */
export function stageExtractedInstall(
  extractDir: string,
  installDir: string,
): {
  cliPath: string;
  licensesPresent: boolean;
} {
  const cli = findInTree(extractDir, CRAFT_ANYTHING_CLI_NAME);
  if (!cli) throw new Error(`解包产物里找不到 ${CRAFT_ANYTHING_CLI_NAME}`);

  mkdirSync(installDir, { recursive: true });
  const cliDest = path.join(installDir, CRAFT_ANYTHING_CLI_NAME);
  // 先写 .tmp 再原子替换，避免覆盖正在运行的 CLI 时出现半文件。
  // Windows 的 rename 不允许目标已存在：旧版本先移到 .trash/<日期>/ 留底
  // （用户偏好：不删文件，要替换的先备份），而不是 unlink 掉。
  if (existsSync(cliDest)) {
    // 备份目录跟着 installDir 走（而不是全局 dataDir），便于测试隔离与多数据目录并存。
    const trashDir = path.join(
      path.dirname(installDir),
      ".trash",
      new Date().toISOString().slice(0, 10),
    );
    mkdirSync(trashDir, { recursive: true });
    const backup = path.join(trashDir, `${CRAFT_ANYTHING_CLI_NAME}.${Date.now()}`);
    try {
      renameSync(cliDest, backup);
    } catch (e) {
      throw new Error(
        `旧 CLI 正在使用或无法备份，请先关闭 Craft Anything 会话再升级：${String(e)}`,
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
  for (const name of REQUIRED_LICENSE_FILES) {
    const src = findInTree(extractDir, name);
    if (src) {
      try {
        copyFileSync(src, path.join(installDir, name));
      } catch {
        licensesPresent = false;
      }
    } else {
      // macOS 的独立 CLI zip 可能不含许可文件：从发布资产单独补齐由上层处理。
      licensesPresent = false;
    }
  }
  // 字体 OFL 许可（归档里有一批 OFL-*.txt），一并保留。
  const oflFiles: string[] = [];
  const collectOfl = (dir: string) => {
    let entries: string[] = [];
    try {
      entries = readdirSync(dir);
    } catch {
      return;
    }
    for (const entry of entries) {
      const full = path.join(dir, entry);
      let st;
      try {
        st = statSync(full);
      } catch {
        continue;
      }
      if (st.isDirectory()) collectOfl(full);
      else if (/^OFL-.*\.txt$/i.test(entry)) oflFiles.push(full);
    }
  };
  collectOfl(extractDir);
  for (const src of oflFiles) {
    try {
      copyFileSync(src, path.join(installDir, path.basename(src)));
    } catch {
      /* 单个失败不致命 */
    }
  }

  return { cliPath: cliDest, licensesPresent };
}

/**
 * 启动下载 → 校验 → 解包 → 安装（同屏只跑一个）。
 * 状态变化走 onCraftAnythingDownloadChanged。返回后不抛错，错误在 state.error。
 */
export function startCraftAnythingDownload(): { ok: boolean; error?: string } {
  if (
    state.phase === "downloading" ||
    state.phase === "verifying" ||
    state.phase === "extracting"
  ) {
    return { ok: false, error: "已有下载进行中" };
  }
  const asset = craftAnythingAsset();
  if (!asset) return { ok: false, error: `不支持的平台/架构：${process.platform}/${process.arch}` };

  const downloadDir = getDataDir(CRAFT_ANYTHING_DOWNLOAD_DIR);
  mkdirSync(downloadDir, { recursive: true });
  const dest = path.join(downloadDir, asset.name);
  const extractDir = path.join(downloadDir, `extract-${CRAFT_ANYTHING_VERSION}`);
  const installDir = getDataDir(CRAFT_ANYTHING_INSTALL_DIR);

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
      event: "craftanything.download",
      message: `开始下载 Craft Anything CLI（${asset.name}）`,
      detail: { asset: asset.name, dest, tag: CRAFT_ANYTHING_TAG, repo: CRAFT_ANYTHING_REPO },
    });

    const urls = craftAnythingAssetUrls(asset.name);
    let downloaded = false;
    for (const [index, url] of urls.entries()) {
      logEvent({
        level: "info",
        source: "app",
        event: "craftanything.download",
        message: `尝试下载源 ${index + 1}/${urls.length}`,
        detail: { url },
      });
      try {
        await attemptCraftAnythingDownload(url, dest, {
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
            event: "craftanything.download",
            message: "Craft Anything 下载已取消",
          });
          return;
        }
        lastError = e;
        logEvent({
          level: "warn",
          source: "app",
          event: "craftanything.download",
          message: `下载源失败，尝试下一个：${url}`,
          detail: { error: e instanceof Error ? e.message : String(e) },
        });
      }
    }
    if (!downloaded) {
      const msg = lastError instanceof Error ? lastError.message : String(lastError);
      patchState({ phase: "failed", error: msg });
      logFailure("craftanything.download", "Craft Anything 下载失败（全部下载源）", { error: msg });
      return;
    }

    // ---- SHA256 校验（不通过绝不解包） ----
    patchState({ phase: "verifying", percent: 100 });
    try {
      const sumsText = await fetchSmallText(craftAnythingSumsUrls(), abort!.signal);
      const expected = parseSha256Sums(sumsText, asset.name);
      if (!expected) throw new Error(`SHA256SUMS.txt 里没有 ${asset.name} 的记录`);
      const actual = await sha256File(dest);
      if (actual.toLowerCase() !== expected) {
        throw new Error(`SHA256 不匹配：期望 ${expected}，实际 ${actual}`);
      }
      logEvent({
        level: "info",
        source: "app",
        event: "craftanything.verify",
        message: "Craft Anything 资产 SHA256 校验通过",
        detail: { asset: asset.name, sha256: actual },
      });
    } catch (e) {
      if (stale()) return;
      const msg = e instanceof Error ? e.message : String(e);
      patchState({ phase: "failed", error: msg });
      logFailure("craftanything.verify", "Craft Anything 校验失败，已阻止解包", {
        error: msg,
        dest,
      });
      return;
    }

    // ---- 解包 + 安装 ----
    patchState({ phase: "extracting" });
    try {
      // 旧解包目录不递归删除：移到 .trash/<日期>/ 留底（用户偏好），
      // 避免 tar 把新旧文件交错解在一起、装出混合版本。
      if (existsSync(extractDir)) {
        const trashDir = path.join(downloadDir, ".trash", new Date().toISOString().slice(0, 10));
        mkdirSync(trashDir, { recursive: true });
        renameSync(
          extractDir,
          path.join(trashDir, `extract-${CRAFT_ANYTHING_VERSION}-${Date.now()}`),
        );
      }
      extractArchive(dest, extractDir, asset.kind);
      if (stale()) return;
      const staged = stageExtractedInstall(extractDir, installDir);
      logEvent({
        level: "info",
        source: "app",
        event: "craftanything.install",
        message: "Craft Anything CLI 已安装到托管目录",
        detail: {
          cliPath: staged.cliPath,
          licensesPresent: staged.licensesPresent,
          version: CRAFT_ANYTHING_VERSION,
        },
      });
      if (!staged.licensesPresent) {
        logEvent({
          level: "warn",
          source: "app",
          event: "craftanything.install",
          message:
            "解包产物缺少部分许可文件，请在再分发前补齐 LICENSE-MIT / LICENSE-APACHE / NOTICE",
          detail: { asset: asset.name },
        });
      }
      patchState({ phase: "completed", error: undefined });
    } catch (e) {
      if (stale()) return;
      const msg = e instanceof Error ? e.message : String(e);
      patchState({ phase: "failed", error: msg });
      logFailure("craftanything.install", "Craft Anything 解包/安装失败", { error: msg, dest });
    }
  })();

  return { ok: true };
}

export function cancelCraftAnythingDownload(): boolean {
  if (!["downloading", "verifying"].includes(state.phase) || !abort) return false;
  const mySession = session;
  abort.abort();
  setTimeout(() => {
    if (state.phase !== "downloading" && state.phase !== "verifying") return;
    if (mySession !== session) return;
    patchState({ phase: "idle", received: 0, total: null, percent: null, speed: 0 });
  }, 3_000);
  return true;
}

/** 测试钩子：重置进程内状态。 */
export function resetCraftAnythingDownloadForTests() {
  state = { phase: "idle", received: 0, total: null, percent: null, speed: 0 };
  abort = null;
  session++;
  listeners.clear();
  lastEmit = 0;
}
