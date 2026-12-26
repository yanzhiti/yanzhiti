import { afterAll, beforeEach, describe, expect, test } from "bun:test";
import { Database } from "bun:sqlite";
import { drizzle } from "drizzle-orm/bun-sqlite";
import { migrate } from "drizzle-orm/bun-sqlite/migrator";
import { tmpdir } from "os";
import { join } from "path";
import * as fs from "fs";

import * as schema from "./db/schema";
import { mockModulePartial } from "./test-mocks";
import { rmTree } from "./test-support/rm-tree";

/**
 * 会话工作区解析（agent-workspace.ts）单测。
 *
 * 记忆丢失审计 P0-1 的配套验证：chat 与 agent 两条路径的记忆召回都拿
 * workspaceForConversation 的结果当 scope —— 抽成独立模块后，两条路径
 * 必然解析出同一个字符串。这里锁住解析行为本身。
 *
 * 与 memory.test 同款隔离：临时库 + mock ./db、./db/settings，不碰真实数据目录。
 */

const tmpDb = join(tmpdir(), `agent-workspace-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

const settingsMap: Record<string, string> = { AGENT_WORKSPACE: "" };
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key) => settingsMap[key] ?? "",
  getNumericSetting: (key) => Number(settingsMap[key] ?? 0) || 0,
  updateSettings: (patch) => Object.assign(settingsMap, patch),
  getAllSettings: () => ({ ...settingsMap }),
  getActiveServerPort: () => "18080",
});

const WS = await import("./agent-workspace");
const { conversations } = await import("./db/schema");

function addConversation(workspace: string | null): number {
  return db
    .insert(conversations)
    .values({ title: "t", app: "chat", workspace })
    .returning({ id: conversations.id })
    .get()!.id;
}

beforeEach(() => {
  db.delete(conversations).run();
  settingsMap.AGENT_WORKSPACE = "";
});

afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("workspaceForConversation（chat/agent 记忆 scope 的共同来源）", () => {
  test("会话自己指定了工作区：直接用（目录不存在时确保存在）", () => {
    const dir = join(tmpdir(), `ws-test-${process.pid}`, "custom");
    const id = addConversation(dir);
    expect(WS.workspaceForConversation(id)).toBe(dir);
  });

  test("会话没指定：回落到 AGENT_WORKSPACE 设置", () => {
    const configured = join(tmpdir(), `ws-test-${process.pid}`, "configured");
    settingsMap.AGENT_WORKSPACE = configured;
    const id = addConversation(null);
    expect(WS.workspaceForConversation(id)).toBe(configured);
  });

  test("会话不存在（旧库/已删）：同样回落到全局设置", () => {
    const configured = join(tmpdir(), `ws-test-${process.pid}`, "configured-2");
    settingsMap.AGENT_WORKSPACE = configured;
    expect(WS.workspaceForConversation(99999)).toBe(configured);
  });
});
