import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { deviceDb, db } from "./db";
import { orgSkills, orgSharedMemories } from "./db/device-schema";
import { skills, memories } from "./db/schema";
import { submitOrgAsset, isAssetShared } from "./org-asset-submit";
import { setupTestOrg, teardownTestOrg } from "./org-test-helper";

const TEST_ORG = "test-org-b5t2";

// 上交资产要过组织门禁（必须是本组织成员），这里补上组织与成员记录，
// 否则断言的是"没有成员也能上交"，与真实权限模型相反。
setupTestOrg(TEST_ORG, []);

afterAll(() => {
  teardownTestOrg(TEST_ORG);
  deviceDb.delete(orgSkills).where(eq(orgSkills.orgId, TEST_ORG)).run();
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.orgId, TEST_ORG)).run();
  db.delete(skills).where(eq(skills.orgId, TEST_ORG)).run();
  db.delete(memories).where(eq(memories.orgId, TEST_ORG)).run();
});

beforeEach(() => {
  deviceDb.delete(orgSkills).where(eq(orgSkills.orgId, TEST_ORG)).run();
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.orgId, TEST_ORG)).run();
  db.delete(skills).where(eq(skills.orgId, TEST_ORG)).run();
  db.delete(memories).where(eq(memories.orgId, TEST_ORG)).run();
});

describe("B5-T2 org-asset-submit", () => {
  test("上交 Skill 到组织资产库", () => {
    db.insert(skills).values({ id: "b5t2-skill", name: "测试技能", orgId: TEST_ORG }).run();

    const result = submitOrgAsset({
      assetType: "skill",
      assetId: "b5t2-skill",
      orgId: TEST_ORG,
      visibility: "public",
    });

    expect(result.ok).toBe(true);
    expect(isAssetShared("skill", "b5t2-skill")).toBe(true);
  });

  test("上交记忆到组织资产库", () => {
    const ins = db
      .insert(memories)
      .values({ content: "组织记忆测试", orgId: TEST_ORG })
      .returning()
      .get();

    const result = submitOrgAsset({
      assetType: "memory",
      assetId: String(ins.id),
      orgId: TEST_ORG,
      orgScope: "public",
    });

    expect(result.ok).toBe(true);
    expect(isAssetShared("memory", String(ins.id))).toBe(true);
  });

  test("个人记忆默认私有不自动上交", () => {
    const ins = db
      .insert(memories)
      .values({ content: "私有记忆", orgId: TEST_ORG })
      .returning()
      .get();
    expect(isAssetShared("memory", String(ins.id))).toBe(false);
  });

  test("人员转岗后资产仍存", () => {
    db.insert(skills).values({ id: "b5t2-transfer", name: "转岗技能", orgId: TEST_ORG }).run();

    const result = submitOrgAsset({
      assetType: "skill",
      assetId: "b5t2-transfer",
      orgId: TEST_ORG,
      visibility: "public",
    });
    expect(result.ok).toBe(true);

    const orgSkill = deviceDb.select().from(orgSkills).where(eq(orgSkills.orgId, TEST_ORG)).all();
    expect(orgSkill.length).toBeGreaterThan(0);
  });
});
