/**
 * Work2Skill: 复核流程 — 待复核区 + 批准/拒绝/编辑。
 *
 * 人复核是 OMP-15 信任边界的安全保障：
 * AI 归纳的技能草稿必须经人工批准才能入库。
 */
import { db } from "../../db";
import { skillDrafts } from "../../db/schema";
import { eq } from "drizzle-orm";
import { logEvent } from "../../app-log";
import { writeSkillToCentralRepo } from "../skill-writer";

/**
 * 批准草稿，写入中央技能库。
 */
export function approveDraft(
  draftId: string,
  skillName: string,
  editedContent?: string,
): { ok: boolean; skillId?: string; error?: string } {
  const row = db
    .select()
    .from(skillDrafts)
    .all()
    .find((r) => r.id === draftId);
  if (!row) return { ok: false, error: "草稿不存在" };
  if (row.status !== "pending") return { ok: false, error: `草稿状态为 ${row.status}，非待复核` };

  const content = editedContent ?? row.content;
  const skillId = skillName
    .toLowerCase()
    .replace(/[^a-z0-9-]/g, "-")
    .replace(/-+/g, "-")
    .replace(/^-|-$/g, "");
  if (!skillId) return { ok: false, error: "技能名称无效" };

  // 写入中央技能库
  const writeResult = writeSkillToCentralRepo(skillId, skillName, content);
  if (!writeResult.ok) {
    return { ok: false, error: writeResult.error };
  }

  // 更新草稿状态
  db.update(skillDrafts)
    .set({
      status: editedContent ? "edited" : "approved",
      reviewedAt: Date.now(),
    })
    .where(eq(skillDrafts.id, draftId))
    .run();

  logEvent({
    source: "work2skill",
    event: "draft.approved",
    message: `草稿已批准: ${draftId} → 技能 ${skillId}`,
  });

  return { ok: true, skillId };
}

/**
 * 拒绝草稿。
 */
export function rejectDraft(draftId: string, note?: string): { ok: boolean; error?: string } {
  const row = db
    .select()
    .from(skillDrafts)
    .all()
    .find((r) => r.id === draftId);
  if (!row) return { ok: false, error: "草稿不存在" };
  if (row.status !== "pending") return { ok: false, error: `草稿状态为 ${row.status}，非待复核` };

  db.update(skillDrafts)
    .set({
      status: "rejected",
      reviewNote: note ?? null,
      reviewedAt: Date.now(),
    })
    .where(eq(skillDrafts.id, draftId))
    .run();

  logEvent({
    source: "work2skill",
    event: "draft.rejected",
    message: `草稿已拒绝: ${draftId}${note ? `, 原因: ${note}` : ""}`,
  });

  return { ok: true };
}
