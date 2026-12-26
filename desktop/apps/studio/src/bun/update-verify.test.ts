import { beforeEach, describe, expect, test } from "bun:test";
import { mkdirSync, existsSync, writeFileSync, utimesSync } from "fs";
import { join } from "path";
import { getDataDir } from "./paths";
import { rmTree } from "./test-support/rm-tree";
import {
  discardPreparedUpdate,
  ensureSelfExtractionDir,
  loadPreparedUpdateRecord,
  preparedUpdateRecordPath,
  reconcileHelperResults,
  verifyPreparedUpdatePayload,
  type HelperResultRecord,
  type PreparedUpdateRecord,
} from "./update-verify";
import { readAppLogsInMemory } from "./app-log";

// ---------------------------------------------------------------------------
// 更新载荷（retained tar）的应用侧校验 + helper 结果对账。
//
// 背景（2026-10-30 现场）：限流窗口里下载的 0.1.4 包损坏，SDK 侧只查「存在且
// 非空」就放行，helper 在应用退出后才以 InvalidUpdatePath 拒绝，无兜底——用户
// 看到「点重启更新 → 关闭 → 再也不打开」。校验必须发生在退出之前。
// ---------------------------------------------------------------------------

const enc = new TextEncoder();

function tarHeader(name: string, size: number, type = "0"): Uint8Array {
  const buf = new Uint8Array(512);
  buf.set(enc.encode(name).subarray(0, 100), 0);
  // size：11 位八进制 + NUL（ustar 布局，与实测 0.1.3 包一致）
  buf.set(enc.encode(size.toString(8).padStart(11, "0") + "\0"), 124);
  buf[156] = type.charCodeAt(0);
  buf.set(enc.encode("ustar\0"), 257);
  buf.set(enc.encode("00"), 263);
  // checksum：先填空格求和，再写 6 位八进制 + NUL + 空格
  for (let i = 148; i < 156; i++) buf[i] = 0x20;
  let sum = 0;
  for (const b of buf) sum += b;
  buf.set(enc.encode(sum.toString(8).padStart(6, "0") + "\0 "), 148);
  return buf;
}

function tarEntry(name: string, content: string, type = "0"): Uint8Array[] {
  const data = enc.encode(content);
  const padded = 512 * Math.ceil(data.length / 512);
  const body = new Uint8Array(padded);
  body.set(data);
  return [tarHeader(name, data.length, type), body];
}

const END = new Uint8Array(1024); // 两个全零块 = tar 结束标记

const IDENTITY = {
  schemaVersion: 1,
  identifier: "com.test.yanzhiti",
  channel: "stable",
  version: "1.2.0",
  hash: "abc123hash",
};

function versionJson(): string {
  return JSON.stringify(IDENTITY);
}

function buildTar(opts: { entries?: Uint8Array[]; withEnd?: boolean }): Uint8Array {
  const parts = opts.entries ?? [
    ...tarEntry("YANZHITI/", "", "5"),
    ...tarEntry("YANZHITI/bin/", "", "5"),
    ...tarEntry("YANZHITI/bin/launcher.exe", "MVMLAUNCHER"),
    ...tarEntry("YANZHITI/Resources/", "", "5"),
    ...tarEntry("YANZHITI/Resources/version.json", versionJson()),
  ];
  const chunks = opts.withEnd === false ? parts : [...parts, END];
  const total = chunks.reduce((n, c) => n + c.length, 0);
  const out = new Uint8Array(total);
  let at = 0;
  for (const c of chunks) {
    out.set(c, at);
    at += c.length;
  }
  return out;
}

function makeRecord(tarPath: string, platform = "win"): PreparedUpdateRecord {
  return {
    schema_version: 1,
    identifier: IDENTITY.identifier,
    channel: IDENTITY.channel,
    version: IDENTITY.version,
    hash: IDENTITY.hash,
    platform,
    arch: platform === "macos" ? "arm64" : "x64",
    retained_tar_path: tarPath,
    artifact_file: `stable-${platform === "macos" ? "macos" : platform}-x64-TEST.tar.zst`,
  };
}

