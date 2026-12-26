import { beforeEach, describe, expect, mock, test } from "bun:test";
import { mockModulePartial } from "./test-mocks";

// ---------------------------------------------------------------------------
// 自动更新「检查 + 下载」的重试与静默策略。
//
// 更新源在国内网络下经常超时：这里验证三件事——
//   1. 网络错误按次数重试（检查失败 / 下载失败 / 抛异常都算）；
//   2. 连续 3 次失败后**静默**放弃：不进 error 状态、不广播错误横幅，
//      只落一条 app log（下次启动再试）；
//   3. 成功路径（就绪 / 无更新 / 防降级）不回归。
// error 状态只允许出现在用户主动点「立即更新」之后（applyUpdate 链路），
// 本文件的替身不触发那条链路，因此任何 error 广播都是回归。
// ---------------------------------------------------------------------------

type FakeCheckResult = {
  error?: string;
  updateAvailable?: boolean;
  version?: string;
  hash?: string;
};

let localVersion = "1.0.0";
let throwOnLocalInfo = false;
let throwOnCheck = false;
/** 每次 Updater.checkForUpdate 弹出一个结果；耗尽后重复最后一个（重试下载场景）。 */
let checkScript: FakeCheckResult[] = [];
/** 每完成一次 downloadUpdate，按第 N 次（1 起）取 updateReady；耗尽后取最后一个。 */
let readyScript: boolean[] = [];
let checkCalls = 0;
let downloadCalls = 0;
/** initUpdateStatusBridge 注册进 Updater 的回调，测试用它在桥上模拟状态事件。 */
let statusSink: ((entry: any) => void) | null = null;
/** 收集主进程广播给 webview 的每份 UpdateInfo 快照。 */
const broadcasts: Array<{
  status: string;
  newVersion?: string;
  error?: string;
  progress?: number;
}> = [];

mock.module("electrobun", () => ({
  Updater: {
    getLocalInfo: async () => {
      if (throwOnLocalInfo) throw new Error("no vibedesign.json");
      return { version: localVersion, channel: "stable", hash: "local-hash" };
    },
    checkForUpdate: async () => {
      if (throwOnCheck) throw new Error("connection reset");
      const item = checkScript[Math.min(checkCalls, checkScript.length - 1)];
      checkCalls++;
      return item;
    },
    downloadUpdate: async () => {
      downloadCalls++;
    },
    updateInfo: () => ({
      updateReady: readyScript[Math.min(downloadCalls - 1, readyScript.length - 1)],
    }),
    applyUpdate: () => {},
    onStatusChange: (cb: (entry: any) => void) => {
      statusSink = cb;
    },
  },
}));

// 手写替身必须覆盖被替换模块的全部运行时导出（mock-hygiene 会扫描）。
await mockModulePartial<typeof import("./window")>("./window", {
  setWindowRef: () => {},
  getWindowRef: () => ({
    webview: { rpc: { send: { updateStatus: (s: any) => broadcasts.push({ ...s }) } } },
  }),
} as any);

// ./menu 必须整体替换成残缺替身：真实 menu.ts 会 import "electrobun/bun"，
// 测试环境里那个模块因原生 FFI 加载失败根本起不来（见 menu.test.ts 里对
// "electrobun/bun" 的替身）。mock.module 进程级生效撤不掉 —— 全量套件按
// 字母序执行，menu.test.ts（m）在本文件（u）之前运行，因此这里拿到的是
// menu.test.ts 留下的 "electrobun/bun" 替身环境，import "./menu" 是安全的；
// 反过来先跑本文件就会因真实 menu.ts 的 FFI import 炸掉，勿调整文件名顺序。
mock.module("./menu", () => ({
  refreshMenu: () => {},
  setEditingShortcutsEnabled: () => {},
}));

const { checkForUpdate, updateState, initUpdateStatusBridge } = await import("./updates");
const { readAppLogsInMemory } = await import("./app-log");

beforeEach(() => {
  localVersion = "1.0.0";
  throwOnLocalInfo = false;
  throwOnCheck = false;
  checkScript = [];
  readyScript = [];
  checkCalls = 0;
  downloadCalls = 0;
  statusSink = null;
  broadcasts.length = 0;
  updateState.status = "checking";
  updateState.currentVersion = "0.0.0";
  updateState.newVersion = undefined;
  updateState.error = undefined;
  updateState.progress = undefined;
});

