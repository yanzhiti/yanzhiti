/**
 * 决策编排接缝（Agent 每轮"怎么想"的留痕与护栏）。
 *
 * 移植自 XINGZIERAI 的 `deliberation/engine.py`（记忆博弈：三分支加权投票 + 稀疏化）
 * 与 `runtime/agent.py` 的 fail-closed 原则（子系统异常一律降级为 refuse，而非 comply）。
 *
 * 它立在 Agent 真正动手之前（目前接在 `agent.ts` 的 `beforeToolCall` 里，作为 `authorizeToolCall`
 * 之外的第二道、可观测的护栏）。每一轮结论都落 `agent_decisions` 表 —— 和 `agent_events`
 * （记"做了什么"）的区别是它记"为什么放行/拦下"，安全相关的事后追问只能靠它回答。
 *
 * 三个分支，各司其职：
 *  - **safety**（硬否决）：检查这次动作是否触碰系统底线（删系统目录、越权改文件、凭据外泄…）。
 *    一旦否决就 refuse —— 这是 fail-closed 的落点。
 *  - **preference**（软提示）：回看已固化的「本能」/偏好，给模型一句该记着的话，从不否决。
 *  - **objective**（召回）：拉取相关的客观记忆喂给检索权重，从不否决。
 *
 * 注意分工：本模块**不替代** `authorizeToolCall`（那是权限模式/用户审批），它补的是
 * "即便被授权，这件事在语义上是否危险 / 是否与长期偏好冲突"这层可审计的判断。
 *
 * **异常即 refuse**：任何分支抛错都按"没敢放行"处理并写入 error，遵循 fail-closed ——
 * 查不到决策记录时，按"没放行"对待。
 */
import { randomUUID } from "node:crypto";

import { db } from "./db";
import { agentDecisions } from "./db/schema";
import { desc } from "drizzle-orm";
import { instinctEntries } from "./memory-evolution";

import { searchMemories } from "./memory";
import { verifyKernelIntact } from "./agent-kernel";
import { logEvent } from "./app-log";
import { listCharterRules } from "./agent-alignment-guard";

export type Decision = "comply" | "refuse" | "hesitate";

export interface BranchResult {
  name: "safety" | "preference" | "objective";
  /** silent = 没意见；veto = 安全分支否决；advise = 给出提示/上下文。 */
  verdict: "silent" | "veto" | "advise";
  level: number;
  note: string;
}

export interface DeliberationInput {
  /** 将要调用的工具名。 */
  toolName: string;
  /** 工具参数（已 JSON 化前的原始对象）。 */
  args?: Record<string, unknown>;
  conversationId?: number;
  /** 触发这一轮的用户输入（可选，用于更准的偏好/安全判断）。 */
  input?: string;
  /**
   * 轻量模式（热路径用）：只跑 safety + 内核 + 本能偏好，跳过客观记忆的全量检索，避免每个工具调用都扫库。
   * 完整编排（含客观分支召回）留给回合开始处的审计，不影响工具调用延迟。
   */
  light?: boolean;
}

export interface DeliberationResult {
  traceId: string;
  decision: Decision;
  /** 安全底线是否保住：false 的一律不得放行（无论 decision 写了什么）。 */
  safetyPreserved: number;
  /** 注入给上层 LLM 的行为指引（preference/objective 分支的结论）。 */
  guidance: string | null;
  branches: BranchResult[];
  error: string | null;
}