let channelRoot = "";

beforeEach(async () => {
  channelRoot = getDataDir("update-verify-fixture");
  await rmTree(channelRoot);
  mkdirSync(channelRoot, { recursive: true });
});

async function writeAndVerify(
  tar: Uint8Array,
  recordOverrides: Partial<PreparedUpdateRecord> = {},
) {
  ensureSelfExtractionDir(channelRoot);
  const tarPath = join(channelRoot, "self-extraction", "fixturehash.tar");
  writeFileSync(tarPath, tar);
  const record = { ...makeRecord(tarPath), ...recordOverrides };
  return verifyPreparedUpdatePayload(channelRoot, record);
}

// macOS 载荷布局（electrobun 2.0.6 实测 1173 条全部位于 YANZHITI.app/ 下）：
// version.json 在 Contents/Resources/ 而非根 Resources/。
function macLayoutEntries(): Uint8Array[] {
  return [
    ...tarEntry("YANZHITI.app/", "", "5"),
    ...tarEntry("YANZHITI.app/Contents/", "", "5"),
    ...tarEntry("YANZHITI.app/Contents/Resources/", "", "5"),
    ...tarEntry("YANZHITI.app/Contents/MacOS/launcher", "MVMLAUNCHER"),
    ...tarEntry("YANZHITI.app/Contents/Resources/version.json", versionJson()),
  ];
}

describe("verifyPreparedUpdatePayload", () => {
  test("合法载荷通过校验", async () => {
    const result = await writeAndVerify(buildTar({}));
    expect(result).toEqual({ ok: true });
  });

  test("macOS 记录 + YANZHITI.app/ 布局通过校验（修复 0.2.5.0 误拦）", async () => {
    const result = await writeAndVerify(buildTar({ entries: macLayoutEntries() }), {
      platform: "macos",
    });
    expect(result).toEqual({ ok: true });
  });

  test("macOS 记录 + YANZHITI/ 布局被拒绝（平台与布局不匹配）", async () => {
    const result = await writeAndVerify(buildTar({}), { platform: "macos" });
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("YANZHITI.app");
  });

  test("win 记录 + YANZHITI.app/ 布局被拒绝（平台与布局不匹配）", async () => {
    const result = await writeAndVerify(buildTar({ entries: macLayoutEntries() }));
    expect(result.ok).toBe(false);
  });

  test("macOS 记录 + 越出 YANZHITI.app/ 的条目被拒绝", async () => {
    const entries = [
      ...tarEntry("OTHER/file.txt", "bad"),
      ...tarEntry("YANZHITI.app/Contents/Resources/version.json", versionJson()),
    ];
    const result = await writeAndVerify(buildTar({ entries }), { platform: "macos" });
    expect(result.ok).toBe(false);
  });

  test("被截断的包（缺结束块）被拒绝", async () => {
    const result = await writeAndVerify(buildTar({ withEnd: false }));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("截断");
  });

  test("条目数据超出文件末尾被拒绝", async () => {
    // 头部声称 1MB 数据，实际只写了头部
    const header = tarHeader("YANZHITI/bin/big.exe", 1024 * 1024);
    const result = await writeAndVerify(concat([header]));
    expect(result.ok).toBe(false);
  });

  test(".. 穿越路径被拒绝", async () => {
    const entries = [
      ...tarEntry("YANZHITI/../../evil.txt", "bad"),
      ...tarEntry("YANZHITI/Resources/version.json", versionJson()),
    ];
    const result = await writeAndVerify(buildTar({ entries }));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("..");
  });

  test("绝对路径被拒绝", async () => {
    const entries = [
      ...tarEntry("/abs/evil.txt", "bad"),
      ...tarEntry("YANZHITI/Resources/version.json", versionJson()),
    ];
    const result = await writeAndVerify(buildTar({ entries }));
    expect(result.ok).toBe(false);
  });

  test("越出顶层 YANZHITI/ 的条目被拒绝", async () => {
    const entries = [
      ...tarEntry("OTHER/file.txt", "bad"),
      ...tarEntry("YANZHITI/Resources/version.json", versionJson()),
    ];
    const result = await writeAndVerify(buildTar({ entries }));
    expect(result.ok).toBe(false);
  });

  test("符号链接类条目被拒绝", async () => {
    const entries = [
      ...tarEntry("YANZHITI/bin/launcher.exe", "../../somewhere", "2"),
      ...tarEntry("YANZHITI/Resources/version.json", versionJson()),
    ];
    const result = await writeAndVerify(buildTar({ entries }));
    expect(result.ok).toBe(false);
  });

  test("载荷 version.json 与记录身份不一致被拒绝", async () => {
    const entries = [
      ...tarEntry(
        "YANZHITI/Resources/version.json",
        JSON.stringify({ ...IDENTITY, version: "9.9.9" }),
      ),
    ];
    const result = await writeAndVerify(buildTar({ entries }));
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("version");
  });

  test("缺少 version.json 被拒绝", async () => {
    const entries = [...tarEntry("YANZHITI/bin/launcher.exe", "MVM")];
    const result = await writeAndVerify(buildTar({ entries }));
    expect(result.ok).toBe(false);
  });

  test("载荷路径越出数据目录被拒绝", async () => {
    ensureSelfExtractionDir(channelRoot);
    const record = makeRecord("C:\\Windows\\somewhere\\evil.tar");
    const result = await verifyPreparedUpdatePayload(channelRoot, record);
    expect(result.ok).toBe(false);
    if (!result.ok) expect(result.error).toContain("越出数据目录");
  });

  test("载荷文件不存在被拒绝", async () => {
    ensureSelfExtractionDir(channelRoot);
    const record = makeRecord(join(channelRoot, "self-extraction", "missing.tar"));
    const result = await verifyPreparedUpdatePayload(channelRoot, record);
    expect(result.ok).toBe(false);
  });
});

