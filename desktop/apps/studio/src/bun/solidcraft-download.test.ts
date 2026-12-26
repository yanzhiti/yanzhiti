import { describe, expect, test, mock, beforeEach, afterEach } from "bun:test";
import path from "path";
import { mkdirSync, writeFileSync } from "fs";

import {
  solidcraftMsiAssetName,
  solidcraftMsiUrls,
  getSolidcraftDownloadState,
  startSolidcraftDownload,
  cancelSolidcraftDownload,
  attemptSolidcraftDownload,
} from "./solidcraft-download";
import { rmTree } from "./test-support/rm-tree";

// 「state machine」组全部经由 startSolidcraftDownload()，而产品在非 win32 平台
// 直接拒绝（solidcraft-download.ts：MSI 安装包仅支持 Windows），整组只在
// Windows 上有意义，非 win32 平台 skip。
const isWin = process.platform === "win32";

// ---------------------------------------------------------------------------
// mock.module：替换下载内核（不发真实网络请求）与 msiexec（绝不真拉起安装器）。
// ---------------------------------------------------------------------------

type ProgressFn = (p: { received: number; total: number | null; percent: number | null }) => void;

type DownloadOpts = { onProgress?: ProgressFn; signal?: AbortSignal };

/** 下载内核的可编程行为：每个测试用例自行改写。 */
let downloadImpl: (
  url: string,
  destPath: string,
  opts: DownloadOpts,
) => Promise<{ path: string; size: number }>;

let downloadCalls: string[] = [];

mock.module("./downloader", () => ({
  DEFAULT_IDLE_TIMEOUT_MS: 10_000,
  DEFAULT_PARTS: 4,
  PARALLEL_MIN_TOTAL: 8 * 1024 * 1024,
  concurrentFileLimit: () => 2,
  partCountFor: () => 1,
  partialBytesFor: () => 0,
  removePartialFiles: () => {},
  downloadWithResume: (url: string, destPath: string, opts: DownloadOpts) => {
    downloadCalls.push(url);
    return downloadImpl(url, destPath, opts);
  },
}));

/** msiexec 调用捕获（替代真实 spawn）。 */
let spawnArgs: Array<{ cmd: string; args: string[] }> = [];

const fakeSpawn = (cmd: string, args: string[]) => {
  spawnArgs.push({ cmd, args });
  return { unref() {} };
};

mock.module("child_process", () => ({ spawn: fakeSpawn, default: { spawn: fakeSpawn } }));

function waitUntil(pred: () => boolean, timeoutMs = 3000): Promise<void> {
  const t0 = Date.now();
  return new Promise((resolve, reject) => {
    const tick = () => {
      if (pred()) return resolve();
      if (Date.now() - t0 > timeoutMs) return reject(new Error("waitUntil timeout"));
      setTimeout(tick, 10);
    };
    tick();
  });
}

// ---------------------------------------------------------------------------
// 纯函数：资产名与直链候选
// ---------------------------------------------------------------------------

describe("solidcraftMsiAssetName", () => {
  test("按架构选资产", () => {
    expect(solidcraftMsiAssetName("x64")).toBe("solidcraft-windows-x64.msi");
    expect(solidcraftMsiAssetName("arm64")).toBe("solidcraft-windows-arm64.msi");
    expect(solidcraftMsiAssetName("ia32")).toBe("solidcraft-windows-x86.msi");
  });
});

describe("solidcraftMsiUrls", () => {
  test("GitHub 直连优先，镜像回退顺序与 llama-engine 一致", () => {
    const urls = solidcraftMsiUrls("solidcraft-windows-x64.msi");
    expect(urls).toEqual([
      "https://github.com/tangency-labs/solidcraft/releases/latest/download/solidcraft-windows-x64.msi",
      "https://gh-proxy.com/https://github.com/tangency-labs/solidcraft/releases/latest/download/solidcraft-windows-x64.msi",
      "https://ghfast.top/https://github.com/tangency-labs/solidcraft/releases/latest/download/solidcraft-windows-x64.msi",
    ]);
  });
});

