/**
 * Skill 自演进：让技能「越用越强」，也让长期不好用的技能浮出水面。
 *
 * 之前的链路是断的：`skills` 表只记"装了没装"，`agent_mined_skills` 只记"挖出来了、
 * 采纳了没" —— **装上之后好不好用，没有任何记录**。结果是技能库只增不减、
 * 越用越臃肿，一条过时技能会一直占着系统提示里的名额。
 *
 * 这里补上闭环的后半段，思路移植自 XINGZIERAI 的经验评分（`experience/scorer.py` 的
 * E/U/F 三项）与技能创建信号检测（`signal/skill_creation.py`）：
 *   1. **埋点**：Agent 读技能记一次 `used`，事后判定成败记 `success` / `failure`；
 *   2. **评分**：effectiveness（有效性）+ utilization（使用度）+ freshness（新鲜度）加权；
 *   3. **建议**：低分/高失败率的技能给出**确定性**改进建议（不调模型 —— 规则能说清的
 *      就不该让模型去猜，而且这一路是后台跑的）；
 *   4. **写回**：提供受控的写文件入口，让 Agent 能真的把改进落到 SKILL.md 上
 *      （此前只有只读的 `read_skill`，没有任何回写路径）。
 *
 * 定位始终是**辅助**：这里只给排名和建议，绝不自动改写用户的技能库 ——
 * 改不改、什么时候改由人决定（与全系统"不替工程师做裁决"的口径一致）。
 */
