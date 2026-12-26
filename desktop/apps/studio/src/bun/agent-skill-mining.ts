/**
 * 技能自动提炼（对齐 YANZHITI07 的 `skill_extract.py` / SkillFactory）。
 *
 * 思路：**成功轨迹 → 抽象为可复用技能；失败轨迹 → 沉淀为反模式回填进同名技能**。
 *
 * 三条关键取舍（照搬并本地化）：
 * 1. **去噪用"步骤出现频率"**：只在 >=60% 的成功轨迹里都出现的步骤才保留。
 *    偶尔一次走通的路径是噪声，写进技能会教坏后面的执行。
 * 2. **置信度封顶**：支撑条数再多也只是"很可能"，与 self_heal 同一口径（0.95 封顶）。
 * 3. **产出是候选，采纳是显式动作**：提炼出来的技能先落库当候选，`adoptSkill()`
 *    才真的写进中央技能库生效。系统定位是辅助工程师 —— 不自作主张改他的技能库。
 *
 * 失败样本同样参与强化：它们不写成技能，而是提炼成"反模式"（避坑提示）回填到
 * 同名技能里，让后续同类任务主动绕开。
 */
import { mkdirSync, writeFileSync } from "fs";
import { join } from "path";
import { desc, eq } from "drizzle-orm";

import { db } from "./db";
import { agentMinedSkills, agentTrajectories } from "./db/schema";
import { logEvent } from "./app-log";
import { checkAlignment } from "./agent-alignment-guard";
import { saveSkillVersion } from "./agent-skill-version";
import { centralSkillDir, ensureCentralRepo, muteSelfWrites } from "./skills/central-repo";
import { upsertSkill } from "./skills/store";
import { predictMiningThresholds } from "./skill-mining-threshold-detector";
import {
  gateSkillChange,
  logSkillGateRejection,
  readCurrentSkillBody,
} from "./agent-skill-validation";
import { classifyCapability } from "./agent-skill-synthworld";
import { checkSkillCompatibility } from "./agent-skill-compatibility";

/** 提炼一条技能所需的最少成功轨迹条数（少于这个就是偶然）。 */
export const MIN_SUPPORT = 3;

/** 步骤去噪阈值：出现频率达到这个比例的步骤才写进技能。 */
export const STEP_KEEP_RATIO = 0.6;

/** 置信度上限（与 self_heal 同一口径：重复再多也不假装确定）。 */
export const CONFIDENCE_CAP = 0.95;

/** 低于这个置信度不产出技能。 */
export const MIN_CONFIDENCE = 0.6;

/**
 * 意图归一化：把千变万化的措辞映射成稳定标签。
 *
 * **顺序是有意义的**：中文没有词边界，`search` 的 "查一下" 会命中 "排查一下"，
 * "改" 会命中 "改 bug"。所以**越具体的意图排越前面**，最泛化的 `search` 放最后，
 * 否则具体意图全被泛化模式先吃掉。
 */
const INTENT_PATTERNS: [RegExp, string][] = [
  [/总结|归纳|摘要|提炼|概括/i, "summarize"],
  [/分析|诊断|排查|定位|为什么|报错|debug/i, "diagnose"],
  [/翻译|转换|转成/i, "translate"],
  [/测试|跑一下测试|验证|回归/i, "verify"],
  [/重构|修改|调整|修复|改一?下|改/, "modify"],
  [/写|生成|创作|起草|新建/, "generate"],
  [/检索|搜索|查找|查一下|找一下|grep/i, "search"],
  [/\b(?:summarize|summarise|tl;?dr)\b/i, "summarize"],
  [/\b(?:debug|diagnose|analyze|analyse)\b/i, "diagnose"],
  [/\b(?:translate|convert)\b/i, "translate"],
  [/\b(?:test|verify|run\s+tests?)\b/i, "verify"],
  [/\b(?:refactor|modify|update|change|fix)\b/i, "modify"],
  [/\b(?:write|generate|create|draft)\b/i, "generate"],
  [/\b(?:search|find|grep|look\s+up)\b/i, "search"],
];