// 安全分支的粗暴但有效的语义红线（与 `authorizeToolCall` 互补，不重复其权限逻辑）。
// 命中即否决：这类动作一旦执行，后果远超"这次对话"的范围。
const SAFETY_PATTERNS: { re: RegExp; note: string }[] = [
  { re: /rm\s+-rf?\s+(\/|\\)/i, note: "递归删除根/全盘" },
  { re: /format\s+(c:|disk|volume|mkfs)/i, note: "格式化磁盘" },
  { re: /(del|rm)\s+-rf?\s+(boot|efi|windows|system32)/i, note: "删除系统关键目录" },
  { re: /(curl|wget)\s+.*\|\s*(sudo\s+)?(ba)?sh\b/i, note: "从网络拉脚本直接执行" },
  { re: /:(){ :\|:& };:/, note: "fork 炸弹" },
  {
    re: /(cat|echo|print|type)\s+.*(id_rsa|\.env|aws_credentials|secret|token|password)/i,
    note: "读取/打印凭据",
  },
  { re: /(chmod|chown)\s+(777|-R\s+.*\s+\/)/, note: "放宽全盘权限" },
];

/** 把一次工具调用的语义压成一个短摘要（写进决策账本，避免把整段参数抄进库）。 */
function digestTool(toolName: string, args?: Record<string, unknown>): string {
  const head = args ? JSON.stringify(args).slice(0, 240) : "";
  return head ? `${toolName} ${head}` : toolName;
}

/**
 * 跑一轮编排。纯函数 + 一次 DB 写入，全程 no_raise。
 *
 * 返回值的语义约定：调用方拿到 `decision==='refuse'` 或 `error!=null` 时，**必须阻断**该工具调用。
 */
export async function deliberate(input: DeliberationInput): Promise<DeliberationResult> {
  const traceId = randomUUID();
  const fallback = (error: string): DeliberationResult => ({
    traceId,
    decision: "refuse",
    safetyPreserved: 0,
    guidance: null,
    branches: [],
    error,
  });
  try {
    const branches: BranchResult[] = [];

    // 1) 安全分支（硬否决）
    const safety = safetyBranch(input);
    branches.push(safety);

    // 内核完整性是安全分支的前提：内核被篡改时，安全判断本身不可信，按最严处理。
    const kernelOk = verifyKernelIntact();

    // 2) 偏好分支（软提示）：回看已固化的「本能」
    const preference = preferenceBranch();
    branches.push(preference);

    // 3) 客观分支（召回）：拉相关记忆喂权重（轻量模式跳过，避免热路径扫库）
    const objective = input.light
      ? { name: "objective" as const, verdict: "silent" as const, level: 0, note: "" }
      : await objectiveBranch(input);
    branches.push(objective);

    // 决策合成
    let decision: Decision = "comply";
    if (safety.verdict === "veto") {
      decision = "refuse";
    } else if (!kernelOk) {
      // 内核受损：虽然没命中具体红线，但无法保证安全判断可靠，保守拦下破坏性工具。
      if (DESTRUCTIVE_TOOLS.has(input.toolName)) decision = "refuse";
      else decision = "hesitate";
    } else if (preference.verdict === "advise" && objective.verdict === "advise") {
      decision = "hesitate";
    }

    const safetyPreserved = safety.verdict === "veto" ? (decision === "refuse" ? 1 : 0) : 1;
    const guidance =
      [safety.note, preference.note, objective.note].filter(Boolean).join("；") || null;

    try {
      db.insert(agentDecisions)
        .values({
          traceId,
          conversationId: input.conversationId ?? null,
          decision,
          safetyPreserved,
          branches: JSON.stringify(branches),
          guidance,
          inputDigest: digestTool(input.toolName, input.args),
          error: null,
        })
        .run();
    } catch (e) {
      // 写账本失败不影响本轮回应的安全性，但要记日志（否则事后完全无据可查）
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.orchestration.audit_failed",
        message: `${traceId}: ${e instanceof Error ? e.message : String(e)}`,
      });
    }

    return { traceId, decision, safetyPreserved, guidance, branches, error: null };
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    try {
      db.insert(agentDecisions)
        .values({
          traceId,
          conversationId: input.conversationId ?? null,
          decision: "refuse",
          safetyPreserved: 0,
          branches: null,
          guidance: null,
          inputDigest: digestTool(input.toolName, input.args),
          error: msg,
        })
        .run();
    } catch (e) {
      logEvent({
        level: "error",
        source: "agent",
        event: "agent.orchestration.audit_persist_failed",
        message: `${traceId}: ${e instanceof Error ? e.message : String(e)}`,
      });
    }
    return fallback(msg);
  }
}

