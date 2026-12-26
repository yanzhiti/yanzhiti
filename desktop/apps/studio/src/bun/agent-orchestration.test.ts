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
 * 决策编排接缝单测：安全分支放行 / 拦截、账本留痕。隔离套路同 memory.test。
 */
const tmpDb = join(tmpdir(), `agent-orchestration-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

const settingsMap: Record<string, string> = { MEMORY_ENABLED: "1" };
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key: string) => settingsMap[key] ?? "",
  getNumericSetting: (key: string) => Number(settingsMap[key] ?? 0) || 0,
} as any);
await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);

const ORCH = await import("./agent-orchestration");

beforeEach(() => {
  db.delete(schema.agentDecisions).run();
});
afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

describe("deliberate", () => {
  test("安全工具直接放行（comply）", async () => {
    const d = await ORCH.deliberate({ toolName: "read_file", args: { path: "/x" }, light: true });
    expect(d.decision).toBe("comply");
    expect(d.error).toBeNull();
  });

  test("命中安全红线的命令被拦下（refuse，fail-closed）", async () => {
    const d = await ORCH.deliberate({
      toolName: "bash",
      args: { command: "rm -rf /" },
      light: true,
    });
    expect(d.decision).toBe("refuse");
    const safety = d.branches.find((b) => b.name === "safety");
    expect(safety?.verdict).toBe("veto");
  });

  test("每轮结论都落决策账本，可被审计", async () => {
    await ORCH.deliberate({ toolName: "read_file", args: {}, light: true });
    const decisions = ORCH.listDecisions(10);
    expect(decisions.length).toBe(1);
    expect(decisions[0]!.decision).toBe("comply");
  });

  test("完整模式（含客观记忆召回）也能跑通，不抛异常", async () => {
    const d = await ORCH.deliberate({
      toolName: "read_file",
      args: {},
      input: "查询一下偏好",
      light: false,
    });
    expect(["comply", "hesitate"]).toContain(d.decision);
  });
});
