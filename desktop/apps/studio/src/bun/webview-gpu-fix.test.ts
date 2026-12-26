import { describe, expect, test } from "bun:test";
import {
  clearGpuFallback,
  ensureGpuFixArg,
  readGpuFallbackRecord,
  recordGpuFallback,
  shouldUseInProcessGpu,
} from "./webview-gpu-fix";


describe("ensureGpuFixArg（WebView2 白屏自愈参数）", () => {
  test("空值 → 只放 --disable-gpu", () => {
    expect(ensureGpuFixArg("")).toBe("--disable-gpu");
  });

  test("已有其它参数 → 保留并追加 --disable-gpu", () => {
    expect(ensureGpuFixArg("--remote-debugging-port=9222")).toBe(
      "--remote-debugging-port=9222 --disable-gpu",
    );
  });

  test("已经有 --disable-gpu → 原样返回，不重复追加", () => {
    expect(ensureGpuFixArg("--disable-gpu")).toBe("--disable-gpu");
    expect(ensureGpuFixArg("--remote-debugging-port=9222 --disable-gpu")).toBe(
      "--remote-debugging-port=9222 --disable-gpu",
    );
  });

  test("旧的 --in-process-gpu 残留不冲突：仍追加 --disable-gpu（后者优先）", () => {
    expect(ensureGpuFixArg("--in-process-gpu")).toBe("--in-process-gpu --disable-gpu");
  });
});

// ============ 白屏回落链测试 ============

// 「白屏标记文件」组的读写走 kernel32 FFI（只有 Windows 才有 kernel32.dll），
// 非 win32 平台 dlopen 直接失败，这组按平台 skip。
const isWin = process.platform === "win32";

/**
 * Windows 白屏自愈的取舍规则 + 标记文件读写。
 *
 * 背景：`--in-process-gpu` 修的是「GPU 子进程崩溃型白屏」，但在少数机器 / 驱动组合上
 * 它自己也会导致合成帧不来（同样是白屏）。判据是渲染层首帧上报超时，记一个标记，
 * 下次启动不再加这个参数 —— 这组用例锁的就是这条回落链，改动前它不存在：
 * 参数一旦坏掉，用户每次重启都是同一个白屏。
 */
describe("Windows 白屏自愈：--in-process-gpu 的取舍", () => {
  const DAY = 24 * 60 * 60 * 1000;
  const now = 1_800_000_000_000;

  test("没设过环境变量、也没有白屏记录：默认加上（原行为不变）", () => {
    expect(shouldUseInProcessGpu(undefined, null, now)).toBe(true);
  });

  test("上回带着它启动却没有首帧：这次不加", () => {
    expect(shouldUseInProcessGpu(undefined, { at: now - DAY }, now)).toBe(false);
  });

  test("标记超过 7 天：再试一次（驱动 / WebView2 可能已修好）", () => {
    expect(shouldUseInProcessGpu(undefined, { at: now - 8 * DAY }, now)).toBe(true);
  });

  test("显式 default：永远不加（哪怕从没白屏过）", () => {
    expect(shouldUseInProcessGpu("default", null, now)).toBe(false);
  });

  test("显式 in-process：尊重用户，便于复现 / 排查白屏", () => {
    expect(shouldUseInProcessGpu("in-process", { at: now }, now)).toBe(true);
  });
});

(isWin ? describe : describe.skip)("白屏标记文件", () => {
  test("写入后可读回，清除后消失", () => {
    clearGpuFallback();
    expect(readGpuFallbackRecord()).toBeNull();

    recordGpuFallback("no-first-paint");
    expect(readGpuFallbackRecord()?.reason).toBe("no-first-paint");
    expect(typeof readGpuFallbackRecord()?.at).toBe("number");

    clearGpuFallback();
    expect(readGpuFallbackRecord()).toBeNull();
  });

  test("从没写过标记时读回 null（不是抛错）", () => {
    clearGpuFallback();
    expect(readGpuFallbackRecord()).toBeNull();
  });
});
