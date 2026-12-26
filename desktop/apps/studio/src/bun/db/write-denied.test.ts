import { describe, expect, test } from "bun:test";
import { chmodSync, mkdtempSync, rmSync, statSync, writeFileSync } from "fs";
import { tmpdir } from "os";
import { join } from "path";
import { Database } from "bun:sqlite";

import { diagnoseWriteDenied, explainWriteDenied, isReadonlyDbError } from "./write-denied";

/** DB-WRITE-DENIED-2/3 用的工作目录（每个用例自建临时目录，不共享状态）。 */
function makeTmpDir(): string {
  return mkdtempSync(join(tmpdir(), "write-denied-"));
}

describe("isReadonlyDbError", () => {
  // DB-WRITE-DENIED-1
  test("bun:sqlite 对 444 主库写入抛出的错误被识别为只读（真实消息防回归）", () => {
    const dir = makeTmpDir();
    try {
      const dbPath = join(dir, "a.db");
      const setup = new Database(dbPath, { create: true });
      setup.exec("PRAGMA journal_mode = WAL;");
      setup.exec("create table t(x text)");
      setup.close();
      chmodSync(dbPath, 0o444);
      try {
        const conn = new Database(dbPath); // 默认 READWRITE|CREATE
        expect(() => conn.exec("insert into t values ('x')")).toThrow();
        try {
          conn.exec("insert into t values ('x')");
        } catch (e) {
          expect(isReadonlyDbError(e)).toBe(true);
        }
        conn.close();
      } finally {
        chmodSync(dbPath, 0o644);
      }
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("其他错误与普通 Error 不误判", () => {
    expect(isReadonlyDbError(new Error("no such table: conversations"))).toBe(false);
    expect(isReadonlyDbError(new Error("UNIQUE constraint failed: conversations.id"))).toBe(false);
    expect(isReadonlyDbError(new Error("attempt to write a readonly database"))).toBe(true);
    expect(isReadonlyDbError({ code: "SQLITE_READONLY", message: "x" })).toBe(true);
    expect(isReadonlyDbError("字符串错误 attempt to write a readonly database")).toBe(true);
  });
});

describe("diagnoseWriteDenied", () => {
  // DB-WRITE-DENIED-2
  test("444 文件：报无写权限 + 八进制权限 + 属主", () => {
    const dir = makeTmpDir();
    const f = join(dir, "x.db");
    try {
      const f = join(dir, "x.db");
      writeFileSync(f, "x");
      chmodSync(f, 0o444);
      const d = diagnoseWriteDenied(f);
      expect(d).toContain(f);
      expect(d).toContain("无写权限");
      expect(d).toContain("444");
      expect(d).toContain("uid=");
    } finally {
      chmodSync(f, 0o644);
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("文件不存在：报文件不存在", () => {
    const dir = makeTmpDir();
    try {
      const d = diagnoseWriteDenied(join(dir, "missing.db"));
      expect(d).toContain("文件不存在");
      expect(d).toContain(join(dir, "missing.db"));
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("可写文件：报文件可写 + 指向进程锁/卷只读", () => {
    const dir = makeTmpDir();
    try {
      const f = join(dir, "ok.db");
      writeFileSync(f, "x");
      const d = diagnoseWriteDenied(f);
      expect(d).toContain("文件可写");
      expect(d).toContain("锁定");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });

  test("诊断不修改文件权限（防止静默改变外部状态）", () => {
    const dir = makeTmpDir();
    const f = join(dir, "ro.db");
    try {
      const f = join(dir, "ro.db");
      writeFileSync(f, "x");
      chmodSync(f, 0o444);
      diagnoseWriteDenied(f);
      expect(statSync(f).mode & 0o777).toBe(0o444);
    } finally {
      chmodSync(f, 0o644);
      rmSync(dir, { recursive: true, force: true });
    }
  });
});

describe("explainWriteDenied", () => {
  // DB-WRITE-DENIED-3
  test("返回的错误含路径与修复建议，cause 保留原始错误", () => {
    const dir = makeTmpDir();
    const f = join(dir, "x.db");
    try {
      const f = join(dir, "x.db");
      writeFileSync(f, "x");
      chmodSync(f, 0o444);
      const original = new Error("attempt to write a readonly database");
      const wrapped = explainWriteDenied(original, f, "createAgentSession");
      expect(wrapped.message).toContain("数据库写入被拒绝（文件只读）");
      expect(wrapped.message).toContain(f);
      expect(wrapped.message).toContain("重启应用");
      expect(wrapped.cause).toBe(original);
    } finally {
      chmodSync(f, 0o644);
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
