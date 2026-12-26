/**
 * 技能版本管理（对齐 YANZHITI-EVO 的 ModelVersionManager）。
 *
 * 做什么：每次采纳技能前备份当前版本，支持一键回滚。
 * EVO 用 LoRA adapter 版本管理，这里用技能文件快照——
 * 核心思路一样：进化产物先落快照，出问题时可回退。
 *
 * 设计原则：
 * 1. **拷贝式快照**：采纳前先把当前 SKILL.md 内容存入版本表。
 * 2. **版本链**：每条记录有 parentVersion，形成回滚链。
 * 3. **活跃标记**：active=1 表示当前生效版本，回滚时切换标记。
 * 4. **no_raise**：版本管理失败不阻断采纳流程，只记日志。
 */
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { eq, desc, and } from "drizzle-orm";

import { db } from "./db";
import { agentSkillVersions } from "./db/schema";
import { centralSkillDir, ensureCentralRepo, muteSelfWrites } from "./skills/central-repo";
import { logEvent } from "./app-log";

// ── 类型定义 ──────────────────────────────────────────────────────

/** 技能版本记录。 */
export interface SkillVersion {
  id: number;
  skillId: string;
  versionId: string;
  snapshotContent: string | null;
  adoptedContent: string | null;
  parentVersion: string | null;
  evolutionRound: number | null;
  competenceSnapshot: string | null;
  active: boolean;
  createdAt: number | null;
}

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * 保存技能版本快照（采纳前调用）。
 *
 * 1. 读取当前 SKILL.md 内容（如果存在）
 * 2. 生成版本 ID
 * 3. 写入版本表
 *
 * 返回版本 ID，供 adoptSkill 后续关联。
 */
export function saveSkillVersion(input: {
  skillId: string;
  adoptedContent: string;
  parentVersion?: string;
  evolutionRound?: number;
  competenceSnapshot?: string;
}): string | null {
  const dir = centralSkillDir(input.skillId);
  if (!dir) return null;

  try {
    // P2 去退化信号：连续近似内容的循环采纳只记日志不阻断（辅助信号，
    // 阻断决策留给 governance 审批流）
    const loop = detectAdoptionLoop(input.skillId, input.adoptedContent);
    if (loop.severity !== "none") {
      logEvent({
        level: loop.severity === "loop" ? "warn" : "info",
        source: "agent",
        event: "agent.skill.adoption_loop",
        message: `技能 ${input.skillId} 疑似循环采纳（${loop.severity}）：新内容与版本 ${loop.similarVersionId} 的行级相似度 ${loop.jaccard?.toFixed(3)}`,
        detail: { skillId: input.skillId, ...loop },
      });
    }

    // 读取当前 SKILL.md 内容（采纳前的快照）
    const skillFile = join(dir, "SKILL.md");
    const snapshotContent = existsSync(skillFile) ? readFileSync(skillFile, "utf8") : null;

    // 生成版本 ID
    const versionId = `v-${randomUUID().slice(0, 8)}`;

    // 将之前活跃版本标记为非活跃
    db.update(agentSkillVersions)
      .set({ active: 0 })
      .where(and(eq(agentSkillVersions.skillId, input.skillId), eq(agentSkillVersions.active, 1)))
      .run();

    // 写入新版本记录
    db.insert(agentSkillVersions)
      .values({
        skillId: input.skillId,
        versionId,
        snapshotContent,
        adoptedContent: input.adoptedContent,
        parentVersion: input.parentVersion ?? null,
        evolutionRound: input.evolutionRound ?? null,
        competenceSnapshot: input.competenceSnapshot ?? null,
        active: 1,
      })
      .run();

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.skill.version_saved",
      message: `技能 ${input.skillId} 版本 ${versionId} 已保存`,
      detail: { skillId: input.skillId, versionId, hasSnapshot: snapshotContent !== null },
    });

    return versionId;
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.skill.version_save_failed",
      message: `技能 ${input.skillId} 版本保存失败：${msg}`,
    });
    return null;
  }
}

/**
 * 回滚技能到指定版本（或上一个版本）。
 *
 * 1. 找到目标版本的快照内容
 * 2. 写回 SKILL.md
 * 3. 切换活跃标记
 *
 * 对齐 EVO 的 ModelVersionManager.rollback()。
 */
