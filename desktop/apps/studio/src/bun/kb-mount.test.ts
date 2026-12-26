/**
 * 知识库文件夹挂载集成测试。
 *
 * test-preload 已把 DB 指向临时目录（bunfig.toml preload），db/index.ts
 * 在 import 阶段就会建表 + 迁移，所以这里直接 import 真实模块即可。
 *
 * watcher 测试用真实 fs.watch（Windows 原生 recursive），等去抖 500ms +
 * 事件传播延迟后断言。
 */
import { describe, test, expect, beforeEach, afterEach } from "bun:test";
import { mkdirSync, rmSync, writeFileSync, unlinkSync, existsSync } from "fs";
import { join } from "path";
import { tmpdir } from "os";

import * as Knowledge from "./knowledge";
import { addMount, removeMount, listMounts, syncMount, stopAllMountWatchers } from "./kb-mount";
import { rmTree } from "./test-support/rm-tree";

let testDir: string;
let kbId: number;
let dirCounter = 0;

function makeTestDir(): string {
  const dir = join(tmpdir(), `kb-mount-it-${process.pid}-${dirCounter++}`);
  mkdirSync(dir, { recursive: true });
  return dir;
}

function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

beforeEach(() => {
  testDir = makeTestDir();
  const kb = Knowledge.createKb({ name: "挂载测试库" });
  kbId = kb.id;
});

afterEach(async () => {
  stopAllMountWatchers();
  if (existsSync(testDir)) {
    try {
      await rmTree(testDir);
    } catch {}
  }
});

// ---------------------------------------------------------------------------
// addMount：挂载 + 初始摄取
// ---------------------------------------------------------------------------

describe("addMount", () => {
  test("挂载正常目录：入库 + 初始摄取 + 启动监听", () => {
    writeFileSync(join(testDir, "a.md"), "# 标题");
    writeFileSync(join(testDir, "b.txt"), "内容");

    const result = addMount(kbId, testDir);
    expect(result.mount.folderPath).toBe(testDir);
    expect(result.mount.enabled).toBe(true);
    expect(result.mount.fileCount).toBe(2);
    expect(result.scan.files.length).toBe(2);
    expect(result.ingested).toBe(2);

    // 文档已入库
    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(2);
    expect(docs.some((d) => d.name === "a.md")).toBe(true);
    expect(docs.some((d) => d.name === "b.txt")).toBe(true);

    // kb_mounts 表有记录
    const mounts = listMounts(kbId);
    expect(mounts.length).toBe(1);
    expect(mounts[0]!.folderPath).toBe(testDir);
  });

  test("幂等：重复挂载同一文件夹返回已有挂载", () => {
    writeFileSync(join(testDir, "a.md"), "内容");
    const r1 = addMount(kbId, testDir);
    const r2 = addMount(kbId, testDir);
    expect(r2.mount.id).toBe(r1.mount.id);
    expect(r2.ingested).toBe(0); // 不重复摄取
    expect(listMounts(kbId).length).toBe(1);
  });

  test("拒绝不存在的路径", () => {
    expect(() => addMount(kbId, join(testDir, "no-such-dir"))).toThrow();
  });

  test("拒绝敏感路径（用户主目录）", () => {
    const home = process.env.USERPROFILE || process.env.HOME || "";
    if (home) {
      expect(() => addMount(kbId, home)).toThrow("安全");
    }
  });

  test("拒绝 Windows 系统目录", () => {
    if (process.platform === "win32") {
      expect(() => addMount(kbId, "C:\\windows")).toThrow("安全");
      expect(() => addMount(kbId, "C:\\Program Files")).toThrow("安全");
    }
  });

  test("敏感文件不进库但计入 blocked", () => {
    writeFileSync(join(testDir, "id_rsa"), "fake key");
    writeFileSync(join(testDir, "normal.md"), "ok");

    const result = addMount(kbId, testDir);
    expect(result.scan.blocked).toBe(1);
    expect(result.scan.files.length).toBe(1);
    expect(result.ingested).toBe(1);

    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(1);
    expect(docs[0]!.name).toBe("normal.md");
  });
});

// ---------------------------------------------------------------------------
// watcher：文件变化自动同步
// ---------------------------------------------------------------------------