// ---------------------------------------------------------------------------
// 无进度看门狗：模块层超时，不依赖内核 / Bun abort 的可靠性
// ---------------------------------------------------------------------------

describe("attemptSolidcraftDownload 看门狗", () => {
  const dest = path.join(process.env.YANZHITI_DATA_DIR ?? ".", "downloads", "watchdog.msi");

  beforeEach(() => {
    mkdirSync(path.dirname(dest), { recursive: true });
  });

  test("下载挂死 → noProgressMs 到点拒绝，不再无限等待", async () => {
    downloadImpl = async () => new Promise(() => {}); // 永不落定（模拟挂死的 body）
    const t0 = Date.now();
    await expect(
      attemptSolidcraftDownload("https://example.com/x", dest, {
        signal: new AbortController().signal,
        noProgressMs: 100,
      }),
    ).rejects.toThrow("秒无任何下载进度");
    expect(Date.now() - t0).toBeLessThan(2000);
  });

  test("慢但活着（持续有进度）→ 不误杀，直到完成", async () => {
    downloadImpl = async (_url, _dest, opts) => {
      // 每 50ms 报一次进度，300ms 后完成
      for (let i = 1; i <= 6; i++) {
        await Bun.sleep(50);
        opts.onProgress?.({ received: i * 10, total: 60, percent: (i / 6) * 100 });
      }
      writeFileSync(_dest, "msi");
      return { path: _dest, size: 60 };
    };
    const result = await attemptSolidcraftDownload("https://example.com/x", dest, {
      signal: new AbortController().signal,
      noProgressMs: 200,
    });
    expect(result.size).toBe(60);
  });

  test("看门狗触发后定时器被清理（不悬挂）", async () => {
    downloadImpl = async () => new Promise(() => {});
    await expect(
      attemptSolidcraftDownload("https://example.com/x", dest, {
        signal: new AbortController().signal,
        noProgressMs: 50,
      }),
    ).rejects.toThrow();
    // 若定时器未清理，bun test 会因悬挂 timer 拖满 50ms 才退出 —— 这里的意义在于
    // 不产生 unhandled rejection 或重复 reject。等待一小段确认无异常抛出。
    await Bun.sleep(80);
  });

  test("看门狗触发 → 内核 signal 被 abort（换源前掐掉旧内核，避免并发写同一文件）", async () => {
    const captured: { signal?: AbortSignal } = {};
    downloadImpl = async (_url, _dest, opts) => {
      captured.signal = opts.signal;
      return new Promise(() => {}); // 挂死不响应 abort
    };
    await expect(
      attemptSolidcraftDownload("https://example.com/x", dest, {
        signal: new AbortController().signal,
        noProgressMs: 80,
      }),
    ).rejects.toThrow("秒无任何下载进度");
    // 旧实现只 reject 外层 promise、不 abort 内核 → 旧内核继续在退避重试里写文件，
    // 与下一个镜像的新内核并发写同一 dest 拼出坏文件。
    expect(captured.signal?.aborted).toBe(true);
  });

  test("外层取消 → 同步转发给内核 signal（桥接不断）", async () => {
    const outer = new AbortController();
    const captured: { signal?: AbortSignal } = {};
    downloadImpl = async (_url, _dest, opts) => {
      captured.signal = opts.signal;
      return new Promise(() => {}); // 挂死：只验证 signal 桥接，不依赖内核响应 abort
    };
    const p = attemptSolidcraftDownload("https://example.com/x", dest, {
      signal: outer.signal,
      noProgressMs: 60, // 短看门狗兜底落定，测试不悬挂
    });
    expect(captured.signal?.aborted).toBe(false);
    outer.abort();
    // 桥接不断：外层 abort 必须同步转发给子 controller，内核才能被掐掉。
    expect(captured.signal?.aborted).toBe(true);
    await expect(p).rejects.toThrow();
  });
});

