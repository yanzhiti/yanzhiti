import { describe, test, expect, beforeEach, afterAll } from "bun:test";
import { eq } from "drizzle-orm";
import { withInternalViewer } from "./org-access";
import { setupTestOrg, teardownTestOrg, TEST_MEMBER } from "./org-test-helper";
import { deviceDb, db } from "./db";
import { orgSkills, orgSkillVersions } from "./db/device-schema";
import { skills } from "./db/schema";
import { submitSkillToOrg, listOrgSkills, reuseOrgSkill } from "./org-skill-library";

const TEST_ORG = "test-org-b3t2";
const TEST_DEPT_A = "dept-a";
const TEST_DEPT_B = "dept-b";

setupTestOrg(TEST_ORG, [TEST_DEPT_A, TEST_DEPT_B]);

afterAll(() => {
  teardownTestOrg(TEST_ORG);
  deviceDb.delete(orgSkills).where(eq(orgSkills.orgId, TEST_ORG)).run();
  deviceDb.delete(orgSkillVersions).run();
  db.delete(skills).where(eq(skills.orgId, TEST_ORG)).run();
});

beforeEach(() => {
  deviceDb.delete(orgSkills).where(eq(orgSkills.orgId, TEST_ORG)).run();
  db.delete(skills).where(eq(skills.orgId, TEST_ORG)).run();
});

