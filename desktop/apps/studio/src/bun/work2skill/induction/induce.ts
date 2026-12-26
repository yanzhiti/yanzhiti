/**
 * Work2Skill: 归纳 Agent 调用。
 *
 * 调用 YANZHITIDESK03 网关的 /v1/chat/completions 生成 SKILL.md 草稿。
 * 归纳与执行分离：这里只负责生成草稿，复核由人决定。
 */
import { chatCompletion } from "../../gateway-client";
import { buildInductionPrompt } from "./prompt";
import { buildEvidenceIndex } from "../recorder/evidence-index";
import { logEvent } from "../../app-log";
import { db } from "../../db";
import { skillDrafts } from "../../db/schema";
import type { Recording, SkillDraft } from "../../../shared/command-types";

/**
 * 从录制归纳技能草稿。
 */
export async function induceSkill(recording: Recording, model?: string): Promise<SkillDraft> {
  // 构建证据索引
  const evidence = buildEvidenceIndex(recording.steps);
  logEvent({
    source: "work2skill",
    event: "induce.start",
    message: `开始归纳: ${recording.id}, ${evidence.totalSteps} steps, ${evidence.failedSteps.length} failed`,
  });

  // 构建提示词
  const { system, user } = buildInductionPrompt(evidence, recording.title);

  // 调网关归纳
  const result = await chatCompletion({
    model,
    messages: [
      { role: "system", content: system },
      { role: "user", content: user },
    ],
    temperature: 0.3, // 低温度：归纳需要确定性
    maxTokens: 4096,
  });

  const draftId = `draft-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const draft: SkillDraft = {
    id: draftId,
    recordingId: recording.id,
    content: result.content,
    model: result.model,
    createdAt: Date.now(),
    status: "pending",
  };

  // 写入 DB
  db.insert(skillDrafts)
    .values({
      id: draft.id,
      recordingId: draft.recordingId,
      content: draft.content,
      model: draft.model,
      status: "pending",
    })
    .run();

  logEvent({
    source: "work2skill",
    event: "induce.done",
    message: `归纳完成: ${draft.id}, ${draft.content.length} chars, model=${draft.model}`,
    detail: { usage: result.usage },
  });

  return draft;
}

/**
 * 获取待复核的草稿列表。
 */
export function listPendingDrafts(): SkillDraft[] {
  const rows = db
    .select()
    .from(skillDrafts)
    .all()
    .filter((r) => r.status === "pending");
  return rows.map((r) => ({
    id: r.id,
    recordingId: r.recordingId,
    content: r.content,
    model: r.model,
    createdAt: r.createdAt ?? Date.now(),
    status: r.status as SkillDraft["status"],
    reviewNote: r.reviewNote ?? undefined,
  }));
}

/**
 * 获取草稿内容。
 */
export function getDraft(draftId: string): SkillDraft | null {
  const row = db
    .select()
    .from(skillDrafts)
    .all()
    .find((r) => r.id === draftId);
  if (!row) return null;
  return {
    id: row.id,
    recordingId: row.recordingId,
    content: row.content,
    model: row.model,
    createdAt: row.createdAt ?? Date.now(),
    status: row.status as SkillDraft["status"],
    reviewNote: row.reviewNote ?? undefined,
  };
}
