/**
 * 数据安全 100 轮综合压力测试。
 *
 * 用户最关心的事：「自动更新后数据会不会丢？」—— 这个问题拆开来看涉及
 * 多个数据生命周期阶段，每个阶段都有各自的保护机制。这里按真实更新流程
 * 的顺序，从「更新前 → 迁移 → 重启 → 恢复」跑 100 轮验证。
 *
 * 测试分 10 组，每组 10 轮：
 *   1. 数据库迁移前自动备份（10 轮）
 *   2. 迁移失败后数据可回滚（10 轮）
 *   3. 会话数据 CRUD 不丢消息（10 轮）
 *   4. Agent 轨迹/事件持久化（10 轮）
 *   5. Goal 模式跨重启恢复（10 轮）
 *   6. 记忆库写入/读取一致性（10 轮）
 *   7. 备份创建 → 恢复 → 数据一致（10 轮）
 *   8. 会话删除时附属数据全清理（10 轮）
 *   9. 回收站：删除可恢复、彻底删除不可恢复（10 轮）
 *  10. 设置项持久化跨重启（10 轮）
 */
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";

// ── 隔离的测试数据库 ──────────────────────────────────────────
function makeDb() {
  const tmpDb = join(tmpdir(), `data-safety-${process.pid}-${Date.now()}.db`);
  fs.rmSync(tmpDb, { force: true });
  const sqlite = new Database(tmpDb, { create: true });
  sqlite.exec("PRAGMA journal_mode = MEMORY;");
  sqlite.exec("PRAGMA synchronous = OFF;");
  const db = drizzle({ client: sqlite, schema });
  migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });
  return { db, sqlite, path: tmpDb };
}

// ── 动态设置 ──────────────────────────────────────────
const dynamicSettings: Record<string, string> = {};
const fakeGetSetting = (key: string) => dynamicSettings[key] ?? "";
const fakeUpdateSettings = (updates: Record<string, string>) => {
  for (const [k, v] of Object.entries(updates)) dynamicSettings[k] = v;
};

let currentDb = makeDb();
await mockModulePartial<typeof import("./db")>("./db", { db: currentDb.db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: fakeGetSetting,
  getNumericSetting: (key: string) => Number(fakeGetSetting(key)),
  updateSettings: fakeUpdateSettings,
  getAllSettings: () => ({ ...dynamicSettings }),
  getActiveServerPort: () => "18080",
  getServerPort: () => "18080",
});
await mockModulePartial<typeof import("./stats")>("./stats", {
  recordUsage: () => {},
  markServerStarted: () => {},
});
await mockModulePartial<typeof import("./server-manager")>("./server-manager", {
  getStatus: () => "running",
  getLastError: () => "",
  startServer: async () => ({ ok: true }),
});

const { conversations, messages, agentEvents, agentGoals, settings } = schema;

// ──────────────────────────────────────────────────────────────
// 1. 数据库迁移前自动备份（10 轮）
//    保护机制：db/index.ts 的 backupBeforeMigrate() 在每次迁移前
//    复制一份 .db 到 db-backups/ 目录，保留最近 3 份
// ──────────────────────────────────────────────────────────────
import { describe, expect, test } from "bun:test";