describe("B3-T2 组织技能库", () => {
  test("上交技能到组织库", () => {
    const skillId = "b3t2-submit-test";
    db.insert(skills).values({ id: skillId, name: "测试技能A" }).run();

    const result = submitSkillToOrg({
      skillId,
      visibility: "public",
      applicableConditions: "通用场景",
      orgId: TEST_ORG,
      departmentId: TEST_DEPT_A,
    });

    expect(result.ok).toBe(true);
    expect(result.orgSkillId).toBeTruthy();

    const orgSkill = deviceDb
      .select()
      .from(orgSkills)
      .where(eq(orgSkills.orgSkillId, result.orgSkillId!))
      .get();
    expect(orgSkill).toBeTruthy();
    expect(orgSkill!.visibility).toBe("public");
    expect(orgSkill!.applicableConditions).toBe("通用场景");

    const version = deviceDb
      .select()
      .from(orgSkillVersions)
      .where(eq(orgSkillVersions.orgSkillId, result.orgSkillId!))
      .get();
    expect(version).toBeTruthy();
    expect(version!.version).toBe(1);

    const updatedSkill = db.select().from(skills).where(eq(skills.id, skillId)).get();
    expect(updatedSkill!.orgVisibility).toBe("public");
    expect(updatedSkill!.orgSkillId).toBe(result.orgSkillId!);

    db.delete(skills).where(eq(skills.id, skillId)).run();
  });

  test("按可见性过滤：public 全可见", () => {
    const skillId = "b3t2-public-skill";
    db.insert(skills).values({ id: skillId, name: "公开技能" }).run();

    submitSkillToOrg({
      skillId,
      visibility: "public",
      applicableConditions: "",
      orgId: TEST_ORG,
      departmentId: TEST_DEPT_A,
    });

    const list = withInternalViewer(TEST_MEMBER, () => listOrgSkills({ orgId: TEST_ORG }));
    expect(list.length).toBe(1);
    expect(list[0]!.visibility).toBe("public");
    expect(list[0]!.canReuse).toBe(true);

    db.delete(skills).where(eq(skills.id, skillId)).run();
  });

  test("按可见性过滤：department 同部门可见其他部门不可见", () => {
    const skillId = "b3t2-dept-skill";
    db.insert(skills).values({ id: skillId, name: "部门技能" }).run();

    submitSkillToOrg({
      skillId,
      visibility: "department",
      applicableConditions: "",
      orgId: TEST_ORG,
      departmentId: TEST_DEPT_A,
    });

    const sameDept = withInternalViewer(TEST_MEMBER, () =>
      listOrgSkills({ orgId: TEST_ORG, departmentId: TEST_DEPT_A }),
    );
    expect(sameDept.length).toBe(1);

    const otherDept = withInternalViewer(TEST_MEMBER, () =>
      listOrgSkills({ orgId: TEST_ORG, departmentId: TEST_DEPT_B }),
    );
    expect(otherDept.length).toBe(0);

    db.delete(skills).where(eq(skills.id, skillId)).run();
  });

  test("重复上交是升版本并收窄可见范围，不在组织库里留第二份", () => {
    const skillId = "b3t2-resubmit";
    db.insert(skills).values({ id: skillId, name: "改范围的技能" }).run();

    const first = submitSkillToOrg({
      skillId,
      visibility: "public",
      applicableConditions: "",
      orgId: TEST_ORG,
      departmentId: "",
    });
    expect(first.ok).toBe(true);
    const second = submitSkillToOrg({
      skillId,
      visibility: "department",
      applicableConditions: "只在 A 部门用",
      orgId: TEST_ORG,
      departmentId: TEST_DEPT_A,
    });
    expect(second.ok).toBe(true);
    expect(second.orgSkillId).toBe(first.orgSkillId!);

    const rows = deviceDb.select().from(orgSkills).where(eq(orgSkills.orgId, TEST_ORG)).all();
    expect(rows.length).toBe(1);
    expect(rows[0]!.visibility).toBe("department");
    expect(rows[0]!.version).toBe(2);
    expect(rows[0]!.applicableConditions).toBe("只在 A 部门用");

    const versions = deviceDb
      .select()
      .from(orgSkillVersions)
      .where(eq(orgSkillVersions.orgSkillId, first.orgSkillId!))
      .all();
    expect(versions.map((v) => v.version).sort()).toEqual([1, 2]);

    // 旧的 public 版本不能再让 B 部门看到。
    const otherDept = withInternalViewer(TEST_MEMBER, () =>
      listOrgSkills({ orgId: TEST_ORG, departmentId: TEST_DEPT_B }),
    );
    expect(otherDept.length).toBe(0);

    db.delete(skills).where(eq(skills.id, skillId)).run();
  });

  test("复用组织技能到个人", () => {
    const skillId = "b3t2-reuse-source";
    db.insert(skills).values({ id: skillId, name: "可复用技能" }).run();

    const submitResult = submitSkillToOrg({
      skillId,
      visibility: "public",
      applicableConditions: "",
      orgId: TEST_ORG,
      departmentId: TEST_DEPT_A,
    });
    expect(submitResult.ok).toBe(true);

    const reuseResult = reuseOrgSkill({ orgSkillId: submitResult.orgSkillId! });
    expect(reuseResult.ok).toBe(true);
    expect(reuseResult.skillId).toBeTruthy();

    const reused = db.select().from(skills).where(eq(skills.id, reuseResult.skillId!)).get();
    expect(reused).toBeTruthy();
    expect(reused!.name).toBe("可复用技能");
    expect(reused!.orgSkillId).toBe(submitResult.orgSkillId!);

    db.delete(skills).where(eq(skills.id, skillId)).run();
    db.delete(skills).where(eq(skills.id, reuseResult.skillId!)).run();
  });

  test("个人沉淀新 Skill 默认私有不自动上交", () => {
    const skillId = "b3t2-default-private";
    db.insert(skills).values({ id: skillId, name: "新沉淀技能" }).run();

    const skill = db.select().from(skills).where(eq(skills.id, skillId)).get();
    expect(skill!.orgVisibility).toBe("private");
    expect(skill!.submittedBy).toBeNull();
    expect(skill!.orgSkillId).toBeNull();

    const orgList = withInternalViewer(TEST_MEMBER, () => listOrgSkills({ orgId: TEST_ORG }));
    expect(orgList.length).toBe(0);

    db.delete(skills).where(eq(skills.id, skillId)).run();
  });
});
