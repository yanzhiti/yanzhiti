import { eq } from "drizzle-orm";
import { deviceDb, db } from "./db";
import { orgSkills, orgSkillVersions, type OrgSkillRow } from "./db/device-schema";
import { skills } from "./db/schema";
import { logEvent } from "./app-log";
import { assertOrgAccess, filterVisible, resolveViewerAccountId } from "./org-access";

export interface SubmitSkillToOrgRequest {
  skillId: string;
  visibility: "public" | "department" | "private";
  applicableConditions: string;
  orgId: string;
  departmentId: string;
}

export interface SubmitSkillToOrgResult {
  ok: boolean;
  orgSkillId?: string;
  error?: string;
}

export function submitSkillToOrg(req: SubmitSkillToOrgRequest): SubmitSkillToOrgResult {
  const accountId = resolveViewerAccountId();
  const access = assertOrgAccess({
    orgId: req.orgId,
    action: "org:write",
    scope: req.visibility,
    departmentId: req.departmentId,
    accountId,
  });
  if (!access.ok) return { ok: false, error: access.error };

  const skill = db.select().from(skills).where(eq(skills.id, req.skillId)).get();
  if (!skill) return { ok: false, error: `技能 ${req.skillId} 不存在` };

  // 同一个技能重复上交是"改这份组织资产的版本/可见范围"，不是再交一份新的。
  // 每次都新开 orgSkillId 会让旧的那份（可能还是 public）继续留在组织库里，
  // 收窄可见范围等于没生效，列表里还会出现同名多条。
  const previous = skill.orgSkillId
    ? deviceDb.select().from(orgSkills).where(eq(orgSkills.orgSkillId, skill.orgSkillId)).get()
    : undefined;
  const resubmit = previous && previous.orgId === req.orgId ? previous : undefined;
  const orgSkillId = resubmit ? resubmit.orgSkillId : `org-${req.skillId}-${Date.now()}`;
  const version = resubmit ? resubmit.version + 1 : 1;
  const content = JSON.stringify({
    name: skill.name,
    description: skill.description,
    tags: skill.tags,
    sourceType: skill.sourceType,
    sourceRef: skill.sourceRef,
  });

  try {
    if (resubmit) {
      deviceDb
        .update(orgSkills)
        .set({
          submittedBy: accountId,
          visibility: req.visibility,
          version,
          applicableConditions: req.applicableConditions,
          departmentId: req.departmentId,
        })
        .where(eq(orgSkills.orgSkillId, orgSkillId))
        .run();
    } else {
      deviceDb
        .insert(orgSkills)
        .values({
          orgSkillId,
          sourceSkillId: req.skillId,
          submittedBy: accountId,
          visibility: req.visibility,
          version,
          applicableConditions: req.applicableConditions,
          orgId: req.orgId,
          departmentId: req.departmentId,
        })
        .run();
    }

    deviceDb
      .insert(orgSkillVersions)
      .values({
        orgSkillId,
        version,
        content,
      })
      .run();

    db.update(skills)
      .set({
        orgVisibility: req.visibility,
        submittedBy: accountId,
        orgId: req.orgId,
        orgSkillId,
      })
      .where(eq(skills.id, req.skillId))
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "skills",
      event: "org_skill_submit_failed",
      message: `技能提交到组织失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { skillId: req.skillId, error: String(e) },
    });
    return { ok: false, error: String(e) };
  }

  return { ok: true, orgSkillId };
}

export interface ListOrgSkillsRequest {
  orgId: string;
  departmentId?: string;
  /** 兼容字段，已被忽略：身份只取本机 session，不接受前端传入。 */
  viewerAccountId?: string;
}

export interface OrgSkillView extends OrgSkillRow {
  canReuse: boolean;
}

export function listOrgSkills(req: ListOrgSkillsRequest): OrgSkillView[] {
  const accountId = resolveViewerAccountId();
  const rows = deviceDb.select().from(orgSkills).where(eq(orgSkills.orgId, req.orgId)).all();
  const visible = filterVisible(
    rows,
    { orgId: req.orgId, departmentId: req.departmentId, accountId },
    (r) => r.visibility as "public" | "department" | "project" | "private",
    (r) => r.submittedBy,
    (r) => ({ departmentId: r.departmentId }),
  );
  return visible.map((row) => ({
    ...row,
    canReuse: row.submittedBy !== accountId,
  }));
}

export interface ReuseOrgSkillRequest {
  orgSkillId: string;
  version?: number;
}

export interface ReuseOrgSkillResult {
  ok: boolean;
  skillId?: string;
  error?: string;
}

export function reuseOrgSkill(req: ReuseOrgSkillRequest): ReuseOrgSkillResult {
  const accountId = resolveViewerAccountId();

  const orgSkill = deviceDb
    .select()
    .from(orgSkills)
    .where(eq(orgSkills.orgSkillId, req.orgSkillId))
    .get();
  if (!orgSkill) return { ok: false, error: `组织技能 ${req.orgSkillId} 不存在` };
  const access = assertOrgAccess({
    orgId: orgSkill.orgId,
    action: "org:write",
    scope: orgSkill.visibility,
    departmentId: orgSkill.departmentId,
    accountId,
  });
  if (!access.ok) return { ok: false, error: access.error };

  const targetVersion = req.version ?? orgSkill.version;
  const versionRow = deviceDb
    .select()
    .from(orgSkillVersions)
    .where(eq(orgSkillVersions.orgSkillId, req.orgSkillId))
    .all()
    .sort((a, b) => b.version - a.version)
    .find((v) => v.version <= targetVersion);
  if (!versionRow) return { ok: false, error: `版本 ${targetVersion} 不存在` };

  const meta = JSON.parse(versionRow.content) as {
    name: string;
    description: string | null;
    tags: string;
    sourceType: string;
    sourceRef: string | null;
  };

  const skillId = `${req.orgSkillId}-reuse-${accountId}`;
  try {
    db.insert(skills)
      .values({
        id: skillId,
        name: meta.name,
        description: meta.description,
        sourceType: "manual",
        sourceRef: meta.sourceRef,
        tags: meta.tags,
        orgVisibility: "private",
        submittedBy: accountId,
        orgId: orgSkill.orgId,
        orgSkillId: req.orgSkillId,
      })
      .onConflictDoUpdate({
        target: skills.id,
        set: {
          name: meta.name,
          description: meta.description,
          updatedAt: Date.now(),
        },
      })
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "skills",
      event: "org_skill_reuse_failed",
      message: `复用组织技能失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { orgSkillId: req.orgSkillId, error: String(e) },
    });
    return { ok: false, error: String(e) };
  }

  return { ok: true, skillId };
}
