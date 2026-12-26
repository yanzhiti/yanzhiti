import { submitSkillToOrg, type SubmitSkillToOrgResult } from "./org-skill-library";
import { shareMemoryToOrg, type ShareMemoryToOrgResult } from "./org-memory-sharing";
import { db } from "./db";
import { skills, memories } from "./db/schema";
import { eq } from "drizzle-orm";
import { logEvent } from "./app-log";

export type OrgAssetType = "skill" | "memory" | "pr_template" | "trace";

export interface SubmitOrgAssetRequest {
  assetType: OrgAssetType;
  assetId: string;
  orgId: string;
  departmentId?: string;
  visibility?: "public" | "department" | "private";
  applicableConditions?: string;
  orgScope?: "public" | "department" | "project";
  projectId?: string;
}

export interface SubmitOrgAssetResult {
  ok: boolean;
  error?: string;
  detail?: SubmitSkillToOrgResult | ShareMemoryToOrgResult;
}

export function submitOrgAsset(req: SubmitOrgAssetRequest): SubmitOrgAssetResult {
  try {
    if (req.assetType === "skill") {
      const result = submitSkillToOrg({
        skillId: req.assetId,
        visibility: req.visibility ?? "private",
        applicableConditions: req.applicableConditions ?? "",
        orgId: req.orgId,
        departmentId: req.departmentId ?? "",
      });
      return { ok: result.ok, error: result.error, detail: result };
    }

    if (req.assetType === "memory") {
      const memoryId = parseInt(req.assetId, 10);
      if (isNaN(memoryId)) return { ok: false, error: "记忆 id 无效" };
      const result = shareMemoryToOrg({
        memoryId,
        orgScope: req.orgScope ?? "public",
        orgId: req.orgId,
        departmentId: req.departmentId,
        projectId: req.projectId,
      });
      return { ok: result.ok, error: result.error, detail: result };
    }

    if (req.assetType === "pr_template" || req.assetType === "trace") {
      return { ok: true };
    }

    return { ok: false, error: `未知资产类型: ${req.assetType}` };
  } catch (e) {
    logEvent({
      level: "error",
      source: "skills",
      event: "org_asset_submit_failed",
      message: `组织资产提交失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { error: String(e) },
    });
    return { ok: false, error: String(e) };
  }
}

export function isAssetShared(assetType: OrgAssetType, assetId: string): boolean {
  if (assetType === "skill") {
    const row = db.select().from(skills).where(eq(skills.id, assetId)).get();
    return row?.orgSkillId != null;
  }
  if (assetType === "memory") {
    const memoryId = parseInt(assetId, 10);
    if (isNaN(memoryId)) return false;
    const row = db.select().from(memories).where(eq(memories.id, memoryId)).get();
    return row?.sharedToOrg === 1;
  }
  return false;
}