import { and, desc, eq, sql } from "drizzle-orm";
import { copyFileSync, existsSync, mkdirSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { db } from "../db";
import { agentMinedSkills, skillUsage, skills } from "../db/schema";
import { centralSkillDir, ensureCentralRepo } from "./central-repo";
import { isInsideDir, safeJoin, safeName } from "../path-safety";
import { logEvent } from "../app-log";
import { audit } from "./audit";
import { atomicWriteFile } from "../atomic-write";
import { getSkillEvolutionWeights } from "../skill-evolution-weights-detector";
import {
  getSkillEvolutionParams,
  DEFAULT_FRESHNESS_HALF_LIFE_DAYS,
} from "../skill-evolution-params-detector";
import { sanitizeSkillName } from "./metadata";
import { upsertSkill } from "./store";
import { gateSkillWrite } from "./write-gate";

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** E/U/F 三项权重（有效性优先 —— 一个没人用的好技能，也比一个常被用错的有价值）。 */
export const W_EFFECTIVENESS = 0.5;
export const W_UTILIZATION = 0.3;
export const W_FRESHNESS = 0.2;

/** 样本不足时的平滑强度（拉普拉斯先验）：调用 1 次成功就给满分显然不可信。 */
const SMOOTHING_PRIOR = 1;
/** 判定"该考虑改写"的样本下限：失败 1/1 是 100%，但那说明不了什么。 */
const MIN_SAMPLES_FOR_ALERT = 3;

// ---------------------------------------------------------------------------
// 埋点
// ---------------------------------------------------------------------------

export type SkillOutcome = "used" | "success" | "failure" | "neutral";

/**
 * 记一次技能使用/结果。
 *
 * 全部吞异常 + 不抛：埋点是观测层，它挂了最多是"这个技能没被统计到"，
 * 绝不能把一次 `read_skill` 工具调用打断（对齐 `agent-feedback.ts` 的 no_raise 契约）。
 */
export function recordSkillEvent(input: {
  skillId: string;
  outcome?: SkillOutcome;
  conversationId?: number | null;
  note?: string;
}): void {
  const skillId = (input.skillId ?? "").trim();
  if (!skillId) return;
  try {
    db.insert(skillUsage)
      .values({
        skillId,
        conversationId: input.conversationId ?? null,
        outcome: input.outcome ?? "used",
        note: input.note?.slice(0, 500) ?? null,
      })
      .run();
  } catch {
    // 埋点失败不影响调用本身
  }
}

/** Agent 读到技能正文时调用：一次"被用到了"。 */
export function recordSkillUse(skillId: string, conversationId?: number | null): void {
  recordSkillEvent({ skillId, outcome: "used", conversationId });
}

// ---------------------------------------------------------------------------
// 评分（E / U / F）
// ---------------------------------------------------------------------------

export interface SkillUsageStats {
  skillId: string;
  /** 被调用次数（outcome='used' 与成功/失败判定都算一次使用）。 */
  uses: number;
  successes: number;
  failures: number;
  lastUsedAt: number | null;
}

/** 各技能的原始使用统计（一次 SQL 聚合，不做 N+1 查询）。 */
export function skillUsageStats(): SkillUsageStats[] {
  try {
    const rows = db
      .select({
        skillId: skillUsage.skillId,
        total: sql<number>`count(*)`,
        successes: sql<number>`sum(case when ${skillUsage.outcome} = 'success' then 1 else 0 end)`,
        failures: sql<number>`sum(case when ${skillUsage.outcome} = 'failure' then 1 else 0 end)`,
        lastUsedAt: sql<number>`max(${skillUsage.createdAt})`,
      })
      .from(skillUsage)
      .groupBy(skillUsage.skillId)
      .all();
    return rows.map((row) => ({
      skillId: row.skillId,
      uses: Number(row.total ?? 0),
      successes: Number(row.successes ?? 0),
      failures: Number(row.failures ?? 0),
      lastUsedAt: row.lastUsedAt ? Number(row.lastUsedAt) : null,
    }));
  } catch {
    return [];
  }
}

export interface SkillScore {
  skillId: string;
  /** 综合分 0..1。 */
  score: number;
  /** 有效性：成败的拉普拉斯平滑估计，样本不足时收敛到 0.5。 */
  effectiveness: number;
  /** 使用度：相对库内最高调用量。 */
  utilization: number;
  /** 新鲜度：越久没用越低，下限 0.5（老技能不因此归零）。 */
  freshness: number;
  uses: number;
  successes: number;
  failures: number;
  lastUsedAt: number | null;
}

/**
 * 有效性：成败的平滑估计。
 *
 * 直接用 `success/(success+failure)` 会让"调用 1 次、失败 1 次"得到 0 分、
 * "调用 1 次、成功 1 次"得到 1 分 —— 两种都不可信。加先验后小样本自动收敛到 0.5，
 * 样本越多越接近真实比率。
 */
export function effectivenessOf(stats: Pick<SkillUsageStats, "successes" | "failures">): number {
  const s = stats.successes + SMOOTHING_PRIOR;
  const f = stats.failures + SMOOTHING_PRIOR;
  return s / (s + f);
}

/** 新鲜度：半衰衰减，下限 0.5（"很久没用"不等于"没用"，不该直接判死）。 */
export function freshnessOf(
  lastUsedAt: number | null,
  now = Date.now(),
  halfLifeDays = DEFAULT_FRESHNESS_HALF_LIFE_DAYS,
): number {
  if (!lastUsedAt) return 0.5;
  const days = Math.max(0, (now - lastUsedAt) / 86_400_000);
  return 0.5 + 0.5 * Math.pow(2, -days / halfLifeDays);
}

/** 技能库整体统计（用于自适应权重，预算一次避免 O(N²) 重复计算）。 */
interface SkillPoolStats {
  totalSkills: number;
  maxUses: number;
  avgSuccessRate: number;
  avgUses: number;
  avgFreshness: number;
  /** 自适应新鲜度半衰期（天）。 */
  freshnessHalfLifeDays: number;
  /** 自适应失败率告警阈值。 */
  failureRateAlert: number;
}

function computePoolStats(all: SkillUsageStats[]): SkillPoolStats {
  const totalSkills = all.length;
  let maxUses = 1;
  let successSum = 0;
  let usesSum = 0;
  for (const row of all) {
    if (row.uses > maxUses) maxUses = row.uses;
    const s = row.successes + 1;
    const f = row.failures + 1;
    successSum += s / (s + f);
    usesSum += row.uses;
  }
  if (totalSkills === 0) {
    const empty = getSkillEvolutionParams(0, 0, 0);
    return {
      totalSkills: 0,
      maxUses: 1,
      avgSuccessRate: 0,
      avgUses: 0,
      avgFreshness: 0,
      freshnessHalfLifeDays: empty.freshnessHalfLifeDays,
      failureRateAlert: empty.failureRateAlert,
    };
  }
  const avgSuccessRate = successSum / totalSkills;
  const avgUses = usesSum / totalSkills;
  // 自适应进化参数（半衰期 + 告警阈值）
  const evoParams = getSkillEvolutionParams(totalSkills, avgUses, avgSuccessRate);
  // 用自适应半衰期计算平均新鲜度
  let freshnessSum = 0;
  for (const row of all) {
    freshnessSum += freshnessOf(row.lastUsedAt, undefined, evoParams.freshnessHalfLifeDays);
  }
  return {
    totalSkills,
    maxUses,
    avgSuccessRate,
    avgUses,
    avgFreshness: freshnessSum / totalSkills,
    freshnessHalfLifeDays: evoParams.freshnessHalfLifeDays,
    failureRateAlert: evoParams.failureRateAlert,
  };
}

/** 给单个技能打分。 */
export function scoreSkill(skillId: string): SkillScore | null {
  const all = skillUsageStats();
  const stats = all.find((row) => row.skillId === skillId);
  if (!stats) return null;
  return scoreOf(stats, computePoolStats(all));
}

function scoreOf(stats: SkillUsageStats, pool: SkillPoolStats): SkillScore {
  const effectiveness = effectivenessOf(stats);
  const utilization = Math.min(1, stats.uses / pool.maxUses);
  const freshness = freshnessOf(stats.lastUsedAt, undefined, pool.freshnessHalfLifeDays);

  const weights = getSkillEvolutionWeights(
    pool.totalSkills,
    pool.avgSuccessRate,
    pool.avgUses,
    pool.avgFreshness,
  );
  const score =
    weights.effectiveness * effectiveness +
    weights.utilization * utilization +
    weights.freshness * freshness;
  return {
    skillId: stats.skillId,
    score: round3(score),
    effectiveness: round3(effectiveness),
    utilization: round3(utilization),
    freshness: round3(freshness),
    uses: stats.uses,
    successes: stats.successes,
    failures: stats.failures,
    lastUsedAt: stats.lastUsedAt,
  };
}

/** 全部技能评分（含没被用过的一次，得分为 0 使用度），低分在前便于"先看谁该改"。 */
export function rankSkills(): SkillScore[] {
  const stats = skillUsageStats();
  const pool = computePoolStats(stats);
  const scored = stats.map((row) => scoreOf(row, pool));
  // 装了但从没用过的技能也要出现：它们的 utilization=0，正是要清理的对象。
  const known = new Set(scored.map((row) => row.skillId));
  try {
    const installed = db.select({ id: skills.id }).from(skills).all();
    for (const row of installed) {
      if (known.has(row.id)) continue;
      scored.push({
        skillId: row.id,
        score: W_FRESHNESS * 0.5,
        effectiveness: 0.5,
        utilization: 0,
        freshness: 0.5,
        uses: 0,
        successes: 0,
        failures: 0,
        lastUsedAt: null,
      });
    }
  } catch {
    // 技能表读不到就只返回有使用记录的
  }
  return scored.sort((a, b) => a.score - b.score || b.uses - a.uses);
}

// ---------------------------------------------------------------------------
// 改进建议（确定性规则，不调模型）
// ---------------------------------------------------------------------------

export interface SkillImprovement {
  skillId: string;
  score: SkillScore | null;
  /** 最近失败原因（去重，最新的在前）。 */
  failures: string[];
  /** 规则给出的建议（可为空：没问题就不打扰）。 */
  suggestions: string[];
  /** 该技能已知的反模式（来自技能挖掘 agent_mined_skills）。 */
  antiPatterns: string[];
}

/**
 * 汇总一个技能的"该不该改、往哪改"。
 *
 * 建议全部由规则生成：失败率高 → 核对命令与路径；长期没用 → 确认是否还需要；
 * 有反模式沉淀 → 明确写进 SKILL.md 的「不要做」小节。这些用规则说得清楚，
 * 没必要（也不该）为它花一次模型调用 —— 这一路是后台维护路径。
 */
export function proposeImprovement(skillId: string): SkillImprovement {
  const all = skillUsageStats();
  const stats = all.find((row) => row.skillId === skillId);
  const pool = computePoolStats(all);
  const score = stats ? scoreOf(stats, pool) : null;
  const failures = failureNotes(skillId, 5);
  const antiPatterns = antiPatternsOf(skillId);
  const suggestions: string[] = [];

  const samples = (score?.successes ?? 0) + (score?.failures ?? 0);
  if (
    samples >= MIN_SAMPLES_FOR_ALERT &&
    score &&
    score.failures / Math.max(1, samples) >= pool.failureRateAlert
  ) {
    suggestions.push(
      `最近 ${samples} 次调用失败 ${score.failures} 次（有效性 ${score.effectiveness}）：` +
        "优先核对 SKILL.md 里的命令、路径与依赖是否仍然有效，过时的步骤直接删掉比留着更省 token。",
    );
  }
  if (score && score.uses === 0) {
    suggestions.push(
      "装上后从未被调用过：确认它是否还用得上，用不上就卸载，别让它继续占系统提示的名额。",
    );
  } else if (score && score.freshness <= 0.6) {
    const days = score.lastUsedAt ? Math.round((Date.now() - score.lastUsedAt) / 86_400_000) : 0;
    suggestions.push(
      `已 ${days} 天没有被调用（新鲜度 ${score.freshness}）：确认仍然需要的话，描述里补上触发场景，否则考虑卸载。`,
    );
  }
  if (antiPatterns.length > 0) {
    suggestions.push(
      `已沉淀 ${antiPatterns.length} 条反模式，建议写进 SKILL.md 的「不要做」小节，避免重复踩坑。`,
    );
  }
  if (failures.length > 0 && suggestions.length === 0) {
    suggestions.push("有失败记录但样本还少：先观察，累计到 3 次以上再决定改写。");
  }

  return { skillId, score, failures, suggestions, antiPatterns };
}

/** 哪些技能值得现在看一眼（有建议的，按分数升序）。 */
export function skillsNeedingAttention(limit = 10): SkillImprovement[] {
  return rankSkills()
    .filter((row) => row.uses > 0 || row.utilization === 0)
    .slice(0, limit)
    .map((row) => proposeImprovement(row.skillId))
    .filter((item) => item.suggestions.length > 0);
}

/** 最近失败原因（去重）。 */
export function failureNotes(skillId: string, limit = 5): string[] {
  try {
    const rows = db
      .select({ note: skillUsage.note, createdAt: skillUsage.createdAt })
      .from(skillUsage)
      .where(and(eq(skillUsage.skillId, skillId), eq(skillUsage.outcome, "failure")))
      .orderBy(desc(skillUsage.createdAt))
      .limit(50)
      .all();
    const seen = new Set<string>();
    const out: string[] = [];
    for (const row of rows) {
      const note = (row.note ?? "").trim();
      if (!note || seen.has(note)) continue;
      seen.add(note);
      out.push(note);
      if (out.length >= limit) break;
    }
    return out;
  } catch {
    return [];
  }
}

function antiPatternsOf(skillId: string): string[] {
  try {
    const row = db
      .select({ antiPatterns: agentMinedSkills.antiPatterns })
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.skillId, skillId))
      .get();
    if (!row?.antiPatterns) return [];
    const parsed = JSON.parse(row.antiPatterns) as unknown;
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 受控写回：让 Agent 能真的改进 SKILL.md
// ---------------------------------------------------------------------------

export type SkillWriteResult =
  | { ok: true; name: string; path: string; bytes: number; backupPath: string | null }
  | { ok: false; reason: string };

/** 写入上限：技能正文超过这个大小通常说明写错了东西（或在塞素材）。 */
export const MAX_SKILL_WRITE_CHARS = 40_000;

/**
 * 可写后缀：**比读白名单更窄**。
 *
 * 读允许 .csv/.html 这类素材文件（读进来当参考），但写技能不该去改素材 ——
 * Agent 要写的是 SKILL.md 正文与它引用的脚本 / 配置。写白名单收紧一档，
 * 误把数据文件覆盖掉的代价才可控。
 */
const WRITABLE_TEXT_EXTENSIONS = new Set([
  "",
  ".md",
  ".markdown",
  ".txt",
  ".json",
  ".yaml",
  ".yml",
  ".toml",
  ".sh",
  ".bash",
  ".py",
  ".js",
  ".mjs",
  ".ts",
  ".sql",
]);

/**
 * 写技能文件（此前只有只读的 `read_skill`，改进无处落地）。
 *
 * 安全边界与读路径完全对称：必须在技能目录内（`safeJoin` + 软链二次校验）、
 * 只写文本后缀、**写前先备份 .bak**（改坏了有一条退路）。
 * 写 SKILL.md 之外的文件（脚本、模板）同样允许 —— 技能的本体常常是脚本。
 */
export function writeSkillFile(
  name: string,
  file: string | undefined,
  content: string,
  reason?: string,
): SkillWriteResult {
  if (typeof content !== "string" || content.length === 0) {
    return { ok: false, reason: "内容为空" };
  }
  if (content.length > MAX_SKILL_WRITE_CHARS) {
    return {
      ok: false,
      reason: `内容超过 ${MAX_SKILL_WRITE_CHARS} 字符上限（${content.length}），技能正文应当只留要点`,
    };
  }
  let dir: string | null = null;
  try {
    dir = centralSkillDir(name);
  } catch (error) {
    return {
      ok: false,
      reason: `读不到技能目录：${error instanceof Error ? error.message : String(error)}`,
    };
  }
  if (!dir) return { ok: false, reason: `技能名不合法：${name}` };
  if (!existsSync(dir)) return { ok: false, reason: `没有名为 ${name} 的技能` };

  const relative = (file ?? "SKILL.md").trim().replace(/^\.\//, "");
  const target = relative ? safeJoin(dir, relative) : join(dir, "SKILL.md");
  if (!target) return { ok: false, reason: `技能内的路径不合法：${relative}` };
  if (!isInsideDir(dir, target)) return { ok: false, reason: "只能写技能目录内的文件" };
  const dot = target.lastIndexOf(".");
  const extension = dot >= 0 ? target.slice(dot).toLowerCase() : "";
  if (!WRITABLE_TEXT_EXTENSIONS.has(extension)) {
    return { ok: false, reason: `不写二进制 / 未知类型文件（${extension || "无后缀"}）` };
  }

  // P1a 内容级门禁：改进式写回（覆盖已存在文件）必须过写入门 —— LLM 输出
  // 截断导致的残骸化 / 章节掏空 / frontmatter 改名在这里被拦下，REJECT 不落盘
  // 即无需回滚（.bak 与技能中心 git 是既有回滚通道，门禁不做自动回滚）。
  let beforeContent: string | null = null;
  if (existsSync(target)) {
    try {
      beforeContent = readFileSync(target, "utf8");
    } catch {
      // 读不到原文按新建处理（内容门 G1 跳过）；下方备份同样会跳过
      beforeContent = null;
    }
  }
  const gate = gateSkillWrite({ targetRel: relative, beforeContent, afterContent: content });
  if (!gate.ok) {
    audit("skill_evolve_write_rejected", `${name}/${relative} ${gate.reasons.join("；")}`);
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.skills.evolve_write_rejected",
      message: `技能 ${name} 的 ${relative} 被写入门禁拒绝：${gate.reasons[0] ?? "未知原因"}`,
      detail: { skillId: name, file: relative, reasons: gate.reasons, stats: gate.stats },
    });
    return { ok: false, reason: `写入门禁拒绝：${gate.reasons.join("；")}` };
  }

  let backupPath: string | null = null;
  try {
    if (existsSync(target)) {
      backupPath = `${target}.bak`;
      copyFileSync(target, backupPath);
    }
    // 原子写：技能文件是"改坏了比没有更糟"的东西，绝不能留下半截 SKILL.md。
    atomicWriteFile(target, content, "utf8");
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : String(error) };
  }
  audit(
    "skill_evolve_write",
    `${name}/${relative}${backupPath ? "（已备份 .bak）" : ""}${gate.stats.beforeLines !== null ? `（行数 ${gate.stats.beforeLines}→${gate.stats.afterLines}）` : ""}${reason ? ` 理由：${reason}` : ""}`,
  );
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.skills.evolve_write",
    message: `技能 ${name} 的 ${relative} 被 Agent 改写（${content.length} 字符）${reason ? `，理由：${reason}` : ""}`,
  });
  return { ok: true, name, path: target, bytes: content.length, backupPath };
}