describe("checkForUpdate 重试与静默", () => {
  test("前两次网络错误、第三次成功 → update-ready，全程无 error 广播", async () => {
    checkScript = [
      { error: "network timeout" },
      { error: "network timeout" },
      { updateAvailable: true, version: "1.1.0", hash: "remote-hash" },
    ];
    readyScript = [true];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(checkCalls).toBe(3);
    expect(updateState.status).toBe("update-ready");
    expect(updateState.newVersion).toBe("1.1.0");
    expect(updateState.error).toBeUndefined();
    expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);
  });

  test("连续 3 次网络错误 → 静默为 no-update，不广播 error，只记一条 app log", async () => {
    checkScript = [{ error: "network timeout" }];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(checkCalls).toBe(3);
    expect(updateState.status).toBe("no-update");
    expect(updateState.error).toBeUndefined();
    expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);

    const giveUps = readAppLogsInMemory({ event: "update.auto.give_up" });
    expect(giveUps.length).toBeGreaterThanOrEqual(1);
    expect(giveUps[0]!.level).toBe("warn");
  });

  test("检查过程抛异常同样计入重试，3 次后静默放弃", async () => {
    throwOnCheck = true;

    await checkForUpdate({ retryDelayMs: 0 });

    expect(updateState.status).toBe("no-update");
    expect(updateState.error).toBeUndefined();
    expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);
    expect(readAppLogsInMemory({ event: "update.auto.give_up" }).length).toBeGreaterThanOrEqual(1);
  });

  test("下载第一次失败、整轮重试后成功 → update-ready", async () => {
    checkScript = [{ updateAvailable: true, version: "1.1.0", hash: "remote-hash" }];
    readyScript = [false, true];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(downloadCalls).toBe(2);
    expect(updateState.status).toBe("update-ready");
    expect(updateState.newVersion).toBe("1.1.0");
    expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);
  });

  test("下载连续 3 轮都失败 → 静默放弃", async () => {
    checkScript = [{ updateAvailable: true, version: "1.1.0", hash: "remote-hash" }];
    readyScript = [false];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(downloadCalls).toBe(3);
    expect(updateState.status).toBe("no-update");
    expect(updateState.error).toBeUndefined();
    expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);
  });

  test("无更新 → no-update，不重试不下载", async () => {
    checkScript = [{ updateAvailable: false }];
    readyScript = [true];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(checkCalls).toBe(1);
    expect(downloadCalls).toBe(0);
    expect(updateState.status).toBe("no-update");
  });

  test("远程版本不高于本地（hash 不同）→ 防降级直接 no-update，不下载", async () => {
    checkScript = [{ updateAvailable: true, version: "1.0.0", hash: "other-hash" }];
    readyScript = [true];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(downloadCalls).toBe(0);
    expect(updateState.status).toBe("no-update");
  });

  test("getLocalInfo 抛异常 → 静默 no-update，不广播 error", async () => {
    throwOnLocalInfo = true;
    checkScript = [{ updateAvailable: false }];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(updateState.status).toBe("no-update");
    expect(updateState.error).toBeUndefined();
    expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);
    expect(
      readAppLogsInMemory({ event: "update.auto.local_info_failed" }).length,
    ).toBeGreaterThanOrEqual(1);
  });

  test("正常流程广播序列：checking 开头，终态收尾", async () => {
    checkScript = [{ updateAvailable: false }];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(broadcasts[0]!.status).toBe("checking");
    expect(broadcasts[broadcasts.length - 1]!.status).toBe("no-update");
  });

  test("下载完成 → update-ready 时清掉残留的 progress", async () => {
    checkScript = [{ updateAvailable: true, version: "1.1.0", hash: "remote-hash" }];
    readyScript = [true];

    await checkForUpdate({ retryDelayMs: 0 });

    expect(updateState.status).toBe("update-ready");
    expect(updateState.progress).toBeUndefined();
  });

  test("prepared 记录存在但载荷损坏 → 拒绝进入 update-ready，坏包被丢弃", async () => {
    // 现场回归（2026-10-30）：限流窗口里下载的坏包曾一路走到「退出交给 helper」，
    // 被 helper 以 InvalidUpdatePath 拒绝后应用再也回不来。现在必须在退出前拦下。
    const { mkdirSync, writeFileSync, existsSync, rmSync } = await import("fs");
    const { join } = await import("path");
    const { getDataDir } = await import("./paths");
    const channelRoot = getDataDir();
    const selfExtraction = join(channelRoot, "self-extraction");
    mkdirSync(selfExtraction, { recursive: true });
    const tarPath = join(selfExtraction, "remote-hash.tar");
    // 只有 512 字节且无结束块：必被 update-verify 判为截断
    writeFileSync(tarPath, new Uint8Array(512));
    writeFileSync(
      join(selfExtraction, ".electrobun-prepared-update.json"),
      JSON.stringify({
        schema_version: 1,
        identifier: "com.test.yanzhiti",
        channel: "stable",
        version: "1.1.0",
        hash: "remote-hash",
        platform: "win",
        arch: "x64",
        retained_tar_path: tarPath,
        artifact_file: "stable-win-x64-TEST.tar.zst",
      }),
    );

    try {
      checkScript = [{ updateAvailable: true, version: "1.1.0", hash: "remote-hash" }];
      readyScript = [true];

      await checkForUpdate({ retryDelayMs: 0 });
      expect(updateState.status).toBe("no-update");
      expect(broadcasts.filter((b) => b.status === "error")).toEqual([]);
      expect(
        readAppLogsInMemory({ event: "update.payload.verify_failed" }).length,
      ).toBeGreaterThanOrEqual(1);
      expect(existsSync(tarPath)).toBe(false);
      expect(existsSync(join(selfExtraction, ".electrobun-prepared-update.json"))).toBe(false);
    } finally {
      rmSync(tarPath, { force: true });
      rmSync(join(selfExtraction, ".electrobun-prepared-update.json"), { force: true });
    }
  });
});

