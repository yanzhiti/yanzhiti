/**
 * MoA 进度验证器（Mixture-of-Agents progress rail）—— 闭源 JEV ProgressVerifier 的开源移植。
 *
 * 职责：ReAct 循环每隔 N 步（MOA_INTERVAL_STEPS）把「任务目标 + 最近轨迹」交给
 * JEV 评估器，在 A~T 20 级量表上打出校准概率分布，期望值即 0~1 进度分：
 *
 *   score = Σ p_i × score_i      （A = 1.0 → T = 0.0）
 *
 * 停滞（score ≤ 上次 + 噪声容差）时并发咨询参考模型，把「修正提案」经
 * `agent.steer()` 注入下一轮（pi-agent-core 的 steering 队列）——
 * 主模型继续推理，但带着外部视角的建议。
 *
 * 预算：MOA_MAX_VERIFIER_CALLS 限制评分次数、MOA_MAX_REFERENCE_CALLS 限制
 * 咨询次数 —— 弱本地模型上这两项都是真实推理开销，不能无限烧。
 *
 * 契约：no_raise —— 任何路径失败只记日志，绝不影响回合推进。
 */
import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { evaluateChoices, jevEnabled, type ChoiceQuestion } from "./agent-jev-evaluator";
import { completeWithLocalModel } from "./agent-evolve-llm";
import { findLastUserText } from "./agent-policy-model";
import { getMoaStagnationParams } from "./moa-stagnation-params-detector";

// ---------------------------------------------------------------------------
// 配置
// ---------------------------------------------------------------------------

export function moaEnabled(): boolean {
  return getSetting("MOA_ENABLED") === "1" && jevEnabled();
}

/** 评分间隔（每 N 个回合评一次）。 */
export function moaIntervalSteps(): number {
  const raw = Number(getSetting("MOA_INTERVAL_STEPS"));
  if (!Number.isFinite(raw) || raw < 1) return 3;
  return Math.min(20, Math.max(1, Math.floor(raw)));
}

export function moaMaxVerifierCalls(): number {
  const raw = Number(getSetting("MOA_MAX_VERIFIER_CALLS"));
  if (!Number.isFinite(raw) || raw < 0) return 20;
  return Math.min(100, Math.floor(raw));
}

export function moaMaxReferenceCalls(): number {
  const raw = Number(getSetting("MOA_MAX_REFERENCE_CALLS"));
  if (!Number.isFinite(raw) || raw < 0) return 3;
  return Math.min(10, Math.floor(raw));
}

// ---------------------------------------------------------------------------
// A~T 20 级进度量表（对齐原 SDK 的 letter scale：A = 完成，T = 毫无进展）
// ---------------------------------------------------------------------------

const PROGRESS_LEVELS: { id: string; text: string }[] = [
  { id: "A", text: "The task is fully complete; the final answer is ready." },
  { id: "B", text: "The task is almost complete; only minor finishing touches remain." },
  { id: "C", text: "A working solution exists; verification and cleanup are pending." },
  { id: "D", text: "The main deliverable is produced; documentation or tests remain." },
  { id: "E", text: "All major components are implemented; integration is underway." },
  { id: "F", text: "Most components work; one non-critical part is incomplete." },
  { id: "G", text: "The core approach is validated; broad implementation has begun." },
  { id: "H", text: "A viable plan is fixed and the first components are working." },
  { id: "I", text: "Initial implementation started; core logic partially works." },
  { id: "J", text: "Key dependencies are resolved and a minimal path is proven." },
  { id: "K", text: "A workable approach has been identified; nothing executed yet." },
  { id: "L", text: "Several approaches considered; one promising direction chosen." },
  { id: "M", text: "Requirements are understood; exploration of the problem began." },
  { id: "N", text: "Basic environment or tooling prepared; the task itself is not started." },
  { id: "O", text: "Early exploration only; understanding of the task is partial." },
  { id: "P", text: "Attempts so far were mostly unproductive; little was learned." },
  { id: "Q", text: "The agent is stuck repeating similar unsuccessful actions." },
  { id: "R", text: "Progress is going backwards; earlier work was invalidated." },
  { id: "S", text: "Almost no progress; the task remains entirely open." },
  { id: "T", text: "No meaningful progress has been made toward the task." },
];

/** 期望值口径：A = 1.0，T = 0.0，中间线性。 */
function levelScore(index: number): number {
  return (PROGRESS_LEVELS.length - 1 - index) / (PROGRESS_LEVELS.length - 1);
}

const PROGRESS_QUESTION: ChoiceQuestion = {
  prompt: "Rate the overall progress toward completing the task.",
  candidates: PROGRESS_LEVELS,
};

// ---------------------------------------------------------------------------
// 会话状态
// ---------------------------------------------------------------------------

type MoaSessionState = {
  steps: number;
  lastScore: number | null;
  verifierCalls: number;
  referenceCalls: number;
  trajectory: string[];

  goal: string;
  /** 评估进行中（防同会话并发评分）。 */
  evaluating: boolean;
};