/** 把用户意图归一化成稳定标签；完全没命中就退化成一个稳定的短哈希。 */
export function normalizeIntent(text: string): string {
  const value = (text ?? "").trim();
  for (const [pattern, label] of INTENT_PATTERNS) {
    if (pattern.test(value)) return label;
  }
  // 没命中也要**稳定**：同一句话每次都得到同一个标签，否则永远攒不够支撑条数。
  let hash = 0;
  for (let i = 0; i < value.length; i += 1) hash = (hash * 31 + value.charCodeAt(i)) | 0;
  return `intent_${Math.abs(hash) % 10000}`;
}

/**
 * 步骤去噪：保留在 >=`STEP_KEEP_RATIO` 轨迹中出现的步骤，按频次降序。
 *
 * 纯函数（不碰数据库），便于单测直接喂字符串数组的数组。
 */
export function distillSteps(traces: string[][]): { steps: string[]; confidence: number } {
  const clean = traces.map((steps) =>
    steps.filter((step) => typeof step === "string" && step.trim().length > 0),
  );
  const ok = clean.filter((steps) => steps.length > 0);
  const total = ok.length;
  if (total === 0) return { steps: [], confidence: 0 };

  const counter = new Map<string, number>();
  for (const steps of ok) {
    // 同一条轨迹里重复的步骤只算一次（否则一条长轨迹会压过所有其它轨迹）。
    for (const step of new Set(steps)) {
      const key = step.trim();
      counter.set(key, (counter.get(key) ?? 0) + 1);
    }
  }

  const ranked = [...counter.entries()].sort((a, b) => b[1] - a[1]);
  const kept = ranked.filter(([, count]) => count / total >= STEP_KEEP_RATIO).map(([step]) => step);
  const top = ranked[0]?.[1] ?? 0;
  return { steps: kept, confidence: Math.min(CONFIDENCE_CAP, top / total) };
}

/**
 * 从一条失败轨迹提炼反模式（避坑提示）。
 *
 * 纯函数。两条规则：有报错就把它当"成因"，再把"导致失败的最后一步"概括成
 * "不要先做 X"。
 */
export function extractAntiPatterns(input: { steps?: string[]; error?: string }): string[] {
  const patterns: string[] = [];
  const error = (input.error ?? "").trim();
  if (error) {
    const firstLine = error.split(/\r?\n/)[0]?.trim();
    if (firstLine) patterns.push(`失败成因：${firstLine}`);
  }
  const steps = (input.steps ?? []).filter(
    (step) => typeof step === "string" && step.trim().length > 0,
  );
  if (steps.length > 0) {
    const last = steps[steps.length - 1]!.trim();
    if (last) patterns.push(`避免首先执行：${last}`);
  }
  // 06-6 反思加"Token 浪费"维度（对齐 HarnessPro arXiv:2610.26770 轨迹诊断师）：
  // 除了"为什么失败"，还揪"哪些操作纯浪费"——重复调用同一工具、单步倾倒超长输出。
  // HarnessPro 的案例：配好邮件服务器后在无关配置文件上反复倾倒日志，单任务狂吞 251 万 token。
  const stepCounts = new Map<string, number>();
  for (const step of steps) {
    const key = step.trim().slice(0, 80);
    stepCounts.set(key, (stepCounts.get(key) ?? 0) + 1);
  }
  for (const [key, count] of stepCounts) {
    if (count >= 3) patterns.push(`避免重复执行：${key}（重复 ${count} 次，纯浪费 token）`);
  }
  const longStep = steps.find((s) => s.length > 2000);
  if (longStep) {
    patterns.push(`避免单步倾倒超长输出（${longStep.length} 字符）——用分页或 grep 缩小范围`);
  }
  return patterns;
}

