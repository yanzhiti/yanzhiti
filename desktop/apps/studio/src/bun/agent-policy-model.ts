/**
 * 浏览器操作决策器（Policy Facade）—— 闭源 JEV BrowserPolicyModel 的开源移植。
 *
 * 职责：Agent 处于浏览器操作循环（最近一次工具是 browser_control）且页面快照
 * 可用时，把「下一步操作」从开放生成问题压缩成封闭选择题：
 *   - 动作菜单（buildBrowserMenu）：页面级（NAVIGATE/BACK/SCROLL/READ_TEXT）+
 *     元素级（CLICK/FILL/SELECT/SUBMIT，从快照元素编译）+ 元动作（HANDOFF/FINISH）；
 *   - JEV 评估（evaluateChoices）：本地 Skywork-Reward-V2 打出校准概率；
 *   - 路由（decideBrowserAction）：置信度 ≥ 阈值 → 输出 faux ToolCall 短路 LLM
 *     （hybrid 模式）；否则 HANDOFF 回退 LLM 并附恢复上下文。
 *
 * 三种模式（AGENT_POLICY_MODE，对齐原 SDK）：
 *   off    —— 不介入（默认）；
 *   shadow —— LLM 照常决策，JEV 后台并行评估，只记日志对比一致性（安全上线手段）；
 *   hybrid —— JEV 高置信直接输出 browser_control 调用，失败/不确定回退 LLM。
 *
 * 安全机制（对齐原 SDK 的 guard.py / intent.py）：
 *   - 决策携带快照 generation，执行前 policyGuard 校验页面未变（TOCTOU）；
 *   - 意图只做「字面值投影」（引号内容/URL/邮箱），绝不从页面文本推断 —— 防注入；
 *   - 失败 ≥2 次的目标在菜单里排除；同一状态指纹的重复决策直接回退（防死循环）。
 *
 * 契约：no_raise —— 任何路径失败都回退 LLM，绝不卡回合。
 */
import { fauxAssistantMessage, fauxToolCall } from "@earendil-works/pi-ai/providers/faux";
import {
  createAssistantMessageEventStream,
  type AssistantMessageEventStream,
} from "@earendil-works/pi-ai";
import type { AssistantMessage, ToolCall } from "@earendil-works/pi-ai";

import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import {
  evaluateChoices,
  jevEnabled,
  jevMinConfidence,
  type ChoiceQuestion,
} from "./agent-jev-evaluator";
import { getBrowserPageSnapshot, type BrowserPageSnapshot } from "./agent-browser";
import { getPolicyModelParams } from "./policy-model-params-detector";

// ---------------------------------------------------------------------------
// 配置与模式
// ---------------------------------------------------------------------------

export type PolicyMode = "off" | "shadow" | "hybrid";

export function policyMode(): PolicyMode {
  const v = getSetting("AGENT_POLICY_MODE");
  return v === "shadow" || v === "hybrid" ? v : "off";
}

/** 每会话 JEV 决策预算（对齐原 SDK max_decisions=40）。 */
const MAX_DECISIONS_PER_SESSION = 40;

// ---------------------------------------------------------------------------
// 意图字面值投影（原 SDK intent.py 的对应物：只提取，绝不推断）
// ---------------------------------------------------------------------------

export type IntentProjection = {
  /** 用户原话里被引号包住的片段（最可信的填写值）。 */
  quoted: string[];
  /** 出现在用户消息里的 URL。 */
  urls: string[];
  /** 邮箱（常见登录/注册场景的填写值）。 */
  emails: string[];
};

