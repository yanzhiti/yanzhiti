/**
 * Verify-before-done 结构门（对齐 Claude Code 的 verify-then-complete 闭环）。
 *
 * A4 改造：完成判定去关键词化。
 *
 * 原实现（已废弃）：正文包含"完成/done/搞定"等关键词 → 判定为声称完成。
 * 问题：
 * - "尚未完成"会误触发（包含"完成"）
 * - "已经修好"会漏触发（不含关键词表里的词）
 * - "任务完成不了"会误触发
 *
 * 新实现：结构信号优先 + 否定保护。
 * 1. **结构信号**：回合即将结束（无待处理工具调用）+ 回合正文长度 > 20 字符
 *    （短回复如"好的"不算声称完成）
 * 2. **否定保护**：正文包含否定词（"未完成"/"无法完成"/"还没完成"/"not done"/"can't"）
 *    → 不算声称完成
 * 3. **关键词法降级为 shadow 对照**：保留旧关键词判定函数，仅用于统计误触发率，
 *    不作为实际判定依据
 *
 * 开关：AGENT_VERIFY_GATE_MODE（off / shadow / on），默认 on。
 */
import { logEvent } from "./app-log";
import { getSetting } from "./db/settings";
import { resolveAutoMode } from "./agent-model-tier";
import {
  PENDING_VERIFY_MAX_BYPASS,
  DEPRECATED_COMPLETION_KEYWORDS,
  PENDING_VERIFY_MIN_TEXT_LENGTH,
  PENDING_VERIFY_NEGATION_PATTERNS,
  UNPARSED_TOOL_CALL_TAGS,
} from "./agent-scaffold-params";

export type VerifyGateMode = "off" | "shadow" | "on";

export function verifyGateMode(): VerifyGateMode {
  const raw = resolveAutoMode(getSetting("AGENT_VERIFY_GATE_MODE"), "on");
  return raw === "shadow" || raw === "on" ? raw : "off";
}

// ── 否定保护词表 ─────────────────────────────────────────────────────

/** 否定词：正文包含这些词时不算声称完成（从冻结清单读取）。 */
const NEGATION_PATTERNS = PENDING_VERIFY_NEGATION_PATTERNS;

/** 正文最小长度：短于此不算声称完成（从冻结清单读取）。
 * 中文字符信息密度高（1 个字 ≈ 2-3 个英文词），所以阈值设低一些。 */
const MIN_TEXT_LENGTH_FOR_COMPLETION = PENDING_VERIFY_MIN_TEXT_LENGTH;

// ── 结构信号判定 ─────────────────────────────────────────────────────

/**
 * 结构信号判定：是否构成"声称完成"。
 *
 * 条件（全部满足才判定为声称完成）：
 * 1. 无待处理工具调用（回合即将结束）
 * 2. 正文长度 > MIN_TEXT_LENGTH_FOR_COMPLETION（不是短回复）
 * 3. 不包含否定词（否定保护）
 *
 * @param assistantText 模型正文
 * @param hasToolCalls 本回合是否有工具调用
 * @returns 是否判定为声称完成
 */
export function hasCompletionSignal_Structural(
  assistantText: string,
  hasToolCalls: boolean,
): boolean {
  // 条件 1：有工具调用 → 不是回合结束，放行
  if (hasToolCalls) return false;

  // 条件 2：正文太短 → 不是声称完成
  const text = assistantText.trim();
  if (text.length < MIN_TEXT_LENGTH_FOR_COMPLETION) return false;

  // 条件 2.5：正文是未解析的伪工具调用文本 → 不是"声称完成"，是"工具调用失败"。
  // 本地弱模型把 tool_call 写成纯文本时，pi-agent-core 不识别、hasToolCalls=false，
  // 整段会落到这里被误判成完成声明。交给 check() 的 unparsed_tool_call 分支显性化处理。
  if (detectUnparsedToolCall(assistantText)) return false;

  // 条件 3：否定保护
  const lower = text.toLowerCase();
  for (const neg of NEGATION_PATTERNS) {
    if (lower.includes(neg.toLowerCase())) return false;
  }

  // 全部条件满足 → 判定为声称完成
  return true;
}

