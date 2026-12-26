/**
 * KB 挂载 watcher 对账式同步的行为验证（规范见 docs/kb-mount-watch-reconcile-spec.md）。
 *
 * Bun macOS FSEvents 的 filename 会张冠李戴、子目录事件会整体丢失，无法在测试里
 * 稳定复现真实的内核事件错乱，所以这里用 mockModulePartial 把 fs.watch 换成可控的
 * 假 watcher：由测试精确注入「错乱事件流」，断言挂载内容仍与磁盘实况收敛。
 *
 * 其余 fs 能力保持真实（spread 真实模块），DB 走 test-preload 隔离的临时目录。
 */
import { describe, test, expect, beforeEach, afterEach } from "bun:test";
import { mkdirSync, rmSync, writeFileSync, existsSync } from "fs";
import { join } from "path";
import { tmpdir } from "os";

import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

// ---- 假 watcher：捕获每个挂载的事件回调，由测试驱动 ----
type WatchCallback = (eventType: string, filename: string | null) => void;
const callbacks = new Map<string, WatchCallback>();

const realFs = await import("fs");
let fakeWatchCalls = 0;
await mockModulePartial<typeof import("fs")>("fs", {
  watch: ((path: string, _opts: unknown, cb: WatchCallback) => {
    fakeWatchCalls++;
    callbacks.set(String(path), cb);
    return {
      on: () => {},
      close: () => {
        callbacks.delete(String(path));
      },
      ref: () => {},
      unref: () => {},
    };
  }) as unknown as typeof realFs.watch,
});

import * as Knowledge from "./knowledge";
import { addMount, removeMount, stopAllMountWatchers } from "./kb-mount";

let testDir: string;
let kbId: number;
let dirCounter = 0;

function makeTestDir(): string {
  const dir = join(tmpdir(), `kb-mount-rc-${process.pid}-${dirCounter++}`);
  mkdirSync(dir, { recursive: true });
  return dir;
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

/** 假装内核派发了一个 watcher 事件（文件名可以随意错乱）。 */
function fireWatcherEvent(mountFolder: string, filename: string | null): void {
  const cb = callbacks.get(mountFolder);
  if (cb) cb("rename", filename);
}

beforeEach(() => {
  process.env.KB_RECONCILE_INTERVAL_MS = "100000"; // 关掉周期兜底对单用例的干扰
  testDir = makeTestDir();
  const kb = Knowledge.createKb({ name: "对账测试库" });
  kbId = kb.id;
});

afterEach(async () => {
  stopAllMountWatchers();
  delete process.env.KB_RECONCILE_INTERVAL_MS;
  if (existsSync(testDir)) {
    try {
      await rmTree(testDir); // 清理门禁要求：测试清理统一走 rm-tree，不直接 rmSync
    } catch {}
  }
});

function docNames(): string[] {
  return Knowledge.listDocs(kbId)
    .filter((d) => d.kind === "file")
    .map((d) => d.name)
    .sort();
}

describe("watcher 对账式同步（不信任事件文件名）", () => {
  // WATCH-RECONCILE-1 + WATCH-RECONCILE-4
  // 复现 Bun FSEvents 真实故障形态：unlinkSync("a.md") 被报成已存在的 "b.md"，
  // 同时 addFileSync("c.md") 与删除事件全部丢失 —— 只来一个错乱事件。
  test("错乱事件（错报已有文件名）+ 事件丢失 → 对账后与磁盘实况一致", async () => {
    writeFileSync(join(testDir, "a.md"), "将被删除");
    writeFileSync(join(testDir, "b.md"), "保留");
    const { mount } = addMount(kbId, testDir);
    expect(docNames()).toEqual(["a.md", "b.md"]);

    // 磁盘实况：删 a.md、增 c.md；但 watcher 只报了一个错误的 "b.md" 事件
    rmSync(join(testDir, "a.md"), { force: true });
    writeFileSync(join(testDir, "c.md"), "新文件");
    fireWatcherEvent(testDir, "b.md");

    await sleep(900); // 去抖 500ms + 对账耗时
    expect(docNames()).toEqual(["b.md", "c.md"]);
    expect(mount.id).toBeGreaterThan(0);
  }, 10000);

  // WATCH-RECONCILE-1：filename 为 null 的事件同样只做触发器
  test("null 文件名事件也触发对账", async () => {
    writeFileSync(join(testDir, "base.md"), "基础");
    addMount(kbId, testDir);
    expect(docNames()).toEqual(["base.md"]);

    writeFileSync(join(testDir, "late.md"), "迟到的文件");
    fireWatcherEvent(testDir, null); // 真实 fs.watch 在某些平台会报 null

    await sleep(900);
    expect(docNames()).toEqual(["base.md", "late.md"]);
  }, 10000);

  // WATCH-RECONCILE-3：事件完全丢失时，周期兜底对账最终收敛
  test("事件整体丢失（子目录被删且零事件）→ 周期兜底收回", async () => {
    process.env.KB_RECONCILE_INTERVAL_MS = "300"; // 本挂载的兜底间隔（启动时读取）
    mkdirSync(join(testDir, "subdir"));
    writeFileSync(join(testDir, "subdir", "x.md"), "子目录文件");
    writeFileSync(join(testDir, "root.md"), "根文件");
    addMount(kbId, testDir);
    expect(docNames().length).toBe(2);

    // 我们控制的假 watcher 不派发任何事件，模拟 FSEvents 丢事件
    rmSync(join(testDir, "subdir"), { recursive: true, force: true });

    await sleep(1200); // ≥ 兜底间隔 300ms + 对账耗时
    expect(docNames()).toEqual(["root.md"]);
  }, 10000);

  // WATCH-RECONCILE-2：挂载目录整体消失时不抛、按 warn 处理
  test("目录已消失时对账不抛错", async () => {
    writeFileSync(join(testDir, "a.md"), "内容");
    const { mount } = addMount(kbId, testDir);
    rmSync(testDir, { recursive: true, force: true });
    fireWatcherEvent(testDir, "a.md");
    await sleep(900);
    // 不抛错、进程存活即为通过；文档保留原状
    expect(Knowledge.listDocs(kbId).length).toBe(1);
    expect(mount.id).toBeGreaterThan(0);
  }, 10000);
});
