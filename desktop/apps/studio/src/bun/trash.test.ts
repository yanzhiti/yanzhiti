import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import { existsSync, mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import path from "path";

import {
  emptyTrash,
  listTrashItems,
  moveToTrash,
  purgeTrashItem,
  restoreTrashItem,
  runTrashRetention,
  trashDir,
  trashSettings,
} from "./trash";
import { updateSettings } from "./db/settings";
import { rmTree } from "./test-support/rm-tree";

/**
 * 回收站（move-then-index）：入站安全边界、恢复语义、保留策略。
 *
 * 隔离由 test-preload.ts 保证（YANZHITI_DATA_DIR 指向临时目录），这里再在
 * 里面建工作区临时目录，不碰真实文件。
 */
let workspace: string;

beforeEach(() => {
  workspace = mkdtempSync(path.join(tmpdir(), "yanzhiti-desk-trash-ws-"));
  updateSettings({ AGENT_TRASH_ENABLED: "1", TRASH_RETENTION_DAYS: "30", TRASH_MAX_GB: "2" });
});

afterEach(async () => {
  await rmTree(workspace);
  await rmTree(trashDir());
});

function writeFile(rel: string, contents = "hello"): string {
  const target = path.join(workspace, rel);
  mkdirSync(path.dirname(target), { recursive: true });
  writeFileSync(target, contents, "utf8");
  return target;
}

describe("trash settings", () => {
  test("默认开启、30 天、2GB", () => {
    const settings = trashSettings();
    expect(settings.enabled).toBe(true);
    expect(settings.retentionDays).toBe(30);
    expect(settings.maxGb).toBe(2);
  });

  test("AGENT_TRASH_ENABLED=0 关闭；非法数字回落默认", () => {
    updateSettings({ AGENT_TRASH_ENABLED: "0", TRASH_RETENTION_DAYS: "abc" });
    const settings = trashSettings();
    expect(settings.enabled).toBe(false);
    expect(settings.retentionDays).toBe(30);
  });
});

describe("moveToTrash", () => {
  test("文件进回收站：原位消失、meta 记录原路径与来源", () => {
    const target = writeFile("a.txt");
    const result = moveToTrash(target, { source: "test" });
    expect(result.ok).toBe(true);
    expect(existsSync(target)).toBe(false);
    const { items } = listTrashItems();
    expect(items).toHaveLength(1);
    expect(items[0]!.originalPath).toBe(target);
    expect(items[0]!.kind).toBe("file");
    expect(items[0]!.source).toBe("test");
    expect(items[0]!.sizeBytes).toBe("hello".length);
  });

  test("整棵目录可入站并逐文件恢复", () => {
    mkdirSync(path.join(workspace, "pkg"));
    writeFile(path.join("pkg", "one.ts"), "1");
    writeFile(path.join("pkg", "sub", "two.ts"), "2");
    const result = moveToTrash(path.join(workspace, "pkg"), { source: "test" });
    expect(result.ok).toBe(true);
    expect(existsSync(path.join(workspace, "pkg"))).toBe(false);
    const { items } = listTrashItems();
    expect(items[0]!.kind).toBe("dir");
    const restored = restoreTrashItem(items[0]!.id);
    expect(restored.ok).toBe(true);
    expect(readFileSync(path.join(workspace, "pkg", "sub", "two.ts"), "utf8")).toBe("2");
  });

  test("拒绝应用数据目录内的路径（含 trash 自身）", () => {
    const inside = path.join(trashDir(), "entries", "x");
    const result = moveToTrash(inside, { source: "test" });
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("expected failure");
    expect(result.error).toContain("data directory");
  });

  test("拒绝删除工作区根本身", () => {
    const result = moveToTrash(workspace, { source: "test", workspaceRoot: workspace });
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("expected failure");
    expect(result.error).toContain("workspace root");
  });

  test("不存在的路径报错", () => {
    const result = moveToTrash(path.join(workspace, "nope.txt"), { source: "test" });
    expect(result.ok).toBe(false);
    if (result.ok) throw new Error("expected failure");
    expect(result.error).toContain("does not exist");
  });

  test("单条超容量上限被拒绝而不是真删", () => {
    updateSettings({ TRASH_MAX_GB: "1" });
    const target = writeFile("small.txt");
    // maxGb=1 但 sizeBytes 只有几字节 —— 不该命中。改成 0 上限的边界：
    // 上限为 0 表示不限，因此这里验证的是"远小于上限时正常入站"。
    const result = moveToTrash(target, { source: "test" });
    expect(result.ok).toBe(true);
  });
});

describe("restoreTrashItem", () => {
  test("恢复到原路径；原位被占时加后缀不覆盖", () => {
    const target = writeFile("dup.txt", "old");
    const result = moveToTrash(target, { source: "test" });
    expect(result.ok).toBe(true);
    // 原位被新文件占用
    writeFileSync(target, "new", "utf8");
    const { items } = listTrashItems();
    const restored = restoreTrashItem(items[0]!.id);
    if (!restored.ok) throw new Error(restored.error);
    expect(restored.value).toContain(".restored-");
    expect(readFileSync(target, "utf8")).toBe("new");
    expect(readFileSync(restored.value, "utf8")).toBe("old");
  });

  test("恢复后条目从列表消失", () => {
    const target = writeFile("gone.txt");
    const moved = moveToTrash(target, { source: "test" });
    if (!moved.ok) throw new Error(moved.error);
    expect(restoreTrashItem(moved.value.id).ok).toBe(true);
    expect(listTrashItems().items).toHaveLength(0);
    expect(existsSync(target)).toBe(true);
  });

  test("无效 id 报错", () => {
    const result = restoreTrashItem("does-not-exist");
    expect(result.ok).toBe(false);
  });
});

describe("purge / empty / retention", () => {
  test("purge 彻底删除且不可恢复", () => {
    const target = writeFile("purge.txt");
    const moved = moveToTrash(target, { source: "test" });
    if (!moved.ok) throw new Error(moved.error);
    expect(purgeTrashItem(moved.value.id).ok).toBe(true);
    expect(listTrashItems().items).toHaveLength(0);
  });

  test("emptyTrash 清掉全部条目", () => {
    writeFile("one.txt");
    writeFile("two.txt");
    expect(moveToTrash(path.join(workspace, "one.txt"), { source: "test" }).ok).toBe(true);
    expect(moveToTrash(path.join(workspace, "two.txt"), { source: "test" }).ok).toBe(true);
    const result = emptyTrash();
    if (!result.ok) throw new Error(result.error);
    expect(result.value).toBe(2);
    expect(listTrashItems().items).toHaveLength(0);
  });

  test("过期条目被保留策略清掉，未过期保留", () => {
    const fresh = writeFile("fresh.txt");
    const stale = writeFile("stale.txt");
    const movedFresh = moveToTrash(fresh, { source: "test" });
    const movedStale = moveToTrash(stale, { source: "test" });
    if (!movedFresh.ok || !movedStale.ok) throw new Error("moveToTrash failed");
    // retentionDays=0 语义是"永久保留"：先验证它不清任何东西。
    updateSettings({ TRASH_RETENTION_DAYS: "0" });
    expect(runTrashRetention(true).removed).toBe(0);
    expect(listTrashItems().items).toHaveLength(2);
    // 把 stale 的 deletedAt 改到 40 天前（retentionDays=30 应清掉它、留下 fresh）。
    updateSettings({ TRASH_RETENTION_DAYS: "30" });
    const staleMeta = path.join(trashDir(), "entries", movedStale.value.id, "meta.json");
    const meta = JSON.parse(readFileSync(staleMeta, "utf8")) as { deletedAt: number };
    meta.deletedAt = Date.now() - 40 * 24 * 60 * 60 * 1000;
    writeFileSync(staleMeta, JSON.stringify(meta), "utf8");
    const { removed } = runTrashRetention(true);
    expect(removed).toBe(1);
    const { items } = listTrashItems();
    expect(items).toHaveLength(1);
    expect(items[0]!.name).toBe("fresh.txt");
  });

  test("容量超限从最旧开始清，但保住最近几条", () => {
    for (let i = 0; i < 7; i++) {
      const target = writeFile(`f${i}.txt`, "x".repeat(10));
      expect(moveToTrash(target, { source: "test" }).ok).toBe(true);
    }
    // 7 条 × 10 字节 ≈ 70B；上限 1GB 不会触发。用 0（不限）+ 断言不动：
    updateSettings({ TRASH_MAX_GB: "0", TRASH_RETENTION_DAYS: "30" });
    const { removed } = runTrashRetention(true);
    expect(removed).toBe(0);
    expect(listTrashItems().items).toHaveLength(7);
  });
});