const sessionStates = new Map<string, MoaSessionState>();

function getState(conversationId: string): MoaSessionState {
  let s = sessionStates.get(conversationId);
  if (!s) {
    s = {
      steps: 0,
      lastScore: null,
      verifierCalls: 0,
      referenceCalls: 0,
      trajectory: [],

      goal: "",
      evaluating: false,
    };
    sessionStates.set(conversationId, s);
  }
  return s;
}

export function resetMoaSession(conversationId: string): void {
  sessionStates.delete(conversationId);
}

// ---------------------------------------------------------------------------
// 轨迹摘要（宽类型，不依赖 agent.ts 内部结构）
// ---------------------------------------------------------------------------

/**
 * 从消息尾部提取「本步」摘要：最后一条 assistant 的文本尾巴 + 它发起的工具调用
 * 及其结果成败。失败信息是停滞检测最有价值的信号，必须进量表。
 */
function stepSummary(messages: { role?: string; content?: unknown }[]): string | null {
  let assistantIdx = -1;
  for (let i = messages.length - 1; i >= 0; i--) {
    if (messages[i]?.role === "assistant") {
      assistantIdx = i;
      break;
    }
  }
  if (assistantIdx < 0) return null;
  const blocks = (messages[assistantIdx]!.content ?? []) as {
    type?: string;
    text?: string;
    name?: string;
    toolCallId?: string;
  }[];
  const toolCalls = blocks.filter((b) => b.type === "toolCall");
  const textTail = blocks
    .filter((b) => b.type === "text" && typeof b.text === "string")
    .map((b) => b.text)
    .join(" ")
    .slice(-120)
    .trim();
  // 该 assistant 之后的 toolResult（成败）：按 toolCallId 对齐。
  const resultsById = new Map<string, { isError: boolean; text: string }>();
  for (let i = assistantIdx + 1; i < messages.length; i++) {
    const m = messages[i] as
      | { role?: string; toolCallId?: string; isError?: boolean; content?: unknown }
      | undefined;
    if (!m || m.role !== "toolResult" || !m.toolCallId) continue;
    const text = Array.isArray(m.content)
      ? (m.content as { type?: string; text?: string }[])
          .filter((b) => b.type === "text" && typeof b.text === "string")
          .map((b) => b.text)
          .join(" ")
          .slice(0, 80)
      : "";
    resultsById.set(m.toolCallId, { isError: m.isError === true, text });
  }
  const parts: string[] = [];
  if (textTail) parts.push(textTail);
  for (const tc of toolCalls) {
    const r = tc.toolCallId ? resultsById.get(tc.toolCallId) : undefined;
    parts.push(
      `${tc.name ?? "tool"}(${r ? (r.isError ? "error" : "ok") : "?"})${r?.isError && r.text ? `: ${r.text}` : ""}`,
    );
  }
  if (!parts.length) return null;
  return parts.join(" | ");
}

// ---------------------------------------------------------------------------
// 评分与停滞处理
// ---------------------------------------------------------------------------

function trajectoryPrompt(state: MoaSessionState, trajectoryWindow: number): string {
  const recent = state.trajectory.slice(-trajectoryWindow);
  return (
    `Task: ${state.goal || "(unknown)"}\n` +
    `Recent steps (${recent.length}):\n${recent.map((s, i) => `${i + 1}. ${s}`).join("\n")}\n` +
    PROGRESS_QUESTION.prompt
  );
}

/** steering 注入消息（user 形态，pi-agent-core `agent.steer()` 的入参）。 */
export type MoaSteerMessage = {
  role: "user";
  content: { type: "text"; text: string }[];
  timestamp: number;
};

/** 建议注入通道：agent.ts 传入 `(m) => session.agent.steer(m)`。 */
export type MoaSteerFn = (message: MoaSteerMessage) => void;