export function rollbackSkill(
  skillId: string,
  targetVersion?: string,
): { ok: boolean; reason?: string } {
  try {
    // 找到目标版本
    let target: SkillVersion | null;
    if (targetVersion) {
      const row = db
        .select()
        .from(agentSkillVersions)
        .where(
          and(
            eq(agentSkillVersions.skillId, skillId),
            eq(agentSkillVersions.versionId, targetVersion),
          ),
        )
        .get();
      target = row ? { ...row, active: row.active === 1 } : null;
    } else {
      // 找上一个非活跃版本（即当前版本的前一个）
      const rows = db
        .select()
        .from(agentSkillVersions)
        .where(eq(agentSkillVersions.skillId, skillId))
        .orderBy(desc(agentSkillVersions.createdAt))
        .limit(2)
        .all()
        .map((r) => ({ ...r, active: r.active === 1 }));
      target = rows.length >= 2 ? rows[1]! : null;
    }

    if (!target) {
      return { ok: false, reason: `技能 ${skillId} 没有可回滚的版本` };
    }

    // 恢复快照内容
    const dir = centralSkillDir(skillId);
    if (!dir) return { ok: false, reason: `非法技能 id：${skillId}` };
    ensureCentralRepo();

    const contentToRestore = target.snapshotContent;
    if (contentToRestore) {
      muteSelfWrites(1500);
      writeFileSync(join(dir, "SKILL.md"), contentToRestore, "utf8");
    } else {
      // 快照为空说明是首次采纳前的状态，删除 SKILL.md
      const skillFile = join(dir, "SKILL.md");
      if (existsSync(skillFile)) {
        const { unlinkSync } = require("node:fs");
        muteSelfWrites(1500);
        unlinkSync(skillFile);
      }
    }

    // 切换活跃标记
    db.update(agentSkillVersions)
      .set({ active: 0 })
      .where(and(eq(agentSkillVersions.skillId, skillId), eq(agentSkillVersions.active, 1)))
      .run();
    db.update(agentSkillVersions)
      .set({ active: 1 })
      .where(eq(agentSkillVersions.versionId, target.versionId))
      .run();

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.skill.rolled_back",
      message: `技能 ${skillId} 已回滚到版本 ${target.versionId}`,
      detail: { skillId, versionId: target.versionId },
    });

    return { ok: true };
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : String(error) };
  }
}

/**
 * 查询技能的版本历史。
 */
export function listSkillVersions(skillId: string, limit = 20): SkillVersion[] {
  try {
    return db
      .select()
      .from(agentSkillVersions)
      .where(eq(agentSkillVersions.skillId, skillId))
      .orderBy(desc(agentSkillVersions.createdAt))
      .limit(limit)
      .all()
      .map((r) => ({ ...r, active: r.active === 1 }));
  } catch {
    return [];
  }
}

/**
 * 获取技能的当前活跃版本。
 */
export function getActiveVersion(skillId: string): SkillVersion | null {
  try {
    const row = db
      .select()
      .from(agentSkillVersions)
      .where(and(eq(agentSkillVersions.skillId, skillId), eq(agentSkillVersions.active, 1)))
      .get();
    return row ? { ...row, active: row.active === 1 } : null;
  } catch {
    return null;
  }
}

// ── 循环采纳检测（P2 去退化，对齐 YANZHITI07 archive 的世代去退化） ─────

/** 行级 Jaccard 相似度：非空 trim 行集合的交并比。确定性可复现，无需模型。 */
function lineJaccard(a: string, b: string): number {
  const sa = new Set(
    a
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean),
  );
  const sb = new Set(
    b
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean),
  );
  if (sa.size === 0 && sb.size === 0) return 1;
  let inter = 0;
  for (const s of sa) if (sb.has(s)) inter++;
  return inter / (sa.size + sb.size - inter);
}

/** 几乎逐字相同的阈值：集合层面只有零星行差异。 */
const NEAR_IDENTICAL = 0.97;

/** 循环采纳检测结果。 */
export interface AdoptionLoopVerdict {
  severity: "none" | "warn" | "loop";
  /** 相似度最高的历史版本。 */
  similarVersionId?: string;
  jaccard?: number;
}

/**
 * 检测「循环采纳」：进化轮次反复把技能写成几乎相同的内容。
 *
 * 判据刻意要求**连续两段近似的相邻版本**（上一版 vs 上上版，再算新内容 vs
 * 上一版）——单次小改进（改一两行的合法修复）与上一版相似度也会很高，
 * 只看一次会误伤；「连续三轮几乎不变」才是 YANZHITI07 实战档案
 * （rsi_archive rounds 2-15 反复采纳同一修复、指标纹丝不动）的空转形态。
 *
 * 定位是**辅助信号**（只记日志，不阻断）：阻断决策留给 P2.5 把信号接进
 * governance 审批流 —— 现在 no_raise 安全第一。
 */
export function detectAdoptionLoop(
  skillId: string,
  newContent: string,
  lookback = 4,
): AdoptionLoopVerdict {
  try {
    const versions = listSkillVersions(skillId, lookback).filter((v) => v.adoptedContent);
    if (versions.length < 2) return { severity: "none" };

    const jCurrent = lineJaccard(newContent, versions[0]!.adoptedContent!);
    if (jCurrent < NEAR_IDENTICAL) return { severity: "none" };

    const jPrev = lineJaccard(versions[0]!.adoptedContent!, versions[1]!.adoptedContent!);
    const similarVersionId = versions[0]!.versionId;
    if (jCurrent >= NEAR_IDENTICAL && jPrev >= NEAR_IDENTICAL) {
      return { severity: "loop", similarVersionId, jaccard: jCurrent };
    }
    return { severity: "warn", similarVersionId, jaccard: jCurrent };
  } catch {
    return { severity: "none" };
  }
}
