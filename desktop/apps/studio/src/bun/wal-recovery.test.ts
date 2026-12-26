import { describe, test, expect, afterAll } from "bun:test";
import { Database } from "bun:sqlite";
import { join } from "node:path";
import { mkdtempSync, existsSync, writeFileSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { recoverWalCheckpoint, recoverWalViaCopy } from "./wal-recovery";
import { rmTree } from "./test-support/rm-tree";

const tmpDir = mkdtempSync(join(tmpdir(), "wal-test-"));

afterAll(async () => {
  try {
    await rmTree(tmpDir);
  } catch {}
});

describe("T5 WAL Checkpoint 恢复", () => {
  test("无 WAL 文件时跳过", async () => {
    const dbPath = join(tmpDir, "no-wal.db");
    const db = new Database(dbPath);
    db.close();
    const r = await recoverWalCheckpoint(dbPath);
    expect(r.recovered).toBe(false);
    expect(r.reason).toContain("无 WAL");
  });

  test("存在 WAL 时 checkpoint 成功", async () => {
    const dbPath = join(tmpDir, "with-wal.db");
    const db = new Database(dbPath);
    db.exec("PRAGMA journal_mode = WAL;");
    db.exec("CREATE TABLE t (x int);");
    db.exec("INSERT INTO t VALUES (1);");
    expect(existsSync(`${dbPath}-wal`)).toBe(true);
    const r = await recoverWalCheckpoint(dbPath);
    expect(r.recovered).toBe(true);
    db.close();
  });

  test("WAL 损坏时不崩溃", async () => {
    const dbPath = join(tmpDir, "corrupt-wal.db");
    const db = new Database(dbPath);
    db.exec("PRAGMA journal_mode = WAL;");
    db.exec("CREATE TABLE t (x int);");
    db.exec("INSERT INTO t VALUES (1);");
    db.close();
    writeFileSync(`${dbPath}-wal`, "corrupt-data-padding-".repeat(100));
    const r = await recoverWalCheckpoint(dbPath);
    expect(r).toBeDefined();
    expect(typeof r.recovered).toBe("boolean");
  });

  test("空 WAL 文件跳过", async () => {
    const dbPath = join(tmpDir, "empty-wal.db");
    const db = new Database(dbPath);
    db.close();
    writeFileSync(`${dbPath}-wal`, "");
    const r = await recoverWalCheckpoint(dbPath);
    expect(r.recovered).toBe(false);
    expect(r.reason).toContain("空");
  });

  test("副本恢复：原位 checkpoint 失败时 WAL 数据不丢且主库被替换", async () => {
    const dbPath = join(tmpDir, "copy-recovery.db");
    const marker = join(tmpDir, "copy-recovery.inserted");
    // 用子进程被强杀模拟"进程被杀"：子进程提交事务后挂起等死，
    // kill() 走 TerminateProcess，SQLite 没机会 checkpoint —— 已提交的数据只存在于 WAL 里
    const child = Bun.spawn([
      process.execPath,
      "-e",
      `const { Database } = require("bun:sqlite");
const { writeFileSync } = require("fs");
const db = new Database(${JSON.stringify(dbPath)});
db.exec("PRAGMA journal_mode = WAL; PRAGMA wal_autocheckpoint = 0;");
db.exec("CREATE TABLE t (x int); INSERT INTO t VALUES (42);");
writeFileSync(${JSON.stringify(marker)}, "1");
setInterval(() => {}, 1e9);`,
    ]);
    while (!existsSync(marker)) await new Promise((r) => setTimeout(r, 50));
    child.kill();
    await child.exited;
    expect(existsSync(`${dbPath}-wal`)).toBe(true);

    const r = recoverWalViaCopy(dbPath);
    expect(r.ok).toBe(true);

    // 主库已包含原 WAL 里的数据，且下次启动不再需要恢复
    // （打开 WAL 库本身就会生成 0 字节 WAL，所以这里断言语义而不是文件不存在）
    // 测试修正：这里原本用 { readonly: true } 打开。SQLite 的只读连接无法为 WAL 库
    // 创建/附着 -shm 文件，对刚被 recoverWalViaCopy 替换过、暂无 -wal/-shm 的库会直接
    // 抛 SQLITE_CANTOPEN；产品运行时用 READWRITE|CREATE 打开不受影响。校验数据可读性
    // 用普通读写连接即可，不改变产品行为，只是测试自己的打开方式不对。
    const check = new Database(dbPath);
    expect(check.query("SELECT x FROM t").get()).toEqual({ x: 42 });
    check.close();
    const next = await recoverWalCheckpoint(dbPath);
    expect(next.recovered).toBe(false);
    // 原始（脏）文件保留为备份，可回滚
    const backupRoot = join(tmpDir, "db-backups");
    const backups = existsSync(backupRoot) ? readdirSync(backupRoot) : [];
    expect(backups.some((d) => d.startsWith("wal-recovery-"))).toBe(true);
  });
});