/** 某技能的使用流水（排障用：这次失败到底发生了什么）。 */
export function listSkillUsage(
  skillId: string,
  limit = 20,
): { outcome: SkillOutcome; note: string | null; createdAt: number }[] {
  try {
    return db
      .select({
        outcome: skillUsage.outcome,
        note: skillUsage.note,
        createdAt: skillUsage.createdAt,
      })
      .from(skillUsage)
      .where(eq(skillUsage.skillId, skillId))
      .orderBy(desc(skillUsage.createdAt))
      .limit(limit)
      .all() as { outcome: SkillOutcome; note: string | null; createdAt: number }[];
  } catch {
    return [];
  }
}

// ---------------------------------------------------------------------------
// 从对话中创建新技能（对齐 DSH 创造模式：Agent 自造插件 + 热更新）
// ---------------------------------------------------------------------------

export type SkillCreateResult =
  | { ok: true; id: string; name: string; path: string; bytes: number; created: boolean }
  | { ok: false; reason: string };

/**
 * 从对话中创建一个全新的技能。
 *
 * **安全约束**（与 `writeSkillFile` 完全对称）：
 * - skillId 经过 `safeName` 校验（挡 `../`、空字符、路径分隔符）；
 * - content 有大小上限（`MAX_SKILL_WRITE_CHARS`），防止 Agent 把上下文倒进 SKILL.md；
 * - 如果技能目录已存在：**不覆盖**——返回 created=false + 现有路径，
 *   Agent 应改用 `write_skill` 去更新已有技能，而不是假装"创建"来绕过备份机制；
 * - 路径全部在中央技能库内（`centralSkillDir` + `safeJoin`），不能写到外面。
 *
 * 创建后立即注册到 DB（`upsertSkill`），下一条消息的系统提示就能看到它
 * （`skillsPromptSection()` 每轮重新读 DB），无需刷新——这就是"热更新"。
 */