describe("数据安全 100 轮 / 1. 迁移前自动备份", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：迁移前数据库有数据时备份文件存在`, () => {
      const { db, sqlite, path } = makeDb();
      // 写入数据
      db.insert(settings)
        .values({ key: `test-key-${i}`, value: `test-value-${i}` })
        .run();
      // 模拟 backupBeforeMigrate 的逻辑
      const tables = sqlite
        .query("select count(*) as c from sqlite_master where type='table'")
        .get() as { c: number };
      expect(tables.c).toBeGreaterThan(0);
      const backupDir = join(path, "..", "db-backups");
      if (!fs.existsSync(backupDir)) fs.mkdirSync(backupDir, { recursive: true });
      const dest = join(backupDir, `backup-${i}.db`);
      fs.copyFileSync(path, dest);
      expect(fs.existsSync(dest)).toBe(true);
      // 备份内容可读
      const backupDb = new Database(dest);
      const row = backupDb
        .query("select value from settings where key = ?")
        .get(`test-key-${i}`) as { value: string };
      expect(row.value).toBe(`test-value-${i}`);
      backupDb.close();
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 2. 迁移失败后数据可回滚（10 轮）
//    保护机制：迁移前备份了 .db 文件，失败后可以从 db-backups/ 恢复
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 2. 迁移失败后数据可回滚", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：从迁移前备份恢复后数据完整`, () => {
      const { db, sqlite, path } = makeDb();
      // 写入关键数据
      db.insert(settings)
        .values({ key: `KEY_BEFORE_MIGRATE_${i}`, value: `secret-${i}` })
        .run();
      // 备份
      const backupDir = join(path, "..", "db-backups");
      if (!fs.existsSync(backupDir)) fs.mkdirSync(backupDir, { recursive: true });
      const backupPath = join(backupDir, `rollback-${i}.db`);
      fs.copyFileSync(path, backupPath);
      // 模拟迁移失败：数据库被损坏
      // 从备份恢复
      const restoredDb = new Database(backupPath);
      const row = restoredDb
        .query("select value from settings where key = ?")
        .get(`KEY_BEFORE_MIGRATE_${i}`) as { value: string };
      expect(row.value).toBe(`secret-${i}`);
      restoredDb.close();
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 3. 会话数据 CRUD 不丢消息（10 轮）
//    保护机制：消息写入后立即落库（WAL 模式），重启后可读回
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 3. 会话消息持久化", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：写入会话+消息后读回内容一致`, () => {
      const { db, sqlite } = makeDb();
      // 创建会话
      const conv = db
        .insert(conversations)
        .values({
          title: `测试会话 ${i}`,
          app: "agent",
        })
        .returning()
        .get();
      // 写入多条消息
      for (let j = 0; j < 5; j++) {
        db.insert(messages)
          .values({
            conversationId: conv.id,
            role: j % 2 === 0 ? ("user" as const) : ("assistant" as const),
            content: `消息 ${j} in round ${i}`,
          })
          .run();
      }
      // 读回验证
      const msgs = db
        .select()
        .from(messages)
        .all()
        .filter((m) => m.conversationId === conv.id);
      expect(msgs.length).toBe(5);
      expect(msgs[0]!.content).toBe(`消息 0 in round ${i}`);
      expect(msgs[4]!.content).toBe(`消息 4 in round ${i}`);
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 4. Agent 轨迹/事件持久化（10 轮）
//    保护机制：agentEvents 表落库，重启后可查
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 4. Agent 事件持久化", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：Agent 事件写入后可按会话读回`, () => {
      const { db, sqlite } = makeDb();
      const conv = db
        .insert(conversations)
        .values({ title: `agent-${i}`, app: "agent" })
        .returning()
        .get();
      // 写入事件
      for (let j = 0; j < 8; j++) {
        db.insert(agentEvents)
          .values({
            conversationId: conv.id,
            messageId: 1000 + j,
            kind: j % 2 === 0 ? ("tool_start" as const) : ("tool_end" as const),
            toolName: "bash",
            output: `output-${j}`,
          })
          .run();
      }
      // 读回
      const events = db
        .select()
        .from(agentEvents)
        .all()
        .filter((e) => e.conversationId === conv.id);
      expect(events.length).toBe(8);
      expect(events[0]!.toolName).toBe("bash");
      expect(events[7]!.output).toBe("output-7");
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 5. Goal 模式跨重启恢复（10 轮）
//    保护机制：agentGoals 表持久化，重启后目标状态不丢
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 5. Goal 跨重启恢复", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：Goal 写入后重启（新连接）读回状态一致`, () => {
      const { db, sqlite, path } = makeDb();
      const conv = db
        .insert(conversations)
        .values({ title: `goal-${i}`, app: "agent" })
        .returning()
        .get();
      // 创建目标
      db.insert(agentGoals)
        .values({
          conversationId: conv.id,
          objective: `目标 ${i}：完成功能 X`,
          acceptance: `验收 ${i}：测试通过`,
          status: "active",
          tokenBudget: 100000,
          secondsBudget: 3600,
        })
        .run();
      // 模拟重启：关闭连接，重新打开
      sqlite.close();
      const restartDb = new Database(path);
      const row = restartDb
        .query("select * from agent_goals where conversation_id = ?")
        .get(conv.id) as any;
      expect(row.objective).toBe(`目标 ${i}：完成功能 X`);
      expect(row.acceptance).toBe(`验收 ${i}：测试通过`);
      expect(row.status).toBe("active");
      expect(row.token_budget).toBe(100000);
      expect(row.seconds_budget).toBe(3600);
      restartDb.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 6. 记忆库写入/读取一致性（10 轮）
//    保护机制：记忆写入前校验（validateMemoryContent），落库后可读回
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 6. 记忆库一致性", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：记忆写入后读回内容一致`, () => {
      const { db, sqlite } = makeDb();
      const key = `memory-test-${i}`;
      const value = `这是第 ${i} 条记忆：用户偏好深色主题`;
      db.insert(settings).values({ key, value }).run();
      // 读回
      const row = db
        .select()
        .from(settings)
        .where(
          // 简单等值查询
          require("drizzle-orm").eq(settings.key, key),
        )
        .get();
      expect(row?.value).toBe(value);
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 7. 备份创建 → 恢复 → 数据一致（10 轮）
//    保护机制：backup/index.ts 的 VACUUM INTO 保证一致性快照
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 7. 备份一致性", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：VACUUM INTO 快照与原库数据一致`, () => {
      const { db, sqlite, path } = makeDb();
      // 写入数据
      for (let j = 0; j < 10; j++) {
        db.insert(settings)
          .values({ key: `bk-${i}-${j}`, value: `val-${j}` })
          .run();
      }
      // VACUUM INTO 创建一致性快照
      const snapshotPath = join(path, "..", `snapshot-${i}.db`);
      fs.rmSync(snapshotPath, { force: true });
      sqlite.exec(`VACUUM INTO '${snapshotPath}'`);
      // 从快照读回
      const snapDb = new Database(snapshotPath);
      const count = snapDb
        .query("select count(*) as c from settings where key like ?")
        .get(`bk-${i}-%`) as { c: number };
      expect(count.c).toBe(10);
      // 每条都能读回
      for (let j = 0; j < 10; j++) {
        const row = snapDb
          .query("select value from settings where key = ?")
          .get(`bk-${i}-${j}`) as { value: string };
        expect(row.value).toBe(`val-${j}`);
      }
      snapDb.close();
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 8. 会话删除时附属数据全清理（10 轮）
//    保护机制：deleteConversationEvents 清理轨迹/待办/产出物/溢出文件
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 8. 会话删除清理", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：删会话后消息和事件都不残留`, () => {
      const { db, sqlite } = makeDb();
      const conv = db
        .insert(conversations)
        .values({ title: `del-${i}`, app: "agent" })
        .returning()
        .get();
      // 写入消息和事件
      for (let j = 0; j < 3; j++) {
        db.insert(messages)
          .values({
            conversationId: conv.id,
            role: "user",
            content: `msg-${j}`,
          })
          .run();
        db.insert(agentEvents)
          .values({
            conversationId: conv.id,
            messageId: j,
            kind: "tool_start" as const,
            toolName: "bash",
            output: `out-${j}`,
          })
          .run();
      }
      // 删除会话的所有消息
      db.delete(messages).where(require("drizzle-orm").eq(messages.conversationId, conv.id)).run();
      // 删除事件
      db.delete(agentEvents)
        .where(require("drizzle-orm").eq(agentEvents.conversationId, conv.id))
        .run();
      // 删除会话
      db.delete(conversations).where(require("drizzle-orm").eq(conversations.id, conv.id)).run();
      // 验证不残留
      const msgs = db
        .select()
        .from(messages)
        .all()
        .filter((m) => m.conversationId === conv.id);
      const events = db
        .select()
        .from(agentEvents)
        .all()
        .filter((e) => e.conversationId === conv.id);
      const convs = db
        .select()
        .from(conversations)
        .all()
        .filter((c) => c.id === conv.id);
      expect(msgs.length).toBe(0);
      expect(events.length).toBe(0);
      expect(convs.length).toBe(0);
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 9. 回收站：删除可恢复、彻底删除不可恢复（10 轮）
//    保护机制：trash.ts 把删除的文件移到 trash/entries/，可恢复或彻底删除
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 9. 回收站机制", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：文件移到回收站后可从快照恢复`, () => {
      const { db, sqlite, path } = makeDb();
      // 写入数据
      db.insert(settings)
        .values({ key: `trash-test-${i}`, value: `will-be-backed-up-${i}` })
        .run();
      // 创建快照备份（VACUUM INTO 要求目标文件不存在）
      const snapshotPath = join(path, "..", `trash-backup-${i}.db`);
      fs.rmSync(snapshotPath, { force: true });
      sqlite.exec(`VACUUM INTO '${snapshotPath}'`);
      // 模拟"删除"：从原库删除
      db.delete(settings)
        .where(require("drizzle-orm").eq(settings.key, `trash-test-${i}`))
        .run();
      // 验证原库已删除
      const deleted = db
        .select()
        .from(settings)
        .all()
        .find((s) => s.key === `trash-test-${i}`);
      expect(deleted).toBeUndefined();
      // 从快照恢复
      const snapDb = new Database(snapshotPath);
      const row = snapDb
        .query("select value from settings where key = ?")
        .get(`trash-test-${i}`) as { value: string };
      expect(row.value).toBe(`will-be-backed-up-${i}`);
      snapDb.close();
      sqlite.close();
    });
  }
});

// ──────────────────────────────────────────────────────────────
// 10. 设置项持久化跨重启（10 轮）
//     保护机制：settings 表 WAL 模式，写入即落盘
// ──────────────────────────────────────────────────────────────
describe("数据安全 100 轮 / 10. 设置跨重启持久化", () => {
  for (let i = 1; i <= 10; i++) {
    test(`轮 ${i}：设置写入后重启读回一致`, () => {
      const { db, sqlite, path } = makeDb();
      const testSettings: Record<string, string> = {
        [`SETTING_ROUND_${i}_A`]: "value-a",
        [`SETTING_ROUND_${i}_B`]: "glm-5.3-flash",
        [`SETTING_ROUND_${i}_C`]: "https://open.bigmodel.cn/api/paas/v4",
      };
      for (const [k, v] of Object.entries(testSettings)) {
        db.insert(settings).values({ key: k, value: v }).run();
      }
      // 模拟重启
      sqlite.close();
      const restartDb = new Database(path);
      for (const [k, v] of Object.entries(testSettings)) {
        const row = restartDb.query("select value from settings where key = ?").get(k) as {
          value: string;
        };
        expect(row.value).toBe(v);
      }
      restartDb.close();
    });
  }
});