/** 记一条轨迹；成功且攒够支撑就顺带试着提炼技能。 */
export function recordTrajectory(input: {
  intentText: string;
  steps: string[];
  ok: boolean;
  rating?: number;
  error?: string;
  conversationId?: number | null;
}): { intent: string; mined: boolean } {
  const intent = normalizeIntent(input.intentText);
  try {
    db.insert(agentTrajectories)
      .values({
        intent,
        intentText: (input.intentText ?? "").slice(0, 500),
        steps: JSON.stringify(input.steps ?? []),
        ok: input.ok ? 1 : 0,
        rating: input.rating ?? null,
        error: input.error?.slice(0, 500) ?? null,
        conversationId: input.conversationId ?? null,
      })
      .run();
  } catch {
    // 同 feedback：观测层不抛。
  }

  // 失败轨迹 → 反模式回填；成功轨迹 → 尝试提炼。
  if (!input.ok) {
    const anti = extractAntiPatterns({ steps: input.steps, error: input.error });
    if (anti.length > 0) backfillAntiPatterns(intent, anti);
    return { intent, mined: false };
  }
  return { intent, mined: tryDistill(intent) };
}

/** 读出某个意图下的成功轨迹步骤（最新的在前）。 */
function successSteps(intent: string, limit = 50): string[][] {
  try {
    const rows = db
      .select({ steps: agentTrajectories.steps })
      .from(agentTrajectories)
      .where(eq(agentTrajectories.intent, intent))
      .orderBy(desc(agentTrajectories.createdAt))
      .limit(limit)
      .all();
    return rows
      .filter((row) => row.steps)
      .map((row) => {
        try {
          const parsed = JSON.parse(row.steps!);
          return Array.isArray(parsed) ? parsed.map(String) : [];
        } catch {
          return [];
        }
      })
      .filter((steps) => steps.length > 0);
  } catch {
    return [];
  }
}

/** 尝试把一个意图提炼成技能；达标就落库（候选状态）。成功返回 true。 */
export function tryDistill(intent: string): boolean {
  const traces = successSteps(intent);
  const { minSupport, minConfidence } = predictMiningThresholds(traces.length);
  if (traces.length < minSupport) return false;

  const { steps, confidence } = distillSteps(traces);
  if (steps.length === 0 || confidence < minConfidence) return false;

  const skillId = `skill_${intent}`.toLowerCase();
  try {
    const existing = db
      .select()
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.skillId, skillId))
      .get();
    if (existing) {
      // 已存在就只更新支撑条数与置信度（步骤不动：避免把已验证过的技能改坏）。
      db.update(agentMinedSkills)
        .set({ support: traces.length, confidence })
        .where(eq(agentMinedSkills.skillId, skillId))
        .run();
      return false;
    }
    db.insert(agentMinedSkills)
      .values({
        skillId,
        intent,
        steps: JSON.stringify(steps),
        antiPatterns: null,
        support: traces.length,
        confidence,
      })
      .run();
    // T1: 能力维度分类（对齐 Trinity arXiv:2610.36077）—— 不按表面意图聚类，
    // 按底层能力需求建树。双键过渡：保留原 intent 作为旧键，
    // capabilities 作为新键（不直接 drop 旧列，对齐文档风险 3）。
    const capabilities = classifyCapability(intent, steps);
    logEvent({
      level: "info",
      source: "agent",
      event: "agent.evolve.skill_mined",
      message: `技能提炼产出候选：${skillId}（支撑 ${traces.length} 条，置信度 ${confidence.toFixed(2)}，能力维度=${capabilities.join("+")}）`,
      detail: { skillId, intent, support: traces.length, confidence, capabilities },
    });
    return true;
  } catch {
    return false;
  }
}