export function createSkill(
  skillId: string,
  content: string,
  opts?: { description?: string; reason?: string },
): SkillCreateResult {
  const id = safeName(skillId);
  if (!id)
    return { ok: false, reason: `技能名不合法：${skillId}（只允许不含路径分隔符的非空名称）` };

  // 净化为目录名（sanitizeSkillName 比 safeName 更严格：转 kebab-case）。
  const dirName = sanitizeSkillName(id);
  if (!dirName) return { ok: false, reason: `技能名净化后为空：${skillId}` };

  if (typeof content !== "string" || content.length === 0) {
    return { ok: false, reason: "技能内容不能为空" };
  }
  if (content.length > MAX_SKILL_WRITE_CHARS) {
    return {
      ok: false,
      reason: `内容超过 ${MAX_SKILL_WRITE_CHARS} 字符上限（${content.length}），技能正文应当只留要点`,
    };
  }

  ensureCentralRepo();
  const dir = centralSkillDir(dirName);
  if (!dir) return { ok: false, reason: `技能目录路径解析失败：${dirName}` };

  const skillMdPath = join(dir, "SKILL.md");

  // 已存在 → 不覆盖。Agent 应改用 write_skill 去改已有技能。
  if (existsSync(dir) && existsSync(skillMdPath)) {
    return {
      ok: false,
      reason: `技能 ${dirName} 已存在。要修改已有技能，请使用 write_skill 工具（它会自动备份 .bak）。要创建不同名称的技能，请换一个名字。`,
    };
  }

  try {
    mkdirSync(dir, { recursive: true });
    atomicWriteFile(skillMdPath, content, "utf8");
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : String(error) };
  }

  // 注册到 DB——下一条消息的系统提示里就能看到这个新技能。
  upsertSkill({
    id: dirName,
    name: id,
    description: opts?.description ?? extractDescription(content) ?? null,
    sourceType: "manual",
    sourceRef: null,
    sourceSubpath: null,
    sourceRevision: null,
  });

  audit("skill_create", `${dirName}（Agent 创建${opts?.reason ? `，理由：${opts.reason}` : ""}）`);
  logEvent({
    level: "info",
    source: "agent",
    event: "agent.skills.create",
    message: `技能 ${dirName} 由 Agent 创建（${content.length} 字符）${opts?.reason ? `，理由：${opts.reason}` : ""}`,
  });

  return {
    ok: true,
    id: dirName,
    name: id,
    path: skillMdPath,
    bytes: content.length,
    created: true,
  };
}

/**
 * 从 SKILL.md 内容中粗略提取描述（frontmatter 的 description 字段）。
 * 不做完整解析（parseSkillMd 需要读文件），这里只需要一个字符串用于 DB 记录。
 */
function extractDescription(content: string): string | null {
  const match = content.match(/^---\s*\n[\s\S]*?description:\s*(.+)/i);
  if (match?.[1]) return match[1].trim().slice(0, 200);
  // 没有 frontmatter 就取正文第一段非标题行。
  const lines = content.split("\n").filter((l) => l.trim() && !l.startsWith("#"));
  return lines[0]?.trim().slice(0, 200) ?? null;
}

function round3(n: number): number {
  return Math.round(n * 1000) / 1000;
}
