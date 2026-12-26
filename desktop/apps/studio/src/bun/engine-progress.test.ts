import { afterEach, beforeEach, describe, expect, setSystemTime, test } from "bun:test";

// ---------------------------------------------------------------------------
// 引擎下载进度（llama.cpp / whisper.cpp / audio.cpp）。
//
// 三个引擎的下载器各不相同（裸 fetch / 多链路对冲 / conda 包串行），这里
// 只验证统一的进度状态机：
//   1. begin 立刻广播 0%，end 清空并广播；
//   2. 400ms 节流（webview 每条进度都会重渲染），但终值 100% 永远放行；
//   3. 对冲下载时多条链路并发上报，进度只增不减（不会来回跳）；
//   4. 未 begin 的 id 上报被忽略（下载器重试时不会凭空造出一条进度）。
// ---------------------------------------------------------------------------

const {
  beginEngineDownload,
  endEngineDownload,
  getEngineDownloads,
  onEngineDownloadsChanged,
  planResume,
  reportEngineDownload,
} = await import("./engine-progress");

type Snapshot = ReturnType<typeof getEngineDownloads>;

let snapshots: Snapshot[] = [];
let unsubscribe: () => void = () => {};

const advance = (ms: number) => setSystemTime(new Date(Date.now() + ms));

beforeEach(() => {
  setSystemTime(new Date("2026-01-01T00:00:00Z"));
  snapshots = [];
  unsubscribe = onEngineDownloadsChanged((s) => snapshots.push(s));
});

afterEach(() => {
  unsubscribe();
  endEngineDownload("llama.cpp");
  endEngineDownload("whisper.cpp");
  endEngineDownload("audio.cpp");
  setSystemTime();
});

describe("engine-progress 状态机", () => {
  test("begin 立即广播 0% 快照（label 可见），report 计算百分比", () => {
    beginEngineDownload("llama.cpp", "llama.cpp 引擎");

    expect(snapshots.length).toBe(1);
    expect(snapshots[0]).toHaveLength(1);
    expect(snapshots[0]![0]!.id).toBe("llama.cpp");
    expect(snapshots[0]![0]!.label).toBe("llama.cpp 引擎");
    expect(snapshots[0]![0]!.percent).toBeNull();

    snapshots = [];
    advance(500);
    reportEngineDownload("llama.cpp", 30_000_000, 60_000_000);

    expect(getEngineDownloads()[0]!.percent).toBe(50);
    expect(getEngineDownloads()[0]!.received).toBe(30_000_000);
    expect(snapshots.length).toBe(1);
  });

  test("400ms 节流：窗口内只广播一次，跨窗口后继续；终值 100 永远放行", () => {
    beginEngineDownload("whisper.cpp", "whisper.cpp 引擎");
    snapshots = [];
    // begin 自己占用了这一轮节流窗口：首个真实进度要等 400ms 之后才推。
    advance(500);

    reportEngineDownload("whisper.cpp", 10, 1000);
    advance(100);
    reportEngineDownload("whisper.cpp", 20, 1000); // 节流丢弃
    advance(100);
    reportEngineDownload("whisper.cpp", 30, 1000); // 节流丢弃
    advance(100);
    reportEngineDownload("whisper.cpp", 40, 1000); // 节流丢弃
    advance(100);
    reportEngineDownload("whisper.cpp", 1000, 1000); // 终值放行

    const percents = snapshots.map((s) => s[0]!.percent);
    expect(percents).toEqual([1, 100]);
  });

  test("对冲下载乱序上报：received 只增不减，百分比不倒退", () => {
    beginEngineDownload("audio.cpp", "audio.cpp 推理引擎");
    snapshots = [];

    advance(500);
    reportEngineDownload("audio.cpp", 5_000_000, 10_000_000); // 链路 A 领先
    advance(500);
    reportEngineDownload("audio.cpp", 3_000_000, 10_000_000); // 链路 B 落后上报

    expect(getEngineDownloads()[0]!.received).toBe(5_000_000);
    expect(getEngineDownloads()[0]!.percent).toBe(50);
  });

  test("end 清空快照并广播；未 begin 的上报被忽略", () => {
    reportEngineDownload("llama.cpp", 100, 1000); // 没有 begin → 忽略
    expect(getEngineDownloads()).toEqual([]);
    expect(snapshots).toEqual([]);

    beginEngineDownload("llama.cpp", "llama.cpp 引擎");
    snapshots = [];
    endEngineDownload("llama.cpp");

    expect(getEngineDownloads()).toEqual([]);
    expect(snapshots).toEqual([[]]);
  });

  test("begin 同一引擎重开（如换下一个包）会重置进度与 label", () => {
    beginEngineDownload("whisper.cpp", "whisper.cpp 依赖包 whisper.cpp");
    advance(500);
    reportEngineDownload("whisper.cpp", 900, 1000);

    beginEngineDownload("whisper.cpp", "whisper.cpp 依赖包 llvm-openmp");

    const entry = getEngineDownloads()[0]!;
    expect(entry.label).toBe("whisper.cpp 依赖包 llvm-openmp");
    expect(entry.received).toBe(0);
    expect(entry.percent).toBeNull();
  });
});

describe("planResume（断点续传计划）", () => {
  test("没有断点：无论什么状态码都从头写", () => {
    expect(planResume(0, 206)).toEqual({ ok: true, appendFrom: 0 });
    expect(planResume(0, 200)).toEqual({ ok: true, appendFrom: 0 });
  });

  test("服务器支持 Range（206）：从断点追加", () => {
    expect(planResume(154_000_000, 206)).toEqual({ ok: true, appendFrom: 154_000_000 });
  });

  test("服务器无视 Range 头（200）：断点作废，从头重来", () => {
    expect(planResume(154_000_000, 200)).toEqual({ ok: true, appendFrom: 0 });
  });

  test("其它状态码（404 / 403）：不计划，按 HTTP 错误走", () => {
    expect(planResume(154_000_000, 404).ok).toBe(false);
    expect(planResume(0, 500).ok).toBe(false);
  });
});
