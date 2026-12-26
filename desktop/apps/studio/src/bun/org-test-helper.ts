/**
 * 组织能力单测辅助：建组织 + 登记成员，供 org-* 测试复用。
 *
 * 这里直接写设备库，不通过 createOrg / addOrgMember——后者带角色门禁，
 * 测试夹具不该依赖被测逻辑本身。
 */
import { and, eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgMembers, orgs, orgUnits } from "./db/device-schema";
import { getGuestAccountId } from "./paths";

/** 测试用成员账号（不是真实账号，只用于身份覆盖）。 */
export const TEST_MEMBER = "test-member-account";
export const TEST_OTHER_DEPT_MEMBER = "test-other-dept-member";

/** 建组织并把 guest 设为 owner，另加两个 member 供可见性测试。 */
export function setupTestOrg(orgId: string, depts: string[] = []): void {
  deviceDb
    .insert(orgs)
    .values({ orgId, name: `测试组织 ${orgId}`, source: "local", createdBy: getGuestAccountId() })
    .onConflictDoUpdate({ target: orgs.orgId, set: { name: `测试组织 ${orgId}` } })
    .run();

  const rows = [
    { accountId: getGuestAccountId(), role: "owner" as const, departmentId: "" },
    { accountId: TEST_MEMBER, role: "member" as const, departmentId: depts[0] ?? "" },
    { accountId: TEST_OTHER_DEPT_MEMBER, role: "member" as const, departmentId: depts[1] ?? "" },
  ];
  for (const row of rows) {
    deviceDb
      .insert(orgMembers)
      .values({
        memberId: `${orgId}:${row.accountId}`,
        orgId,
        accountId: row.accountId,
        role: row.role,
        departmentId: row.departmentId,
        status: "active",
      })
      .onConflictDoUpdate({
        target: orgMembers.memberId,
        set: { role: row.role, departmentId: row.departmentId, status: "active" },
      })
      .run();
  }

  for (const dept of depts) {
    deviceDb
      .insert(orgUnits)
      .values({ unitId: `${orgId}:department:${dept}`, orgId, type: "department", name: dept })
      .onConflictDoNothing()
      .run();
  }
}

/** 清理测试组织及全部附属记录（幂等）。 */
export function teardownTestOrg(orgId: string): void {
  deviceDb.delete(orgMembers).where(eq(orgMembers.orgId, orgId)).run();
  deviceDb.delete(orgUnits).where(eq(orgUnits.orgId, orgId)).run();
  deviceDb.delete(orgs).where(eq(orgs.orgId, orgId)).run();
}

/** 供断言用：某账号的部门归属。 */
export function memberDepartment(orgId: string, accountId: string): string {
  const row = deviceDb
    .select()
    .from(orgMembers)
    .where(and(eq(orgMembers.orgId, orgId), eq(orgMembers.accountId, accountId)))
    .get();
  return row?.departmentId ?? "";
}
