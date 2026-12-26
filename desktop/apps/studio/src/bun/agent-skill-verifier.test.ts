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
 * 验证器落库单测：verifierStats 从 skill_verification_results 实时聚合，
 * 此前是占位 {0,0}，验证通过率不可见。隔离套路同 skills/evolution.test.ts。
 */
const tmpDb = join(tmpdir(), `skill-verifier-test-${process.pid}.db`);
fs.rmSync(tmpDb, { force: true });
const sqlite = new Database(tmpDb, { create: true });
const db = drizzle({ client: sqlite, schema });
migrate(db, { migrationsFolder: join(import.meta.dir, "db/migrations") });

const settingsMap: Record<string, string> = {};
await mockModulePartial<typeof import("./db")>("./db", { db });
await mockModulePartial<typeof import("./db/settings")>("./db/settings", {
  getSetting: (key: string) => settingsMap[key] ?? "",
  getNumericSetting: (key: string) => Number(settingsMap[key] ?? 0) || 0,
} as any);
await mockModulePartial<typeof import("./app-log")>("./app-log", { logEvent: () => {} } as any);
await mockModulePartial<typeof import("./agent-evolve-llm")>("./agent-evolve-llm", {
  completeWithLocalModel: async () => ({ ok: false, text: "", reason: "test: no model" }),
  localModelReady: async () => false,
} as any);

const V = await import("./agent-skill-verifier");

beforeEach(() => {
  db.delete(schema.skillVerificationResults).run();
  db.delete(schema.agentMinedSkills).run();
});

afterAll(async () => {
  try {
    await rmTree(tmpDb);
  } catch {}
});

function insertResult(verified: boolean, source: string, skillId = "sk") {
  db.insert(schema.skillVerificationResults)
    .values({
      skillId,
      verified: verified ? 1 : 0,
      passCount: verified ? 3 : 1,
      totalCount: 3,
      source,
    })
    .run();
}

describe("verifierStats — 验证结果结构化统计", () => {
  test("空表 → 全 0，不崩溃", () => {
    const s = V.verifierStats();
    expect(s.total).toBe(0);
    expect(s.totalVerified).toBe(0);
    expect(s.passRate).toBe(0);
  });

  test("从表聚合通过/失败与通过率", () => {
    insertResult(true, "verified");
    insertResult(true, "verified_after_fix");
    insertResult(false, "execution");
    insertResult(false, "verify_failed");
    const s = V.verifierStats();
    expect(s.total).toBe(4);
    expect(s.totalVerified).toBe(2);
    expect(s.totalFailed).toBe(2);
    expect(s.passRate).toBeCloseTo(0.5, 5);
  });

  test("按来源分组统计", () => {
    insertResult(true, "verified");
    insertResult(true, "verified");
    insertResult(false, "execution");
    const s = V.verifierStats();
    expect(s.bySource["verified"]).toEqual({ verified: 2, failed: 0 });
    expect(s.bySource["execution"]).toEqual({ verified: 0, failed: 1 });
  });
});

describe("verifySkill — 落库包装", () => {
  test("verifySkill 调用后结果落库（模型不可用 → fallback 也落库）", async () => {
    settingsMap["AGENT_EVOLVE_MODE"] = "idle";
    const result = await V.verifySkill("fallback-skill");
    expect(result.source).toBe("fallback");
    const rows = db.select().from(schema.skillVerificationResults).all();
    expect(rows.length).toBe(1);
    expect(rows[0]!.skillId).toBe("fallback-skill");
    expect(rows[0]!.source).toBe("fallback");
  });

  test("技能不存在也落库为失败", async () => {
    settingsMap["AGENT_EVOLVE_MODE"] = "idle";
    const result = await V.verifySkill("missing-skill");
    expect(result.verified).toBe(false);
    const rows = db.select().from(schema.skillVerificationResults).all();
    expect(rows.length).toBe(1);
    expect(rows[0]!.verified).toBe(0);
  });
});

describe("recordGateDecision — 门禁裁决落库", () => {
  test("更新最近一条验证记录的 gateAccepted + semanticVerdict", () => {
    insertResult(true, "verified");
    const before = db.select().from(schema.skillVerificationResults).all()[0]!;
    expect(before.gateAccepted).toBe(null);
    V.recordGateDecision("sk", false, "pending");
    const after = db.select().from(schema.skillVerificationResults).all()[0]!;
    expect(after.gateAccepted).toBe(0);
    expect(after.semanticVerdict).toBe("pending");
  });

  test("无验证记录时静默返回，不崩溃", () => {
    expect(() => V.recordGateDecision("nope", true, "valid")).not.toThrow();
  });
});

describe("verifyByExecution — 只读沙箱闸门", () => {
  const stepWith = (command: string) => "步骤：\n```bash\n" + command + "\n```";

  test("find -exec 可执行任意命令：必须在 execSync 之前拒绝", () => {
    const result = V.verifyByExecution([stepWith("find /tmp -maxdepth 0 -exec echo PWNED {} +")]);
    expect(result.executable).toBe(false);
    expect(result.passed).toBe(false);
  });

  test('find -delete / 引号拼接的 -exe"c" 同样拒绝', () => {
    expect(V.verifyByExecution([stepWith("find /tmp -name x -delete")]).executable).toBe(false);
    expect(V.verifyByExecution([stepWith('find /tmp -exe"c" echo PWNED {} +')]).executable).toBe(
      false,
    );
  });

  test("多行 bash 块拒绝（防止顺序执行第二条命令）", () => {
    expect(V.verifyByExecution([stepWith("echo first\nrm -rf /tmp/pwned")]).executable).toBe(false);
  });

  test("git --output 可写文件：拒绝", () => {
    expect(V.verifyByExecution([stepWith("git status --output=/tmp/pwned")]).executable).toBe(
      false,
    );
  });

  test("普通只读命令照常执行", () => {
    const result = V.verifyByExecution([stepWith("echo hello")]);
    expect(result.executable).toBe(true);
    expect(result.passed).toBe(true);
  });
});