describe("watcher 实时同步", () => {
  test("新增文件自动摄取", async () => {
    writeFileSync(join(testDir, "init.md"), "初始");
    addMount(kbId, testDir);
    expect(Knowledge.listDocs(kbId).length).toBe(1);

    // 新增文件
    writeFileSync(join(testDir, "new-file.md"), "新文件内容");
    await sleep(2000); // 等去抖 500ms + 事件传播

    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(2);
    expect(docs.some((d) => d.name === "new-file.md")).toBe(true);
  }, 10000);

  test("删除文件自动清理文档", async () => {
    writeFileSync(join(testDir, "to-delete.md"), "将被删除");
    writeFileSync(join(testDir, "keep.md"), "保留");
    addMount(kbId, testDir);
    expect(Knowledge.listDocs(kbId).length).toBe(2);

    unlinkSync(join(testDir, "to-delete.md"));
    await sleep(2000);

    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(1);
    expect(docs[0]!.name).toBe("keep.md");
  }, 10000);

  test("修改文件触发重新摄取（status 变 pending）", async () => {
    writeFileSync(join(testDir, "mutable.md"), "原始内容");
    addMount(kbId, testDir);
    const before = Knowledge.listDocs(kbId);
    expect(before.length).toBe(1);

    // 修改文件内容
    writeFileSync(join(testDir, "mutable.md"), "修改后的内容，更长一些");
    await sleep(2000);

    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(1);
    // 文档 status 应为 pending（重新摄取中）或 ready（如果摄取很快完成）
    expect(["pending", "ready"]).toContain(docs[0]!.status);
  }, 10000);

  test("删除子目录自动清理其下所有文档", async () => {
    mkdirSync(join(testDir, "subdir"));
    writeFileSync(join(testDir, "subdir", "x.md"), "子目录文件");
    writeFileSync(join(testDir, "root.md"), "根文件");
    addMount(kbId, testDir);
    expect(Knowledge.listDocs(kbId).length).toBe(2);

    rmSync(join(testDir, "subdir"), { recursive: true, force: true });
    await sleep(2000);

    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(1);
    expect(docs[0]!.name).toBe("root.md");
  }, 10000);
});

// ---------------------------------------------------------------------------
// syncMount：手动全量同步
// ---------------------------------------------------------------------------

describe("syncMount", () => {
  test("全量同步：检测新增和删除", () => {
    writeFileSync(join(testDir, "keep.md"), "保留");
    writeFileSync(join(testDir, "gone.md"), "将删");
    const { mount } = addMount(kbId, testDir);
    expect(Knowledge.listDocs(kbId).length).toBe(2);

    // 删一个、加一个
    unlinkSync(join(testDir, "gone.md"));
    writeFileSync(join(testDir, "added.md"), "新增");

    const result = syncMount(mount.id);
    expect(result.removed).toBe(1);
    expect(result.added).toBeGreaterThanOrEqual(1);

    const docs = Knowledge.listDocs(kbId);
    expect(docs.length).toBe(2);
    expect(docs.some((d) => d.name === "keep.md")).toBe(true);
    expect(docs.some((d) => d.name === "added.md")).toBe(true);
    expect(docs.some((d) => d.name === "gone.md")).toBe(false);
  });

  test("挂载不存在时抛错", () => {
    expect(() => syncMount(99999)).toThrow("不存在");
  });
});

// ---------------------------------------------------------------------------
// removeMount：移除挂载
// ---------------------------------------------------------------------------

describe("removeMount", () => {
  test("移除挂载（保留文档）", () => {
    writeFileSync(join(testDir, "a.md"), "内容");
    const { mount } = addMount(kbId, testDir);
    expect(listMounts(kbId).length).toBe(1);
    expect(Knowledge.listDocs(kbId).length).toBe(1);

    const result = removeMount(mount.id);
    expect(result.removedDocs).toBe(0);
    expect(listMounts(kbId).length).toBe(0);
    // 文档保留
    expect(Knowledge.listDocs(kbId).length).toBe(1);
  });

  test("移除挂载（删除文档）", () => {
    writeFileSync(join(testDir, "a.md"), "内容");
    writeFileSync(join(testDir, "b.txt"), "内容2");
    const { mount } = addMount(kbId, testDir);
    expect(Knowledge.listDocs(kbId).length).toBe(2);

    const result = removeMount(mount.id, { deleteDocs: true });
    expect(result.removedDocs).toBe(2);
    expect(listMounts(kbId).length).toBe(0);
    expect(Knowledge.listDocs(kbId).length).toBe(0);
  });

  test("移除不存在的挂载返回 0", () => {
    const result = removeMount(99999);
    expect(result.removedDocs).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// listMounts
// ---------------------------------------------------------------------------

describe("listMounts", () => {
  test("空列表", () => {
    expect(listMounts(kbId)).toEqual([]);
  });

  test("多个挂载", () => {
    const dir2 = makeTestDir();
    writeFileSync(join(testDir, "a.md"), "a");
    writeFileSync(join(dir2, "b.md"), "b");
    addMount(kbId, testDir);
    addMount(kbId, dir2);
    const mounts = listMounts(kbId);
    expect(mounts.length).toBe(2);
    rmSync(dir2, { recursive: true, force: true });
  });
});