describe("initUpdateStatusBridge 进度转发", () => {
  /** 在状态桥上模拟一条 hutch Updater 状态事件（timestamp 单调递增，模拟真实时钟）。 */
  const emit = (entry: {
    status: string;
    message?: string;
    timestamp: number;
    details?: Record<string, unknown>;
  }) => statusSink!(entry);

  test("download-progress → 广播 downloading + progress，且不改 newVersion/error", () => {
    initUpdateStatusBridge();
    updateState.status = "downloading";
    updateState.newVersion = "1.1.0";

    emit({
      status: "download-progress",
      message: "Downloading update bundle...",
      timestamp: 1000,
      details: { progress: 42 },
    });

    expect(updateState.status).toBe("downloading");
    expect(updateState.progress).toBe(42);
    expect(updateState.newVersion).toBe("1.1.0");
    expect(updateState.error).toBeUndefined();
    const last = broadcasts[broadcasts.length - 1]!;
    expect(last.status).toBe("downloading");
    expect(last.progress).toBe(42);
  });

  test("400ms 内的后续进度被节流丢弃，但终值 100 始终放行", () => {
    initUpdateStatusBridge();
    updateState.status = "downloading";

    emit({ status: "download-progress", timestamp: 1000, details: { progress: 10 } });
    emit({ status: "download-progress", timestamp: 1100, details: { progress: 20 } }); // 节流丢弃
    emit({ status: "download-progress", timestamp: 1200, details: { progress: 30 } }); // 节流丢弃
    emit({ status: "download-progress", timestamp: 1300, details: { progress: 100 } }); // 终值放行

    const progressPushes = broadcasts.filter((b) => b.status === "downloading");
    expect(progressPushes.map((b) => b.progress)).toEqual([10, 100]);
  });

  test("距上次推送超过 400ms 的进度正常放行", () => {
    initUpdateStatusBridge();
    updateState.status = "downloading";

    emit({ status: "download-progress", timestamp: 1000, details: { progress: 10 } });
    emit({ status: "download-progress", timestamp: 1500, details: { progress: 25 } });

    const progressPushes = broadcasts.filter((b) => b.status === "downloading");
    expect(progressPushes.map((b) => b.progress)).toEqual([10, 25]);
  });

  test("无 progress 数值的中间状态（checking-local-tar 等）不广播", () => {
    initUpdateStatusBridge();

    emit({ status: "checking-local-tar", timestamp: 1000 });
    emit({ status: "downloading-full-bundle", timestamp: 1100 });
    emit({ status: "fetching-patch", timestamp: 1200 });

    expect(broadcasts).toEqual([]);
  });

  test("applying 中间态 → applying；error → error 并清掉 progress", () => {
    initUpdateStatusBridge();
    updateState.progress = 88;

    emit({ status: "replacing-app", message: "Replacing app...", timestamp: 1000 });
    expect(updateState.status).toBe("applying");

    emit({
      status: "error",
      message: "AccessDenied: app locked",
      timestamp: 1100,
    });
    expect(updateState.status).toBe("error");
    expect(updateState.error).toContain("程序文件被占用");
    expect(updateState.progress).toBeUndefined();
    expect(broadcasts.map((b) => b.status)).toEqual(["applying", "error"]);
  });
});