// ---------------------------------------------------------------------------
// 状态机：下载 → 拉起安装器 / 失败 / 取消
// ---------------------------------------------------------------------------

(isWin ? describe : describe.skip)("solidcraft download state machine", () => {
  const destDir = path.join(process.env.YANZHITI_DATA_DIR ?? ".", "downloads");

  beforeEach(() => {
    downloadCalls = [];
    spawnArgs = [];
    mkdirSync(destDir, { recursive: true });
  });

  afterEach(async () => {
    await rmTree(destDir);
  });

  test("下载成功 → 自动拉起 msiexec → completed，目标在 downloads/ 下", async () => {
    downloadImpl = async (_url, destPath, opts) => {
      opts.onProgress?.({ received: 50, total: 100, percent: 50 });
      writeFileSync(destPath, "msi");
      return { path: destPath, size: 100 };
    };

    const started = startSolidcraftDownload();
    expect(started.ok).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "completed");

    expect(getSolidcraftDownloadState().phase).toBe("completed");
    expect(getSolidcraftDownloadState().percent).toBe(100);
    expect(spawnArgs).toHaveLength(1);
    expect(spawnArgs[0]!.cmd).toBe("msiexec");
    expect(spawnArgs[0]!.args[0]).toBe("/i");
    expect(spawnArgs[0]!.args[1]!.startsWith(path.resolve(destDir))).toBe(true);
    expect(spawnArgs[0]!.args[1]!.endsWith("solidcraft-windows-x64.msi")).toBe(true);
  });

  test("第一个下载源失败 → 依次尝试镜像 → 成功后不再继续", async () => {
    downloadImpl = async (url, destPath) => {
      // 注意镜像 URL 形如 gh-proxy.com/https://github.com/...，必须判断前缀
      if (url.startsWith("https://github.com/")) throw new Error("connection reset");
      writeFileSync(destPath, "msi");
      return { path: destPath, size: 1 };
    };

    expect(startSolidcraftDownload().ok).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "completed");

    expect(downloadCalls.length).toBe(2);
    expect(downloadCalls[0]!.startsWith("https://github.com/")).toBe(true);
    expect(downloadCalls[1]).toContain("gh-proxy.com");
  });

  test("全部下载源失败 → failed 且带错误信息，不拉起安装器", async () => {
    downloadImpl = async () => {
      throw new Error("network unreachable");
    };

    expect(startSolidcraftDownload().ok).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "failed");

    const st = getSolidcraftDownloadState();
    expect(st.phase).toBe("failed");
    expect(st.error).toBe("network unreachable");
    expect(spawnArgs).toHaveLength(0);
  });

  test("下载中取消 → 回到 idle，可重新开始", async () => {
    // 挂住直到被取消，模拟慢速下载
    downloadImpl = async (_url, _dest, opts) => {
      while (!opts.signal?.aborted) await Bun.sleep(5);
      throw new Error("The operation was aborted");
    };

    expect(startSolidcraftDownload().ok).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "downloading");
    expect(cancelSolidcraftDownload()).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "idle");
    expect(spawnArgs).toHaveLength(0);

    // 取消后可重新开始并成功
    downloadImpl = async (_url, destPath) => {
      writeFileSync(destPath, "msi");
      return { path: destPath, size: 1 };
    };
    expect(startSolidcraftDownload().ok).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "completed");
  });

  test("下载中重复点击被拒绝", async () => {
    let release: () => void = () => {};
    const gate = new Promise<void>((r) => (release = r));
    downloadImpl = async () => {
      await gate;
      return { path: "", size: 0 };
    };

    expect(startSolidcraftDownload().ok).toBe(true);
    await waitUntil(() => getSolidcraftDownloadState().phase === "downloading");
    const second = startSolidcraftDownload();
    expect(second.ok).toBe(false);
    release();
    await waitUntil(() => getSolidcraftDownloadState().phase === "completed");
  });
});
