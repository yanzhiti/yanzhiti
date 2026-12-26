import { describe, expect, test } from "bun:test";

import { mockModulePartial } from "../test-mocks";

/**
 * DB-WRITE-DENIED-4：createAgentSession 在账号库写失败时的错误增强与透传。
 *
 * 真实故障（2026-12-07 17:56）：账号库主文件在 OS 层失去写权限，WAL 模式下
 * `INSERT INTO conversations` 抛 `attempt to write a readonly database`，裸错误直透
 * UI、无日志。规范见 docs/db-write-denied-guard-spec.md。
 *
 * 用 mockModulePartial 在 db 模块边界注入错误：444 主库无法稳定复现（已打开的 WAL
 * 连接 append 只写 -wal 文件，不碰主库；auto-checkpoint 失败对 commit 是静默的），
 * 线上报错发生在「新连接需要写主库恢复 WAL」的场景，进程内不可重放。
 */
const real = await import("../db");
let pendingError: Error | null = null;
const throwingDb = new Proxy(real.db, {
  get(target, prop, receiver) {
    if (prop === "insert" && pendingError) {
      return () => {
        throw pendingError;
      };
    }
    return Reflect.get(target, prop, receiver);
  },
});
await mockModulePartial<typeof import("../db")>("./db", {
  db: throwingDb,
});
const Agent = await import("../agent");

describe("createAgentSession 只读库增强报错", () => {
  test("只读错误 → 含路径与修复建议的增强错误，cause 保留原始错误", () => {
    pendingError = new Error("attempt to write a readonly database");
    try {
      expect(() => Agent.createAgentSession({})).toThrow(/数据库写入被拒绝（文件只读）/);
      expect(() => Agent.createAgentSession({})).toThrow(real.getActiveAccountDbPath());
      expect(() => Agent.createAgentSession({})).toThrow(/重启应用/);
      try {
        Agent.createAgentSession({});
      } catch (e) {
        expect((e as { cause?: unknown }).cause).toBe(pendingError);
      }
    } finally {
      pendingError = null;
    }
  });

  test("非只读错误原样透传（消息不变、不包壳）", () => {
    pendingError = new Error("no such table: conversations");
    try {
      expect(() => Agent.createAgentSession({})).toThrow("no such table: conversations");
    } finally {
      pendingError = null;
    }
  });

  test("无错误时正常建会话（注入代理不改变正常路径）", () => {
    const session = Agent.createAgentSession({ title: "write-denied-回归" });
    expect(session.id).toBeGreaterThan(0);
    expect(session.title).toBe("write-denied-回归");
  });
});