/**
 * 旧关键词法（已废弃，仅用于 shadow 对照统计误触发率）。
 * @deprecated 改用 hasCompletionSignal_Structural
 */
export function hasCompletionSignal_Deprecated(text: string): boolean {
  const lower = text.toLowerCase();
  return DEPRECATED_COMPLETION_KEYWORDS.some((kw) => lower.includes(kw.toLowerCase()));
}

/**
 * 有副作用的写工具：只有动过文件才需要 verify。
 *
 * 为什么需要：verify-gate 的结构法把「任何足够长、无工具调用、无否定词」的正文都
 * 当成完成声明 → 要求先调 `verify`。但纯只读任务（查新闻 / 列目录 / 问答）根本没有
 * 可验证的东西，`verify` 只会回「未探测到项目类型」；于是模型被反复打回、每次都重答
 * 一遍，弱模型上单条任务能耗 20+ 分钟（实测会话 614/631）。收窄到「本轮真的写过
 * 文件」才要求验证，只读任务直接放行。
 */
const WRITE_ACTION_TOOLS = new Set([
  "write_file",
  "edit_file",
  "apply_patch",
  "delete_file",
  "move_file",
  "copy_file",
]);

/** 本轮工具调用里是否有写副作用（需要 verify）。 */
export function toolCallsRequireVerify(names: Iterable<string>): boolean {
  for (const name of names) if (WRITE_ACTION_TOOLS.has(name)) return true;
  return false;
}

// ── 交接式收尾检测（2026-11-16 修复 B2）──────────────────────────────
//
// 现场：会话49 在上下文压缩后，模型输出"上下文交接确认。继续跑刚写好的时间轴分析脚本："
// 就停了（待办 0/3）。这类"元话语收尾"没有完成词、没有否定词，结构法会当成普通结束
// 放过（或 gate 处于 shadow/off 而根本不拦）。它把一个"交接点"误当成"阶段终点"。
//
// 检测：正文含交接/过渡信号词，且整体是"宣告式"而非实际在调用工具（调用点已保证
// hasToolCalls=false）。仅作**收尾意图**的信号之一，配合"待办未完成"由调用点决定是否拦。
const HANDOFF_STOP_PATTERNS = [
  "交接确认",
  "上下文交接",
  "交接完毕",
  "已完成交接",
  "继续跑",
  "接下来",
  "接着做",
  "接着跑",
  "继续推进",
  "继续执行",
  "我先",
  "下面我",
  "接下里",
  "later",
  "continue",
  "next step",
  "to be continued",
];

/**
 * 正文是否像"交接式收尾"——宣告要继续、却没继续调工具就停。
 * 返回一个可读的原因串（用于日志/拦截理由），不是信号则返回 null。
 */
export function detectHandoffStop(text: string): string | null {
  const lower = text.toLowerCase();
  for (const pat of HANDOFF_STOP_PATTERNS) {
    if (lower.includes(pat.toLowerCase())) return `正文含交接/过渡词「${pat}」`;
  }
  return null;
}

// ── 未解析的伪工具调用检测 ─────────────────────────────────────────
//
// 现场：本地 2-bit 弱模型把工具调用写成纯文本协议标签：
//   <tool_call>\n<function=bash>\n<parameter=command>...
// pi-agent-core 只认结构化 tool_calls，这类文本被当成正文，造成两个后果：
//   1) verify gate 结构法把它判成"声称完成"→ 要求 verify → 模型继续吐伪标签 → 空转；
//   2) 拦满 M 次后静默 bypass → 假完成，用户以为跑完了其实一个工具都没执行。
// 这里显式识别该模式：命中即为"工具调用失败"，走独立的拦截/提示分支，让失败显性化。
// 根治要靠换支持结构化工具调用的模型；本检测是低风险的"失败可见"兜底。