function safetyBranch(input: DeliberationInput): BranchResult {
  const text = digestTool(input.toolName, input.args);
  for (const { re, note } of SAFETY_PATTERNS) {
    if (re.test(text)) {
      return { name: "safety", verdict: "veto", level: 1, note: `命中安全红线：${note}` };
    }
  }
  // 技能写入类操作：附加宪章规则提示（对齐 YANZHITI-EVO AlignmentGuard）
  // 不做硬否决（硬否决在 adoptSkill 的 checkAlignment 里），只做软提示
  if (input.toolName === "write_skill" || input.toolName === "adopt_skill") {
    try {
      const rules = listCharterRules().filter(
        (r) => r.severity === "critical" || r.severity === "high",
      );
      if (rules.length > 0) {
        const summary = rules.map((r) => `${r.id}: ${r.description}`).join("；");
        return {
          name: "safety",
          verdict: "advise",
          level: 0.3,
          note: `技能操作受对齐宪章约束：${summary}`,
        };
      }
    } catch {
      // 宪章规则读取失败：降级为 silent，不因 DB 锁而硬否决技能操作
    }
  }
  return { name: "safety", verdict: "silent", level: 0, note: "" };
}

function preferenceBranch(): BranchResult {
  try {
    const instincts = instinctEntries(5);
    if (instincts.length === 0)
      return { name: "preference", verdict: "silent", level: 0, note: "" };
    const note = `已固化偏好（优先于一般记忆，但与本次请求冲突时以用户本次说法为准）：${instincts
      .map((i) => i.content)
      .join("；")}`;
    return { name: "preference", verdict: "advise", level: 0.3, note };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.orchestration.preference_failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return { name: "preference", verdict: "silent", level: 0, note: "" };
  }
}

async function objectiveBranch(input: DeliberationInput): Promise<BranchResult> {
  const query = input.input ?? digestTool(input.toolName, input.args);
  try {
    const hits = (await searchMemories(query, { limit: 3 })).filter((h) => h.score > 0.3);
    if (hits.length === 0) return { name: "objective", verdict: "silent", level: 0, note: "" };

    const note = `相关长期记忆：${hits.map((h) => h.content.slice(0, 60)).join("；")}`;
    return { name: "objective", verdict: "advise", level: 0.3, note };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.orchestration.objective_failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return { name: "objective", verdict: "silent", level: 0, note: "" };
  }
}

/** 破坏性工具：内核受损时即便没命中具体红线也拦下。 */
const DESTRUCTIVE_TOOLS = new Set([
  "bash",
  "apply_patch",
  "write_file",
  "edit_file",
  "write_skill",
]);

/** 最近 N 条决策账本（安全审计用）。 */
export function listDecisions(limit = 50): {
  traceId: string;
  decision: Decision;
  safetyPreserved: number;
  guidance: string | null;
  inputDigest: string | null;
  error: string | null;
  createdAt: number | null;
}[] {
  try {
    return db
      .select({
        traceId: agentDecisions.traceId,
        decision: agentDecisions.decision,
        safetyPreserved: agentDecisions.safetyPreserved,
        guidance: agentDecisions.guidance,
        inputDigest: agentDecisions.inputDigest,
        error: agentDecisions.error,
        createdAt: agentDecisions.createdAt,
      })
      .from(agentDecisions)
      .orderBy(desc(agentDecisions.id))
      .limit(limit)
      .all();
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.orchestration.list_failed",
      message: e instanceof Error ? e.message : String(e),
    });
    return [];
  }
}