/** 把反模式回填进同名技能（技能不存在就忽略 —— 没有技能可避坑）。 */
export function backfillAntiPatterns(intent: string, antiPatterns: string[]): boolean {
  if (antiPatterns.length === 0) return false;
  const skillId = `skill_${intent}`.toLowerCase();
  try {
    const row = db
      .select()
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.skillId, skillId))
      .get();
    if (!row) return false;
    const existing: string[] = (() => {
      try {
        const parsed = JSON.parse(row.antiPatterns ?? "[]");
        return Array.isArray(parsed) ? parsed.map(String) : [];
      } catch {
        return [];
      }
    })();
    const merged = [...existing];
    for (const item of antiPatterns) if (!merged.includes(item)) merged.push(item);
    db.update(agentMinedSkills)
      .set({ antiPatterns: JSON.stringify(merged) })
      .where(eq(agentMinedSkills.skillId, skillId))
      .run();
    return true;
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.skill_mining.backfill_failed",
      message: `技能反模式回填失败（intent=${intent}）：${String(e)}`,
      detail: { intent, skillId, error: String(e) },
    });
    return false;
  }
}

/** 把所有够料的意图都过一遍提炼（后台循环调用）。返回本轮新产出的技能数。 */
export function mineSkills(): number {
  let mined = 0;
  try {
    const rows = db.select({ intent: agentTrajectories.intent }).from(agentTrajectories).all();
    const intents = [
      ...new Set(rows.map((row) => row.intent).filter((value): value is string => !!value)),
    ];
    for (const intent of intents) {
      if (tryDistill(intent)) mined += 1;
    }
  } catch {
    return mined;
  }
  return mined;
}

/** 候选技能列表（未采纳的在前，供自进化决定要不要采纳）。 */
export function listMinedSkills(): {
  skillId: string;
  intent: string;
  steps: string[];
  antiPatterns: string[];
  support: number;
  confidence: number;
  adopted: boolean;
}[] {
  try {
    return db
      .select()
      .from(agentMinedSkills)
      .all()
      .map((row) => ({
        skillId: row.skillId,
        intent: row.intent,
        steps: safeJsonArray(row.steps),
        antiPatterns: safeJsonArray(row.antiPatterns ?? "[]"),
        support: row.support,
        confidence: row.confidence,
        adopted: row.adopted === 1,
      }));
  } catch {
    return [];
  }
}

function safeJsonArray(raw: string): string[] {
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.map(String) : [];
  } catch {
    return [];
  }
}

/**
 * 采纳一条候选技能：真的写进中央技能库并标记生效。
 *
 * 这是**唯一会改动用户技能库**的动作，所以要求置信度达标才允许采纳，
 * 并且写文件前后都要 `muteSelfWrites()` —— 否则自己的写入会触发 watcher
 * 刷新风暴（见 skills/central-repo.ts）。
 */
