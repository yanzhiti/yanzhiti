import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { withInternalViewer } from "./org-access";
import { setupTestOrg, teardownTestOrg, TEST_MEMBER } from "./org-test-helper";
import { deviceDb, db } from "./db";
import { orgSharedMemories } from "./db/device-schema";
import { memories } from "./db/schema";
import { shareMemoryToOrg, recallSharedMemory } from "./org-memory-sharing";
import { deleteMemory } from "./memory";
import { getGuestAccountId } from "./paths";

const TEST_ORG = "test-org-b3t4";
const DEPT_A = "dept-a";
const DEPT_B = "dept-b";

setupTestOrg(TEST_ORG, [DEPT_A, DEPT_B]);

afterAll(() => {
  teardownTestOrg(TEST_ORG);
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.orgId, TEST_ORG)).run();
  db.delete(memories).where(eq(memories.orgId, TEST_ORG)).run();
});

beforeEach(() => {
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.orgId, TEST_ORG)).run();
  db.delete(memories).where(eq(memories.orgId, TEST_ORG)).run();
});

describe("B3-T4 组织记忆共享", () => {
  test("标记记忆为组织共享", () => {
    const ins = db
      .insert(memories)
      .values({ content: "共享测试记忆", orgId: TEST_ORG })
      .returning()
      .get();

    const result = shareMemoryToOrg({
      memoryId: ins.id,
      orgScope: "public",
      orgId: TEST_ORG,
    });

    expect(result.ok).toBe(true);

    const updated = db.select().from(memories).where(eq(memories.id, ins.id)).get();
    expect(updated!.sharedToOrg).toBe(1);
    expect(updated!.orgScope).toBe("public");
    expect(updated!.sharedBy).toBe(getGuestAccountId());

    const shared = deviceDb
      .select()
      .from(orgSharedMemories)
      .where(eq(orgSharedMemories.orgId, TEST_ORG))
      .all();
    expect(shared.length).toBe(1);
    expect(shared[0]!.content).toBe("共享测试记忆");
  });

  test("跨用户召回共享记忆", () => {
    const ins = db
      .insert(memories)
      .values({ content: "TypeScript 泛型最佳实践", orgId: TEST_ORG })
      .returning()
      .get();

    shareMemoryToOrg({
      memoryId: ins.id,
      orgScope: "public",
      orgId: TEST_ORG,
    });

    const hits = withInternalViewer(TEST_MEMBER, () =>
      recallSharedMemory({ query: "TypeScript 泛型", orgId: TEST_ORG }),
    );

    expect(hits.length).toBeGreaterThan(0);
    expect(hits[0]!.content).toContain("TypeScript");
  });

  test("orgScope 过滤：department 同部门可见其他部门不可见", () => {
    const ins = db
      .insert(memories)
      .values({ content: "部门私有记忆内容", orgId: TEST_ORG })
      .returning()
      .get();

    shareMemoryToOrg({
      memoryId: ins.id,
      orgScope: "department",
      orgId: TEST_ORG,
      departmentId: DEPT_A,
    });

    const sameDept = withInternalViewer(TEST_MEMBER, () =>
      recallSharedMemory({ query: "部门", orgId: TEST_ORG, departmentId: DEPT_A }),
    );
    expect(sameDept.length).toBeGreaterThan(0);

    const otherDept = withInternalViewer(TEST_MEMBER, () =>
      recallSharedMemory({ query: "部门", orgId: TEST_ORG, departmentId: DEPT_B }),
    );
    expect(otherDept.length).toBe(0);
  });

  test("重新共享只留一份副本，且收窄范围立即生效（旧的 public 副本不能继续可见）", () => {
    const ins = db
      .insert(memories)
      .values({ content: "先公开后收窄的记忆", orgId: TEST_ORG })
      .returning()
      .get();

    shareMemoryToOrg({ memoryId: ins.id, orgScope: "public", orgId: TEST_ORG });
    shareMemoryToOrg({
      memoryId: ins.id,
      orgScope: "department",
      orgId: TEST_ORG,
      departmentId: DEPT_A,
    });

    const copies = deviceDb
      .select()
      .from(orgSharedMemories)
      .where(eq(orgSharedMemories.sourceMemoryId, ins.id))
      .all();
    expect(copies.length).toBe(1);
    expect(copies[0]!.orgScope).toBe("department");

    const otherDept = withInternalViewer(TEST_MEMBER, () =>
      recallSharedMemory({ query: "收窄", orgId: TEST_ORG, departmentId: DEPT_B }),
    );
    expect(otherDept.length).toBe(0);
  });

  test("个人记忆默认私有不自动共享", () => {
    const ins = db
      .insert(memories)
      .values({ content: "默认私有记忆", orgId: TEST_ORG })
      .returning()
      .get();

    const memory = db.select().from(memories).where(eq(memories.id, ins.id)).get();
    expect(memory!.sharedToOrg).toBe(0);
    expect(memory!.orgScope).toBeNull();

    const shared = deviceDb
      .select()
      .from(orgSharedMemories)
      .where(eq(orgSharedMemories.orgId, TEST_ORG))
      .all();
    expect(shared.length).toBe(0);
  });
});

describe("遗忘与组织共享副本", () => {
  test("高优先级：删除记忆时同步清理组织共享副本，遗忘的内容不再对外可见", () => {
    const ins = db
      .insert(memories)
      .values({ content: "用户要求忘掉的敏感约定", orgId: TEST_ORG })
      .returning()
      .get();
    const shared = shareMemoryToOrg({ memoryId: ins.id, orgScope: "public", orgId: TEST_ORG });
    expect(shared.ok).toBe(true);
    expect(
      deviceDb
        .select()
        .from(orgSharedMemories)
        .where(eq(orgSharedMemories.sourceMemoryId, ins.id))
        .all().length,
    ).toBe(1);

    expect(deleteMemory(ins.id)).toBe(true);

    const copies = deviceDb
      .select()
      .from(orgSharedMemories)
      .where(eq(orgSharedMemories.sourceMemoryId, ins.id))
      .all();
    expect(copies.length).toBe(0);
    const hits = withInternalViewer(TEST_MEMBER, () =>
      recallSharedMemory({ query: "忘掉的敏感约定", orgId: TEST_ORG }),
    );
    expect(hits.some((h) => h.content.includes("敏感约定"))).toBe(false);
  });
});