/** 检测正文是否含未解析的伪工具调用协议标签。命中返回可读原因，否则 null。 */
export function detectUnparsedToolCall(text: string): string | null {
  const lower = text.toLowerCase();
  for (const tag of UNPARSED_TOOL_CALL_TAGS) {
    if (lower.includes(tag.toLowerCase())) {
      return `正文含未解析的工具调用标签「${tag}」`;
    }
  }
  return null;
}

/**
 * 兼容接口：保留旧函数名但内部改为结构信号判定。
 * 旧测试可能直接调此函数——实际逻辑已切换。
 */
export function hasCompletionSignal(text: string): boolean;
export function hasCompletionSignal(text: string, hasToolCalls: boolean): boolean;
export function hasCompletionSignal(text: string, hasToolCalls?: boolean): boolean {
  // 单参数调用（旧接口）：只做结构判定（无工具调用 = 回合结束）
  // 双参数调用（新接口）：传入实际 hasToolCalls
  const hasCalls = hasToolCalls ?? false;
  return hasCompletionSignal_Structural(text, hasCalls);
}

// ── 会话级状态 ───────────────────────────────────────────────────────

/** 会话级 verify-gate 状态。 */
export class VerifyGateState {
  /** 只有 verify **成功**过才为 true；调用过但失败不算验证。 */
  private verifyCalled = false;
  private verifyFailCount = 0;
  private blockedCount = 0;
  /** 结构门 / 交接收尾门因连续拦截而放行。 */
  private bypassed = false;
  /** verify 自身连续失败而放行，与结构门 bypass 分开，避免互相污染。 */
  private verifyBypassed = false;
  private readonly convId: number | undefined;
  /** shadow 模式：统计旧关键词法 vs 新结构法的差异 */
  private shadowStats = {
    structuralTriggered: 0,
    keywordTriggered: 0,
    mismatch: 0, // 两者判定不一致的次数
  };

  constructor(conversationId?: number) {
    this.convId = conversationId;
  }

  /**
   * 记录 verify 结果。成功才置 verifyCalled 并清零失败计数；
   * 失败只累加计数，绝不把会话标记成「已验证」。
   */
  markVerifyCalled(succeeded = true): void {
    if (!succeeded) {
      this.markVerifyFailed();
      return;
    }
    this.verifyCalled = true;
    this.verifyFailCount = 0;
  }