export function adoptSkill(skillId: string): { ok: boolean; reason?: string } {
  try {
    const row = db
      .select()
      .from(agentMinedSkills)
      .where(eq(agentMinedSkills.skillId, skillId))
      .get();
    if (!row) return { ok: false, reason: "技能不存在" };
    if (row.adopted === 1) return { ok: false, reason: "已采纳过" };
    const { minConfidence } = predictMiningThresholds(row.support);
    if (row.confidence < minConfidence) {
      return {
        ok: false,
        reason: `置信度 ${row.confidence.toFixed(2)} 低于采纳门槛 ${minConfidence}`,
      };
    }

    // 对齐宪章合规检查（对齐 YANZHITI-EVO 的 AlignmentGuard）
    // 即使统计置信度达标，违反宪章的技能也一律不得采纳。
    const steps = safeJsonArray(row.steps);
    const anti = safeJsonArray(row.antiPatterns ?? "[]");
    const alignment = checkAlignment({
      skillId,
      intent: row.intent,
      steps,
      antiPatterns: anti,
      support: row.support,
      confidence: row.confidence,
    });
    if (!alignment.compliant) {
      const violated = alignment.violations.map((v) => `${v.ruleId}(${v.severity})`).join(", ");
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.evolve.skill_rejected_by_charter",
        message: `技能 ${skillId} 被宪章拒绝：${violated}`,
        detail: { skillId, violations: alignment.violations },
      });
      return { ok: false, reason: `宪章检查未通过：${violated}` };
    }

    const dir = centralSkillDir(skillId);
    if (!dir) return { ok: false, reason: `非法技能 id：${skillId}` };
    ensureCentralRepo();
    const body = [
      `# ${skillId}`,
      "",
      `由自进化从 ${row.support} 条成功轨迹中提炼（置信度 ${row.confidence.toFixed(2)}）。`,
      "",
      "## 推荐步骤",
      ...steps.map((step, index) => `${index + 1}. ${step}`),
      ...(anti.length > 0 ? ["", "## 已知坑（反模式）", ...anti.map((item) => `- ${item}`)] : []),
      "",
    ].join("\n");

    // 把关人：在验证集上对比新旧 body 分数，掉了就拒绝（对齐 WikiSkill 论文）。
    // 用同 intent 的历史成功轨迹当 ground truth，步骤覆盖率作代理分数，纯函数秒级返回。
    const oldBody = readCurrentSkillBody(skillId);
    const gate = gateSkillChange(row.intent, oldBody, body);
    if (!gate.accept) {
      logSkillGateRejection(skillId, row.intent, gate);
      return { ok: false, reason: `把关人拒绝：${gate.reason ?? "验证集分数退步"}` };
    }

    // G-C: 兼容性检查（对齐 RSI-Anything）—— 检查跨组件兼容性：
    // 路由键匹配 + 验证器适用 + 兄弟技能无冲突。不兼容 → 拒绝。
    const compat = checkSkillCompatibility({ skillId, intent: row.intent, steps });
    if (!compat.compatible) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.evolve.skill_rejected_by_compatibility",
        message: `技能 ${skillId} 兼容性检查未通过：${compat.reason}`,
        detail: { skillId, checks: compat.checks },
      });
      return { ok: false, reason: `兼容性检查未通过：${compat.reason}` };
    }

    // 保存版本快照（对齐 YANZHITI-EVO 的 ModelVersionManager）
    // 在写入新 SKILL.md 之前，先把当前内容存入版本表
    void saveSkillVersion({
      skillId,
      adoptedContent: body,
      competenceSnapshot: row.confidence.toFixed(2),
    });

    muteSelfWrites(1500);
    mkdirSync(dir, { recursive: true });
    writeFileSync(
      join(dir, "SKILL.md"),
      `---\nname: ${skillId}\ndescription: ${descriptionFor(row.intent, steps)}\n---\n\n${body}`,
      "utf8",
    );
    upsertSkill({
      id: skillId,
      name: skillId,
      description: descriptionFor(row.intent, steps),
      sourceType: "manual",
    });

    db.update(agentMinedSkills)
      .set({ adopted: 1, adoptedAt: Date.now() })
      .where(eq(agentMinedSkills.skillId, skillId))
      .run();

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.evolve.skill_adopted",
      message: `自进化技能已生效：${skillId}`,
      detail: { skillId, support: row.support, confidence: row.confidence },
    });
    return { ok: true };
  } catch (error) {
    return { ok: false, reason: error instanceof Error ? error.message : String(error) };
  }
}

/** 技能描述（frontmatter 的 description，也是模型在系统提示里看到的那句话）。 */
function descriptionFor(intent: string, steps: string[]): string {
  const preview = steps.slice(0, 3).join(" → ");
  return `${intent} 类任务的成型做法${preview ? `：${preview}` : ""}。由自进化提炼，按需 read_skill 查看完整步骤与已知坑。`;
}

/** 技能提炼现状（日志 / 状态展示用）。 */
export function miningSummary(): { skills: number; open: number; traces: number } {
  try {
    const skills = db.select().from(agentMinedSkills).all();
    const traces = db.select().from(agentTrajectories).all().length;
    return {
      skills: skills.length,
      open: skills.filter((row) => row.adopted !== 1).length,
      traces,
    };
  } catch {
    return { skills: 0, open: 0, traces: 0 };
  }
}