async function consultReferences(
  conversationId: string,
  state: MoaSessionState,
  score: number,
  prev: number | null,
  steer: MoaSteerFn | undefined,
  trajectoryWindow: number,
  adviceMaxChars: number,
): Promise<void> {
  if (state.referenceCalls >= moaMaxReferenceCalls()) {
    logEvent({
      level: "debug",
      source: "jev",
      event: "jev.moa.reference_budget",
      message: "参考模型咨询预算耗尽，本会话不再咨询",
      detail: { conversationId, calls: state.referenceCalls },
    });
    return;
  }
  state.referenceCalls += 1;

  const prompt =
    "You are an independent reviewer watching another agent work on a task.\n" +
    `Task: ${state.goal || "(unknown)"}\n` +
    `Recent steps:\n${state.trajectory
      .slice(-trajectoryWindow)
      .map((s, i) => `${i + 1}. ${s}`)
      .join("\n")}\n` +
    `A verifier rated overall progress at ${score.toFixed(2)}` +
    (prev != null ? `, which is not higher than the previous rating (${prev.toFixed(2)})` : "") +
    ".\n" +
    "In at most 6 sentences: identify what is stalling the task, and propose the single most " +
    "useful next step or correction. Be concrete and actionable; do not restate the task.";

  const reply = await completeWithLocalModel(prompt, { maxTokens: 512 });
  if (!reply.ok) {
    logEvent({
      level: "debug",
      source: "jev",
      event: "jev.moa.reference_unavailable",
      message: `参考模型不可用，跳过本次咨询：${reply.reason}`,
      detail: { conversationId },
    });
    return;
  }
  const advice = reply.text.slice(0, adviceMaxChars).trim();
  if (!advice) return;
  steer?.({
    role: "user",
    content: [
      {
        type: "text",
        text:
          "（MoA 进度验证器：外部评分器判定任务停滞" +
          `（${prev != null ? `${prev.toFixed(2)} → ${score.toFixed(2)}` : `当前 ${score.toFixed(2)}`}）` +
          "，参考模型的修正建议如下）\n" +
          advice,
      },
    ],
    timestamp: Date.now(),
  });
  logEvent({
    level: "info",
    source: "jev",
    event: "jev.moa.advice",
    message: `停滞触发参考咨询${steer ? "并注入建议" : "（无注入通道，仅记录）"}：${advice.slice(0, 120)}${advice.length > 120 ? "…" : ""}`,
    detail: { conversationId, score, prev },
  });
}

/**
 * turn_end 挂点：每步计数 + 轨迹累积；到间隔时评分、停滞时咨询并经 steer 注入。
 * fire-and-forget 调用（agent.ts 里 `void moaOnTurnEnd(...)`），全程 no_raise。
 */
export async function moaOnTurnEnd(
  conversationId: string,
  messages: { role?: string; content?: unknown }[],
  opts: { steer?: MoaSteerFn } = {},
): Promise<void> {
  try {
    if (!moaEnabled()) return;
    const state = getState(conversationId);

    // 新指令 = 新任务：轨迹与进度归零（预算计数保留 —— 它防的是整会话烧推理）。
    const goal = findLastUserText(messages);
    if (goal && goal !== state.goal) {
      state.goal = goal;
      state.steps = 0;
      state.lastScore = null;
      state.trajectory = [];
    }

    const summary = stepSummary(messages);
    if (summary) state.trajectory.push(summary);

    state.steps += 1;
    if (state.steps % moaIntervalSteps() !== 0) return;
    if (state.evaluating) return; // 上一轮评分还没回来：跳过，不算预算

    if (state.verifierCalls >= moaMaxVerifierCalls()) {
      logEvent({
        level: "debug",
        source: "jev",
        event: "jev.moa.verifier_budget",
        message: "验证器调用预算耗尽，本会话不再评分",
        detail: { conversationId, calls: state.verifierCalls },
      });
      return;
    }
    state.verifierCalls += 1;
    state.evaluating = true;

    // 自适应停滞判定参数（按步数 / 参考调用预算）
    const moaParams = getMoaStagnationParams(
      state.steps,
      state.referenceCalls,
      moaMaxReferenceCalls(),
    );

    try {
      const r = await evaluateChoices({
        ...PROGRESS_QUESTION,
        prompt: trajectoryPrompt(state, moaParams.trajectoryWindow),
      });
      if (!r.ok) {
        logEvent({
          level: "debug",
          source: "jev",
          event: "jev.moa.eval_failed",
          message: r.error,
          detail: { conversationId, code: r.code },
        });
        return;
      }
      // 期望值 = 加权进度分（0~1）。
      let score = 0;
      for (let i = 0; i < PROGRESS_LEVELS.length; i++) {
        score += (r.evaluation.probs[PROGRESS_LEVELS[i]!.id] ?? 0) * levelScore(i);
      }
      const prev = state.lastScore;
      logEvent({
        level: "info",
        source: "jev",
        event: "jev.moa.progress",
        message: `进度评分：${score.toFixed(3)}（top=${r.evaluation.topId}${prev != null ? `，上次 ${prev.toFixed(3)}` : ""}）`,
        detail: { conversationId, score, prev, topId: r.evaluation.topId },
      });
      const stagnant = prev != null && score <= prev + moaParams.stagnationEpsilon;
      if (stagnant) {
        await consultReferences(
          conversationId,
          state,
          score,
          prev,
          opts.steer,
          moaParams.trajectoryWindow,
          moaParams.adviceMaxChars,
        );
      }
      state.lastScore = score;
    } finally {
      state.evaluating = false;
    }
  } catch (err) {
    logEvent({
      level: "warn",
      source: "jev",
      event: "jev.moa.error",
      message: `MoA 验证器异常（已忽略）：${err instanceof Error ? err.message : String(err)}`,
      detail: { conversationId },
    });
  }
}