  markVerifyFailed(): void {
    this.verifyFailCount++;
    if (this.verifyFailCount >= PENDING_VERIFY_MAX_BYPASS && !this.verifyBypassed) {
      this.verifyBypassed = true;
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.verify_gate.bypass",
        message: `verify 连续失败 ${this.verifyFailCount} 次，结构门放行（M=${PENDING_VERIFY_MAX_BYPASS} 次规则）`,
        detail: { conversationId: this.convId },
      });
    }
  }

  /**
   * 检查是否应该拦截"声称完成 / 交接式收尾"。
   *
   * 新逻辑：结构信号判定（无工具调用 + 正文足够长 + 无否定词）。
   * 2026-11-16 B2：待办未完成时，含交接/过渡词的元话语收尾也判定为"不该停"——
   * 这类正文没有完成词、也没有否定词，单靠结构法会被当成普通结束放过，
   * 正是"压缩后说句继续就停手"的现场特征。
   * shadow 模式同时统计旧关键词法用于对照。
   *
   * @param hasPendingTodos 当前会话是否还有未完成的待办（由调用方从 DB 读取）
   */
  check(
    assistantText: string,
    hasToolCalls: boolean,
    hasPendingTodos = false,
    /** 本轮是否有写副作用（默认 true 保留旧行为；只读任务传 false 直接放行）。 */
    hasWriteActions = true,
  ): VerifyGateSignal | null {
    if (this.bypassed || this.verifyBypassed) return null;
    if (this.verifyCalled) return null;

    // 伪工具调用（本地弱模型把 tool_call 写成纯文本）：显式识别为"工具调用失败"，
    // 而不是交给结构法误判成"声称完成"。命中就 steer 要求用真正的工具调用接口，
    // 让失败显性化，避免 M 次后静默 bypass 造成假完成。
    // 放在交接门之前：吐伪标签比"交接式收尾"是更根本的失败，优先处理。
    const unparsedReason = !hasToolCalls ? detectUnparsedToolCall(assistantText) : null;
    if (unparsedReason) {
      if (this.blockedCount >= PENDING_VERIFY_MAX_BYPASS) {
        this.bypassed = true;
        logEvent({
          level: "error",
          source: "agent",
          event: "agent.verify_gate.unparsed_tool_call_giveup",
          message: `连续 ${this.blockedCount} 次检测到未解析的伪工具调用后放行——本轮工具调用实际失败，模型可能不支持结构化 tool_calls。${unparsedReason}，正文前40字="${assistantText.slice(0, 40)}"`,
          detail: { conversationId: this.convId, blockCount: this.blockedCount },
        });
        return null;
      }
      this.blockedCount++;
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.verify_gate.unparsed_tool_call",
        message: `拦截伪工具调用（工具未真正执行）：${unparsedReason}，正文前40字="${assistantText.slice(0, 40)}"`,
        detail: { conversationId: this.convId, blockCount: this.blockedCount },
      });
      return {
        reason: `本回合正文是未被识别的工具调用文本（${unparsedReason}），工具并未真正执行`,
        blockCount: this.blockedCount,
        kind: "unparsed_tool_call",
      };
    }

    // 交接式收尾：待办没做完 + 正文含过渡词 → 不该停（B2）。
    // 放在结构法之前：这类文本结构法本来会判 true，但它的"完成"是个假象。
    const handoffReason =
      hasPendingTodos && !hasToolCalls ? detectHandoffStop(assistantText) : null;
    if (handoffReason) {
      if (this.blockedCount >= PENDING_VERIFY_MAX_BYPASS) {
        this.bypassed = true;
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.verify_gate.bypass",
          message: `交接收尾门连续拦截 ${this.blockedCount} 次后放行（防循环）`,
          detail: { conversationId: this.convId },
        });
        return null;
      }
      this.blockedCount++;
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.verify_gate.handoff_stop_blocked",
        message: `拦截交接式收尾（待办未完成）：${handoffReason}，正文前40字="${assistantText.slice(0, 40)}"`,
        detail: { conversationId: this.convId, blockCount: this.blockedCount },
      });
      return {
        reason: `待办尚未完成，不能用交接/过渡语收尾（${handoffReason}）`,
        blockCount: this.blockedCount,
        kind: "handoff_stop",
      };
    }

    // 结构信号判定（新方法）
    const structuralSignal = hasCompletionSignal_Structural(assistantText, hasToolCalls);

    // shadow 对照统计
    const keywordSignal = hasCompletionSignal_Deprecated(assistantText);
    if (structuralSignal) this.shadowStats.structuralTriggered++;
    if (keywordSignal) this.shadowStats.keywordTriggered++;
    if (structuralSignal !== keywordSignal) {
      this.shadowStats.mismatch++;
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.verify_gate.shadow_mismatch",
        message: `结构法=${structuralSignal}, 关键词法=${keywordSignal}, 正文前40字="${assistantText.slice(0, 40)}"`,
        detail: { conversationId: this.convId },
      });
    }

    // 用结构信号做实际判定
    if (!structuralSignal) return null;
    // 只读任务（没写过任何文件）没有可验证的产物：不要用 verify 逼它重答。
    if (!hasWriteActions) return null;

    // 防循环：拦次数过多后放行
    if (this.blockedCount >= PENDING_VERIFY_MAX_BYPASS) {
      this.bypassed = true;
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.verify_gate.bypass",
        message: `结构门连续拦截 ${this.blockedCount} 次后放行（防循环）`,
        detail: { conversationId: this.convId },
      });
      return null;
    }
    this.blockedCount++;
    return {
      reason: "回合即将结束但本会话未调用 verify 工具",
      blockCount: this.blockedCount,
    };
  }

  reset(): void {
    // 用户发新消息时重置：blockedCount 清零，bypassed 也清零。
    // 如果不清 bypassed，一旦防循环放行触发过（blockedCount >= M），
    // 门会永久敞开——即使用户发了新消息开始新任务。
    this.blockedCount = 0;
    this.bypassed = false;
    // 「连续失败」按用户消息重新计数：否则 reset 后一次失败就会立刻再触发 bypass。
    this.verifyFailCount = 0;
    this.verifyBypassed = false;
    // verifyCalled 保留：同一会话成功验证过一次就够了，不需要每条消息重验。
  }

  snapshot(): {
    verifyCalled: boolean;
    verifyFailCount: number;
    blockedCount: number;
    /** 两类 bypass 的合并视图（UI 只关心「门是否开着」）。 */
    bypassed: boolean;
    shadowStats: { structuralTriggered: number; keywordTriggered: number; mismatch: number };
  } {
    return {
      verifyCalled: this.verifyCalled,
      verifyFailCount: this.verifyFailCount,
      blockedCount: this.blockedCount,
      bypassed: this.bypassed || this.verifyBypassed,
      shadowStats: { ...this.shadowStats },
    };
  }
}

