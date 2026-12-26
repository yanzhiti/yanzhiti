import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { withInternalViewer } from "./org-access";
import { setupTestOrg, teardownTestOrg, TEST_MEMBER } from "./org-test-helper";
import { deviceDb, db } from "./db";
import { orgSharedMemories } from "./db/device-schema";
import { memories } from "./db/schema";
import { shareMemoryToOrg } from "./org-memory-sharing";
import { queryOrgMemory } from "./org-memory-retrieval";

const TEST_ORG = "test-org-b5t4";
const DEPT_A = "dept-a";

setupTestOrg(TEST_ORG, [DEPT_A]);

afterAll(() => {
  teardownTestOrg(TEST_ORG);
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.orgId, TEST_ORG)).run();
  db.delete(memories).where(eq(memories.orgId, TEST_ORG)).run();
});

beforeEach(() => {
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.orgId, TEST_ORG)).run();
  db.delete(memories).where(eq(memories.orgId, TEST_ORG)).run();
});

describe("B5-T4 org-memory-retrieval", () => {
  test("查询组织记忆返回按时间排序", () => {
    const ins1 = db
      .insert(memories)
      .values({ content: "记忆A", orgId: TEST_ORG })
      .returning()
      .get();
    shareMemoryToOrg({ memoryId: ins1.id, orgScope: "public", orgId: TEST_ORG });

    const ins2 = db
      .insert(memories)
      .values({ content: "记忆B", orgId: TEST_ORG })
      .returning()
      .get();
    shareMemoryToOrg({ memoryId: ins2.id, orgScope: "public", orgId: TEST_ORG });

    const results = withInternalViewer(TEST_MEMBER, () => queryOrgMemory({ orgId: TEST_ORG }));
    expect(results.length).toBeGreaterThanOrEqual(2);
    expect(results[0]!.createdAt).toBeGreaterThanOrEqual(results[1]!.createdAt);
  });

  test("按部门维度过滤", () => {
    const ins = db
      .insert(memories)
      .values({ content: "部门记忆", orgId: TEST_ORG })
      .returning()
      .get();
    shareMemoryToOrg({
      memoryId: ins.id,
      orgScope: "department",
      orgId: TEST_ORG,
      departmentId: DEPT_A,
    });

    const sameDept = withInternalViewer(TEST_MEMBER, () =>
      queryOrgMemory({ orgId: TEST_ORG, departmentId: DEPT_A }),
    );
    const otherDept = withInternalViewer(TEST_MEMBER, () =>
      queryOrgMemory({ orgId: TEST_ORG, departmentId: "dept-b" }),
    );

    expect(sameDept.length).toBeGreaterThan(0);
    expect(otherDept.length).toBe(0);
  });

  test("时间范围过滤", () => {
    const ins = db
      .insert(memories)
      .values({ content: "时间范围测试", orgId: TEST_ORG })
      .returning()
      .get();
    shareMemoryToOrg({ memoryId: ins.id, orgScope: "public", orgId: TEST_ORG });

    const recent = withInternalViewer(TEST_MEMBER, () => queryOrgMemory({ orgId: TEST_ORG, timeRangeDays: 1 }));
    expect(recent.length).toBeGreaterThan(0);

    const future = withInternalViewer(TEST_MEMBER, () => queryOrgMemory({ orgId: TEST_ORG, timeRangeDays: -1 }));
    expect(future.length).toBe(0);
  });

  test("带查询词时用 BM25 排序", () => {
    const ins1 = db
      .insert(memories)
      .values({ content: "TypeScript 类型推导", orgId: TEST_ORG })
      .returning()
      .get();
    shareMemoryToOrg({ memoryId: ins1.id, orgScope: "public", orgId: TEST_ORG });

    const ins2 = db
      .insert(memories)
      .values({ content: "Python 数据分析", orgId: TEST_ORG })
      .returning()
      .get();
    shareMemoryToOrg({ memoryId: ins2.id, orgScope: "public", orgId: TEST_ORG });

    const results = withInternalViewer(TEST_MEMBER, () =>
      queryOrgMemory({ query: "TypeScript", orgId: TEST_ORG }),
    );
    expect(results.length).toBeGreaterThan(0);
    expect(results[0]!.content).toContain("TypeScript");
  });
});