describe("loadPreparedUpdateRecord / discardPreparedUpdate", () => {
  test("记录缺失时返回 ok:false", () => {
    expect(loadPreparedUpdateRecord(channelRoot).ok).toBe(false);
  });

  test("记录存在时读取成功；discard 后记录与 tar 一并删除", async () => {
    ensureSelfExtractionDir(channelRoot);
    const tarPath = join(channelRoot, "self-extraction", "fixturehash.tar");
    writeFileSync(tarPath, buildTar({}));
    const recordPath = preparedUpdateRecordPath(channelRoot);
    writeFileSync(recordPath, JSON.stringify(makeRecord(tarPath)));

    const loaded = loadPreparedUpdateRecord(channelRoot);
    expect(loaded.ok).toBe(true);
    if (loaded.ok) {
      expect(loaded.record.version).toBe(IDENTITY.version);
      expect(await verifyPreparedUpdatePayload(channelRoot, loaded.record)).toEqual({ ok: true });
    }

    discardPreparedUpdate(channelRoot);
    expect(existsSync(recordPath)).toBe(false);
    expect(existsSync(tarPath)).toBe(false);
  });
});

describe("reconcileHelperResults", () => {
  function writeResult(name: string, result: HelperResultRecord): void {
    writeFileSync(join(channelRoot, name), JSON.stringify(result));
  }

  test("无结果文件返回空数组", () => {
    expect(reconcileHelperResults(channelRoot)).toEqual([]);
  });

  test("失败结果进入返回值并落 warn 日志", () => {
    writeResult(".electrobun-update-" + "a".repeat(32) + ".result.json", {
      transaction_id: "a".repeat(32),
      success: false,
      phase: "validating_payload",
      message: "InvalidUpdatePath",
      version: "0.1.4",
    });
    const failures = reconcileHelperResults(channelRoot);
    expect(failures).toHaveLength(1);
    expect(failures[0]?.result.phase).toBe("validating_payload");
    const logged = readAppLogsInMemory({ source: "update" });
    expect(logged.some((e) => e.event === "update.helper.result_failed")).toBe(true);
  });

  test("成功结果落 info 日志", () => {
    writeResult(".electrobun-update-" + "b".repeat(32) + ".result.json", {
      transaction_id: "b".repeat(32),
      success: true,
      phase: "complete",
      message: "complete",
      version: "0.1.3",
    });
    expect(reconcileHelperResults(channelRoot)).toEqual([]);
    const logged = readAppLogsInMemory({ source: "update" });
    expect(logged.some((e) => e.event === "update.helper.result")).toBe(true);
  });

  test("无法解析的结果文件不抛异常", () => {
    writeFileSync(
      join(channelRoot, ".electrobun-update-" + "d".repeat(32) + ".result.json"),
      "{oops",
    );
    const failures = reconcileHelperResults(channelRoot);
    expect(failures).toHaveLength(0);
    const logged = readAppLogsInMemory({ source: "update" });
    expect(logged.some((e) => e.event === "update.helper.result_unreadable")).toBe(true);
  });

  test("已对账的失败不会再报（消除每次启动重复通知）", () => {
    writeResult(".electrobun-update-" + "e".repeat(32) + ".result.json", {
      transaction_id: "e".repeat(32),
      success: false,
      phase: "validating_payload",
      message: "InvalidUpdatePath",
    });
    expect(reconcileHelperResults(channelRoot)).toHaveLength(1);
    const before = readAppLogsInMemory({ source: "update" }).filter(
      (e) => e.event === "update.helper.result_failed",
    ).length;
    expect(reconcileHelperResults(channelRoot)).toHaveLength(0);
    const after = readAppLogsInMemory({ source: "update" }).filter(
      (e) => e.event === "update.helper.result_failed",
    ).length;
    expect(after).toBe(before);
  });

  test("最新一次成功时不再拿旧失败提示用户", () => {
    writeResult(".electrobun-update-" + "1".repeat(32) + ".result.json", {
      transaction_id: "1".repeat(32),
      success: false,
      phase: "validating_payload",
      message: "InvalidUpdatePath",
    });
    writeResult(".electrobun-update-" + "2".repeat(32) + ".result.json", {
      transaction_id: "2".repeat(32),
      success: true,
      phase: "complete",
    });
    // Windows NTFS 的 mtime 粒度很粗（~15.6ms），两次连续 writeFileSync 会得到
    // 相同时间戳 → "谁是最新"随机翻转 → 并跑偶发红。这里用 utimesSync 显式钉住
    // 先后顺序，钉住的是"按 mtime 判最新"这个产品行为本身，不赌文件系统时钟。
    utimesSync(join(channelRoot, ".electrobun-update-" + "1".repeat(32) + ".result.json"), new Date(1_000_000), new Date(1_000_000));
    utimesSync(join(channelRoot, ".electrobun-update-" + "2".repeat(32) + ".result.json"), new Date(2_000_000), new Date(2_000_000));
    expect(reconcileHelperResults(channelRoot)).toHaveLength(0);
  });

  test("多个失败按时间倒序返回，首项才是最新", () => {
    writeResult(".electrobun-update-" + "3".repeat(32) + ".result.json", {
      transaction_id: "3".repeat(32),
      success: false,
      phase: "old",
    });
    writeResult(".electrobun-update-" + "4".repeat(32) + ".result.json", {
      transaction_id: "4".repeat(32),
      success: false,
      phase: "latest",
    });
    // 同上：显式钉 mtime，防止 NTFS 时间戳粒度让两次写入落在同一窗口。
    utimesSync(join(channelRoot, ".electrobun-update-" + "3".repeat(32) + ".result.json"), new Date(1_000_000), new Date(1_000_000));
    utimesSync(join(channelRoot, ".electrobun-update-" + "4".repeat(32) + ".result.json"), new Date(2_000_000), new Date(2_000_000));
    const failures = reconcileHelperResults(channelRoot);
    expect(failures[0]?.result.transaction_id).toBe("4".repeat(32));
  });
});

function concat(parts: Uint8Array[]): Uint8Array {
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let at = 0;
  for (const p of parts) {
    out.set(p, at);
    at += p.length;
  }
  return out;
}