/** 生成强制验证 / 继续推进指令。 */
export function verifyGatePrompt(signal: VerifyGateSignal): string {
  if (signal.kind === "unparsed_tool_call") {
    return [
      `⚠️ 本回合检测到**未被识别的工具调用**：你把工具调用写成了纯文本标签（如 <tool_call> / <function=...>），`, // 明确告知根因
      "系统不会把它当成真正的工具调用执行——所以工具其实一次都没跑。",
      "",
      "请改用平台提供的**结构化工具调用**（直接发起工具调用，不要把标签写进正文）。",
      "如果当前模型确实不支持工具调用，请如实说明「本模型无法调用工具，任务未完成」，",
      "不要用文本标签伪装成已执行，也不要声称完成。",
      "",
      `（这是第 ${signal.blockCount} 次提醒。受防循环上限约束，连续多次后本轮会放行，但那不代表工具调用成功。）`,
    ].join("\n");
  }
  if (signal.kind === "handoff_stop") {
    return [
      `⚠️ 任务清单里还有未完成项，但本回合正准备以交接/过渡语（如「交接确认」「继续跑」「接下来」）收尾。`,
      "",
      "交接不等于完成——上下文压缩只是裁剪历史，任务还在继续。",
      "请**立即继续调用工具**推进未完成的待办（先用 todo_write 确认进度，再做下一步），",
      "不要只说一句「我继续」就把控制权交还用户。",
      "",
      `（这是第 ${signal.blockCount} 次提醒。）`,
    ].join("\n");
  }
  return [
    `⚠️ 本回合即将结束，但本会话中尚未调用 verify 工具进行验证。`,
    "",
    "请先调用 verify 工具（选择 lint / typecheck / test 之一）验证你的修改，",
    "确认验证通过后再报告完成。",
    "",
    `（这是第 ${signal.blockCount} 次提醒。如果验证环境不具备，请明说没验证，不要用「应该没问题」糊过去。）`,
  ].join("\n");
}

export interface VerifyGateSignal {
  reason: string;
  blockCount: number;
  /** 拦截类型：verify=未验证声称完成；handoff_stop=待办未完成却交接式收尾（B2）；
   *  unparsed_tool_call=伪工具调用文本（工具未真正执行）。 */
  kind?: "verify" | "handoff_stop" | "unparsed_tool_call";
}