/** 从用户消息提取字面值。绝不从页面快照/工具结果提取 —— 防止页面注入成为参数。 */
export function projectIntent(userText: string): IntentProjection {
  const quoted: string[] = [];
  const urls: string[] = [];
  const emails: string[] = [];
  if (!userText) return { quoted, urls, emails };
  for (const m of userText.matchAll(/[“"']([^“”"']{1,80})[”"']/g)) {
    const v = m[1]?.trim();
    if (v) quoted.push(v);
  }
  for (const m of userText.matchAll(/https?:\/\/[^\s"'<>）)]+/g)) {
    const v = m[0];
    if (v) urls.push(v);
  }
  for (const m of userText.matchAll(/[^\s"'<>@，。]+@[^\s"'<>@，。]+\.[a-zA-Z]{2,}/g)) {
    const v = m[0];
    if (v) emails.push(v);
  }
  return { quoted, urls, emails };
}

/** 填写值优先级：引号内容 > 邮箱 > URL > null（没有可信值就不编 FILL 动作）。 */
export function pickFillValue(intent: IntentProjection): string | null {
  return intent.quoted[0] ?? intent.emails[0] ?? intent.urls[0] ?? null;
}

// ---------------------------------------------------------------------------
// 动作菜单编译（原 SDK build_menu 的对应物）
// ---------------------------------------------------------------------------

/** 菜单动作：JEV 只能从中选择，不能创造新动作。 */
export type MenuAction =
  | { id: string; kind: "page"; label: string; text: string; params: Record<string, unknown> }
  | { id: string; kind: "element"; label: string; text: string; params: Record<string, unknown> }
  | { id: "HANDOFF"; kind: "meta"; label: string; text: string }
  | { id: "FINISH"; kind: "meta"; label: string; text: string };

/**
 * 把页面快照编译成封闭菜单。覆盖度策略（对齐原 SDK 的能力分组）：
 * 每种 kind（link/input/select/click）至少保留若干个，避免菜单全是同一类。
 */
export function buildBrowserMenu(
  snapshot: BrowserPageSnapshot,
  intent: IntentProjection,
  opts: { excludeTargets?: Set<string> } = {},
): { actions: MenuAction[]; question: ChoiceQuestion } {
  const actions: MenuAction[] = [];
  const exclude = opts.excludeTargets ?? new Set<string>();

  // 页面级动作
  const navUrl = intent.urls[0];
  if (navUrl) {
    actions.push({
      id: "NAVIGATE",
      kind: "page",
      label: "NAVIGATE",
      text: `Navigate the browser to ${navUrl}.`,
      params: { action: "navigate", url: navUrl },
    });
  }
  actions.push({
    id: "SCROLL_DOWN",
    kind: "page",
    label: "SCROLL_DOWN",
    text: "Scroll the page down by 500 pixels to reveal more content.",
    params: { action: "scroll", direction: "down", amount: 500 },
  });
  actions.push({
    id: "READ_TEXT",
    kind: "page",
    label: "READ_TEXT",
    text: "Read the visible text of the current page to gather information.",
    params: { action: "get_text" },
  });

  // 元素级动作：按能力分组截断，保证覆盖度
  const byKind: Record<string, BrowserPageSnapshot["elements"]> = {
    link: [],
    input: [],
    select: [],
    click: [],
  };
  for (const el of snapshot.elements) {
    if (exclude.has(el.selector)) continue;
    (byKind[el.kind] ??= []).push(el);
  }
  const fillValue = pickFillValue(intent);
  const perKind = 6;
  for (const [kind, els] of Object.entries(byKind)) {
    for (const el of els.slice(0, perKind)) {
      const desc = el.text ? `"${el.text}"` : el.selector;
      if (kind === "input" && fillValue) {
        actions.push({
          id: `FILL:${el.selector}`,
          kind: "element",
          label: `FILL ${desc}`,
          text: `Type "${fillValue}" into the ${el.role} field ${desc}.`,
          params: { action: "type", selector: el.selector, text: fillValue },
        });
      } else if (kind === "select") {
        actions.push({
          id: `SELECT:${el.selector}`,
          kind: "element",
          label: `SELECT ${desc}`,
          text: `Open and choose an option in the select box ${desc}.`,
          params: { action: "click", selector: el.selector },
        });
      } else {
        actions.push({
          id: `CLICK:${el.selector}`,
          kind: "element",
          label: `CLICK ${desc}`,
          text: `Click the ${el.role} ${desc}.`,
          params: { action: "click", selector: el.selector },
        });
        if (kind === "input" && fillValue) {
          actions.push({
            id: `SUBMIT:${el.selector}`,
            kind: "element",
            label: `SUBMIT ${desc}`,
            text: `Type "${fillValue}" into ${desc} and press Enter to submit the search.`,
            params: { action: "type", selector: el.selector, text: fillValue, press_enter: true },
          });
        }
      }
    }
  }

  // 元动作（永远在场）：交回 LLM 推理 / 交回 LLM 作答
  actions.push({
    id: "HANDOFF",
    kind: "meta",
    label: "HANDOFF",
    text: "None of the above is clearly right — hand the decision back to the reasoning model.",
  });
  actions.push({
    id: "FINISH",
    kind: "meta",
    label: "FINISH",
    text: "The task appears complete on this page — hand back to the model to produce the final answer.",
  });

  // 自适应候选上限：基于页面元素数动态调整
  const { candidateLimit } = getPolicyModelParams(snapshot.elements.length, 0);
  const trimmed = actions.slice(0, candidateLimit);
  // 元动作绝不能被截掉（否则菜单失去安全出口）。
  if (!trimmed.some((a) => a.id === "HANDOFF")) {
    trimmed[trimmed.length - 1] = actions.find((a) => a.id === "HANDOFF")!;
  }
  if (!trimmed.some((a) => a.id === "FINISH")) {
    trimmed[trimmed.length - 2] = actions.find((a) => a.id === "FINISH")!;
  }

  const question: ChoiceQuestion = {
    prompt:
      `Task intent: complete the user's browser task.\n` +
      `Current page: ${snapshot.title} (${snapshot.url}).\n` +
      `Choose the single best next browser action.`,
    candidates: trimmed.map((a) => ({ id: a.id, text: a.text })),
  };
  return { actions: trimmed, question };
}

// ---------------------------------------------------------------------------
// 会话级决策状态（预算 / 失败目标 / 状态指纹）
// ---------------------------------------------------------------------------

type PolicySessionState = {
  decisions: number;
  failedTargets: Map<string, number>;
  lastFingerprint: string | null;
  /** 待执行决策的 generation（Guard 校验用）。 */
  pendingGeneration: number | null;
  /** shadow 模式下 JEV 最近一次建议（LLM 实际操作时对比一致性）。 */
  lastShadowSuggestion: string | null;
};

const sessionStates = new Map<string, PolicySessionState>();

function getState(conversationId: string): PolicySessionState {
  let s = sessionStates.get(conversationId);
  if (!s) {
    s = {
      decisions: 0,
      failedTargets: new Map(),
      lastFingerprint: null,
      pendingGeneration: null,
      lastShadowSuggestion: null,
    };
    sessionStates.set(conversationId, s);
  }
  return s;
}

export function resetPolicySession(conversationId: string): void {
  sessionStates.delete(conversationId);
}

/** Guard 消费后清空 pending。 */
export function consumePendingGeneration(conversationId: string): number | null {
  const s = sessionStates.get(conversationId);
  if (!s) return null;
  const g = s.pendingGeneration;
  s.pendingGeneration = null;
  return g;
}

// ---------------------------------------------------------------------------
// 会话判定 helper（agent.ts 的 streamFn 包装用；宽类型，不依赖 agent.ts 内部结构）
// ---------------------------------------------------------------------------

/**
 * 消息尾部是否处于浏览器工具循环：最后一条消息是 browser_control 的 toolResult
 * （即下一轮模型调用将决定"下一步浏览器操作"）。用户刚发言 → false（新指令，
 * 意图可能已变，决策应交给 LLM）。
 */
export function isBrowserLoop(
  messages: { role?: string; toolCallId?: string; content?: unknown }[],
): boolean {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (!msg) continue;
    if (msg.role === "user") return false;
    if (msg.role !== "toolResult") continue;
    const toolCallId = msg.toolCallId;
    for (let j = i - 1; j >= 0; j--) {
      const a = messages[j];
      if (!a || a.role !== "assistant" || !Array.isArray(a.content)) continue;
      const blocks = a.content as { type?: string; toolCallId?: string; name?: string }[];
      const tc = blocks.find((b) => b.type === "toolCall" && b.toolCallId === toolCallId);
      if (tc) return tc.name === "browser_control";
    }
    return false;
  }
  return false;
}

/** 最近一条用户消息的纯文本（意图投影的唯一可信来源）。 */
export function findLastUserText(messages: { role?: string; content?: unknown }[]): string {
  for (let i = messages.length - 1; i >= 0; i--) {
    const msg = messages[i];
    if (!msg || msg.role !== "user") continue;
    if (typeof msg.content === "string") return msg.content;
    if (Array.isArray(msg.content)) {
      const text = (msg.content as { type?: string; text?: string }[])
        .filter((b) => b.type === "text" && typeof b.text === "string")
        .map((b) => b.text)
        .join("\n");
      if (text) return text;
    }
  }
  return "";
}

/** 工具失败回执：目标失败计数 +1（供菜单排除）。 */
export function recordPolicyTargetFailure(conversationId: string, selector: string): void {
  const s = getState(conversationId);
  s.failedTargets.set(selector, (s.failedTargets.get(selector) ?? 0) + 1);
}

/** 工具成功回执：清掉该目标的失败计数。 */
export function recordPolicyTargetSuccess(conversationId: string, selector: string): void {
  getState(conversationId).failedTargets.delete(selector);
}

function stateFingerprint(snapshot: BrowserPageSnapshot, intent: IntentProjection): string {
  return `${snapshot.url}|${snapshot.generation}|${snapshot.elements.length}|${intent.quoted.join(",")}`;
}

// ---------------------------------------------------------------------------
// 决策与路由
// ---------------------------------------------------------------------------

export type PolicyDecision =
  | {
      kind: "call";
      toolCall: ToolCall;
      message: AssistantMessage;
      stream: AssistantMessageEventStream;
      confidence: number;
      actionId: string;
    }
  | { kind: "handoff"; reason: string; code: string; recovery: string }
  | { kind: "skip"; reason: string };

/** 构造 faux 流：内容为单个 browser_control ToolCall、stopReason=toolUse。 */
function makeFauxToolCallStream(params: Record<string, unknown>): {
  toolCall: ToolCall;
  message: AssistantMessage;
  stream: AssistantMessageEventStream;
} {
  const toolCall = fauxToolCall("browser_control", params as ToolCall["arguments"]);
  const message = fauxAssistantMessage([toolCall], { stopReason: "toolUse" });
  const stream = createAssistantMessageEventStream();
  stream.push({ type: "start", partial: message });
  stream.push({ type: "toolcall_start", contentIndex: 0, partial: message });
  stream.push({ type: "toolcall_end", contentIndex: 0, toolCall, partial: message });
  stream.push({ type: "done", reason: "toolUse", message });
  stream.end();
  return { toolCall, message, stream };
}

/** 回退时给 LLM 的恢复上下文（对齐原 SDK 的 fallback recovery context）。 */
function recoveryContext(code: string, reason: string, intent: IntentProjection): string {
  const lines = [
    "（浏览器操作决策器回退）",
    `原因：${reason}（${code}）`,
    intent.quoted.length ? `当前意图关键词：${intent.quoted.slice(0, 3).join(" / ")}` : "",
    "建议：直接用 browser_control 工具继续任务；若页面与预期不符，先 get_text 了解页面再操作。",
  ];
  return lines.filter(Boolean).join("\n");
}

/**
 * 决策入口。调用方（agent.ts 的 streamFn 包装）传入会话上下文。
 * 返回 handoff 时调用方应放行真实 LLM 请求（recovery 可注入下一轮消息）。
 */
export async function decideBrowserAction(input: {
  conversationId: string;
  /** 最近一条用户消息原文（意图投影的唯一可信来源）。 */
  userText: string;
}): Promise<PolicyDecision> {
  const mode = policyMode();
  if (mode === "off" || !jevEnabled()) return { kind: "skip", reason: "policy off" };

  const snapshot = getBrowserPageSnapshot();
  if (!snapshot) return { kind: "skip", reason: "无页面快照（浏览器操作尚未发生）" };

  const state = getState(input.conversationId);
  if (state.decisions >= MAX_DECISIONS_PER_SESSION) {
    return { kind: "handoff", reason: "决策预算耗尽", code: "policy_budget", recovery: "" };
  }

  const intent = projectIntent(input.userText);
  const fp = stateFingerprint(snapshot, intent);
  if (state.lastFingerprint === fp) {
    // 同一状态已决策过：上次的决策（若已执行）应已改变页面；没变说明卡住了。
    return {
      kind: "handoff",
      reason: "同一状态重复决策（可能死循环）",
      code: "policy_repeat_state",
      recovery: "",
    };
  }

  const exclude = new Set<string>();
  const { targetFailExclusion } = getPolicyModelParams(
    snapshot.elements.length,
    state.failedTargets.size,
  );
  for (const [selector, fails] of state.failedTargets) {
    if (fails >= targetFailExclusion) exclude.add(selector);
  }
  const { actions, question } = buildBrowserMenu(snapshot, intent, { excludeTargets: exclude });

  const r = await evaluateChoices(question);
  if (!r.ok) {
    logEvent({
      level: "debug",
      source: "jev",
      event: "jev.policy.fallback",
      message: r.error,
      detail: { code: r.code, mode },
    });
    return {
      kind: "handoff",
      reason: r.error,
      code: r.code,
      recovery: recoveryContext(r.code, r.error, intent),
    };
  }

  const { evaluation } = r;
  state.decisions += 1;
  state.lastFingerprint = fp;

  logEvent({
    level: "info",
    source: "jev",
    event: "jev.policy.decision",
    message: `JEV 决策：${evaluation.topId}（confidence=${evaluation.confidence.toFixed(3)}，模式=${mode}）`,
    detail: {
      topId: evaluation.topId,
      confidence: evaluation.confidence,
      mode,
      candidates: actions.length,
    },
  });

  // shadow 模式：只记录，不影响路由（LLM 照常生成；一致性统计由 app.log 侧聚合）。
  if (mode === "shadow") {
    state.lastShadowSuggestion = evaluation.topId;
    return {
      kind: "skip",
      reason: `shadow：JEV 建议 ${evaluation.topId}（${evaluation.confidence.toFixed(3)}）`,
    };
  }

  // hybrid：元动作或低置信 → 回退 LLM
  if (evaluation.topId === "HANDOFF" || evaluation.topId === "FINISH") {
    return {
      kind: "handoff",
      reason: `JEV 选择 ${evaluation.topId}`,
      code: `policy_${evaluation.topId.toLowerCase()}`,
      recovery: recoveryContext(
        evaluation.topId,
        `JEV 判定应交回推理模型（${evaluation.topId}）`,
        intent,
      ),
    };
  }
  if (evaluation.confidence < jevMinConfidence()) {
    return {
      kind: "handoff",
      reason: `置信度不足（${evaluation.confidence.toFixed(3)} < ${jevMinConfidence()}）`,
      code: "policy_low_confidence",
      recovery: recoveryContext(
        "policy_low_confidence",
        `JEV 置信度 ${evaluation.confidence.toFixed(3)} 低于阈值`,
        intent,
      ),
    };
  }

  // 高置信具体动作 → faux ToolCall 短路 LLM
  const chosen = actions.find((a) => a.id === evaluation.topId);
  if (!chosen || (chosen.kind !== "page" && chosen.kind !== "element")) {
    return { kind: "handoff", reason: "菜单项缺失", code: "policy_bad_menu", recovery: "" };
  }
  state.pendingGeneration = snapshot.generation;
  const faux = makeFauxToolCallStream(chosen.params);
  return {
    kind: "call",
    toolCall: faux.toolCall,
    message: faux.message,
    stream: faux.stream,
    confidence: evaluation.confidence,
    actionId: chosen.id,
  };
}

/**
 * Guard：faux ToolCall 执行前校验页面未变（TOCTOU 防护，guard.py 对应物）。
 * 返回 null = 通过；返回诊断 = 拒绝执行。
 */
export function policyGuard(conversationId: string): { code: string; message: string } | null {
  const state = sessionStates.get(conversationId);
  if (!state || state.pendingGeneration == null) return null;
  const snapshot = getBrowserPageSnapshot();
  const decided = state.pendingGeneration;
  state.pendingGeneration = null;
  if (!snapshot || snapshot.generation !== decided) {
    logEvent({
      level: "warn",
      source: "jev",
      event: "jev.policy.stale_page",
      message: `决策后页面已变化（决策于 generation ${decided}，当前 ${snapshot?.generation ?? "无快照"}）`,
    });
    return {
      code: "browser_policy_stale_page",
      message: "决策后页面已变化，JEV 决策失效，已回退模型决策。",
    };
  }
  return null;
}

/** shadow 一致性判定：JEV 建议与 LLM 实际操作是否同一动作（精确目标命中 → 同类动作兜底）。 */
function shadowActionMatches(
  suggestionId: string,
  llmAction: string,
  llmSelector?: string,
): boolean {
  if (
    llmSelector &&
    (suggestionId === `CLICK:${llmSelector}` ||
      suggestionId === `FILL:${llmSelector}` ||
      suggestionId === `SUBMIT:${llmSelector}` ||
      suggestionId === `SELECT:${llmSelector}`)
  ) {
    return true;
  }
  const prefix = suggestionId.split(":")[0] ?? "";
  const kinds: Record<string, string[]> = {
    NAVIGATE: ["navigate"],
    SCROLL_DOWN: ["scroll"],
    READ_TEXT: ["get_text"],
    CLICK: ["click"],
    SELECT: ["click"],
    FILL: ["type"],
    SUBMIT: ["type"],
  };
  return (kinds[prefix] ?? []).includes(llmAction);
}

/**
 * shadow 一致性记录：LLM 实际发出的 browser_control vs JEV 建议。
 * 由 agent.ts 的 tool_execution_end（browser_control）调用。
 */
export function recordShadowOutcome(
  conversationId: string,
  llmAction: string,
  llmSelector?: string,
): void {
  if (policyMode() !== "shadow") return;

  const state = sessionStates.get(conversationId);
  const suggestion = state?.lastShadowSuggestion ?? null;
  if (state) state.lastShadowSuggestion = null;
  const agree = suggestion != null && shadowActionMatches(suggestion, llmAction, llmSelector);

  logEvent({
    level: "info",
    source: "jev",
    event: "jev.policy.shadow_llm",
    message:
      `LLM 实际操作：${llmAction}${llmSelector ? `（${llmSelector}）` : ""}；` +
      `JEV 建议：${suggestion ?? "无"}${suggestion ? (agree ? "（一致）" : "（不一致）") : ""}`,
    detail: { llmAction, llmSelector, suggestion, agree },
  });
}
