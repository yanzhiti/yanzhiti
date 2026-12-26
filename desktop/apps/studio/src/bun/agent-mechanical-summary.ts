/**
 * 机械摘要器（纯摘要化模式 `AGENT_COMPACT_MODE=summary-strict` 的确定性兜底）。
 *
 * 背景（为什么存在）：strict 模式下压缩不再产出「已省略 N 条」占位 —— 任何压缩
 * 动作的产物都必须是**摘要**。模型摘要（agent-summary.ts）可能失败（本地小模型
 * reasoning 爆发 / 超时 / 服务没起来），strict 下没有「退回确定性裁剪」这条路，
 * 所以失败时的兜底不是占位符，而是**零模型调用的机械摘要器**：
 *
 * - 它丢的只是**转录文本**，留下的是从被压缩区段确定性提取的**事实**——
 *   任务陈述原文、执行过的命令、读改过的文件、错误证据（原样保留）、
 *   用户中途的约束与纠偏、模型的最近结论。这与「已省略 N 条」占位的本质区别：
 *   占位让模型"知道这里断过但什么都不知道"，机械摘要让模型"知道关键事实"。
 * - 与 InfiAgent 的状态快照（agent-workspace-snapshot.ts）同一哲学：历史可以丢，
 *   事实要沉淀。快照只认工具消息，机械摘要器在其之上补齐 user/assistant 正文，
 *   输出与模型摘要**同一套五段格式**（agent-summary.ts 的 SUMMARY_SECTIONS），
 *   下游（守卫锚定区、摘要消息文案）无需区分来源。
 *
 * strictSummaryFallback 是保障链的编排器：
 *   模型摘要失败 → 缩减输入重试（只摘最近一段，机械摘要器覆盖更早部分）
 *              → 仍失败 → 整段机械摘要（零调用，永不失败）。
 *
 * 纯函数 + 一次受控的模型调用编排：不碰 DB / FFI —— 它要在"模型已经挂了"的
 * 最坏情形下仍然能产出摘要。
 */
import { estimateTokens } from "../shared/token-estimate";
import type { Api, Model, Models } from "@earendil-works/pi-ai";

import {
  extractWorkspaceSnapshot,
  messageTextOf,
  type SnapshotMessage,
} from "./agent-workspace-snapshot";
import { isTurnStart, SUMMARY_SECTIONS, summarizeHistory } from "./agent-summary";

/** 机械摘要整体预算（tokens）：8k 窗口下约占活跃预算 15%，快照哲学的宽裕版。 */
export const MECHANICAL_SUMMARY_MAX_TOKENS = 1200;

/** 各段落来源的截断上限（字符）：在输入端控预算，避免组装后再做复杂裁剪。 */
const GOAL_MAX_CHARS = 600;
const CONCLUSION_MAX_CHARS = 500;
const DECISION_MAX_CHARS = 260;
/** 中途用户决策（纠偏 / 约束 / 改方向）最多收几条：只收最近的，更早的让位给台账。 */
const MAX_DECISION_MESSAGES = 4;
const NEXT_MAX_CHARS = 300;
/** 台账 / 证据条目上限：机械摘要必须廉价，超出的折叠舍弃。 */
const MAX_LEDGER_ENTRIES = 10;
const LEDGER_ENTRY_MAX_CHARS = 160;
const MAX_EVIDENCE_ENTRIES = 4;

/** 快照文本里文件类台账的行前缀（与 agent-workspace-snapshot.ts 的装配文案对齐）。 */
const FILE_LEDGER_PREFIXES = ["修改过的文件：", "读过的文件/目录：", "读取失败："] as const;
/** 快照文本里命令类台账的行前缀。 */
const COMMAND_LEDGER_PREFIXES = ["执行过的命令：", "执行失败："] as const;

function oneLine(text: string, max: number): string {
  const flat = text.replace(/\s+/g, " ").trim();
  return flat.length > max ? `${flat.slice(0, max)}…` : flat;
}

/**
 * 把工作区快照文本按行前缀拆回三个台账（文件 / 命令 / 证据）。
 * 快照（extractWorkspaceSnapshot）输出的是拼好的整段文本，机械摘要要把
 * 文件类事实并进「涉及的文件」段、命令与证据并进「已完成」段 —— 按固定
 * 行前缀解析即可，这是同一文件里装配文案的镜像，两边由单测钉住。
 */
function splitSnapshot(snapshot: string): {
  files: string[];
  commands: string[];
  evidence: string[];
} {
  const files: string[] = [];
  const commands: string[] = [];
  const evidence: string[] = [];
  for (const line of snapshot.split("\n")) {
    const trimmed = line.trim();
    if (!trimmed) continue;
    if (trimmed.startsWith("关键证据")) continue; // 标题行自身不收，只收其下的 "- " 条目
    if (trimmed.startsWith("- ")) {
      if (evidence.length < MAX_EVIDENCE_ENTRIES) evidence.push(trimmed.slice(2));
      continue;
    }
    if (trimmed.startsWith("  ") || trimmed.startsWith("｜")) {
      // 证据块的多行续行（缩进续行 / 单行化后的分隔）：并进最近一条证据
      if (evidence.length > 0) {
        evidence[evidence.length - 1] = oneLine(
          `${evidence[evidence.length - 1]!} ${trimmed}`,
          LEDGER_ENTRY_MAX_CHARS,
        );
      }
      continue;
    }
    const filePrefix = FILE_LEDGER_PREFIXES.find((prefix) => trimmed.startsWith(prefix));
    if (filePrefix) {
      const entries = trimmed
        .slice(filePrefix.length)
        .split("、")
        .slice(0, MAX_LEDGER_ENTRIES)
        .map((entry) => oneLine(entry, LEDGER_ENTRY_MAX_CHARS))
        .filter(Boolean);
      files.push(...entries);
      continue;
    }
    const commandPrefix = COMMAND_LEDGER_PREFIXES.find((prefix) => trimmed.startsWith(prefix));
    if (commandPrefix) {
      const entries = trimmed
        .slice(commandPrefix.length)
        .split("、")
        .slice(0, MAX_LEDGER_ENTRIES)
        .map((entry) => oneLine(entry, LEDGER_ENTRY_MAX_CHARS))
        .filter(Boolean);
      commands.push(...entries);
    }
  }
  return { files, commands, evidence };
}

/**
 * 从（即将被摘要替代的）消息段确定性提取五段摘要。零模型调用、零依赖。
 *
 * 返回 null 的唯一情形是消息段为空 —— 只要段里有消息，五段结构总能装配
 * （没有对应事实的段落写「（无）」，与模型摘要的格式约束一致）。
 */
export function mechanicalSummary(
  messages: SnapshotMessage[],
  maxTokens: number = MECHANICAL_SUMMARY_MAX_TOKENS,
): string | null {
  if (!Array.isArray(messages) || messages.length === 0) return null;

  const userTexts = messages
    .filter((message) => message.role === "user")
    .map((message) => messageTextOf(message.content).trim())
    .filter(Boolean);
  const lastAssistant = [...messages]
    .reverse()
    .find((message) => message.role === "assistant");
  const conclusionText = lastAssistant ? messageTextOf(lastAssistant.content).trim() : "";
  const snapshot = extractWorkspaceSnapshot(messages);
  const { files, commands, evidence } = snapshot ? splitSnapshot(snapshot) : { files: [], commands: [], evidence: [] };

  const goal = userTexts.length > 0 ? oneLine(userTexts[0]!, GOAL_MAX_CHARS) : "";
  // 中途决策 = 除第一条（任务陈述）与最后一条（当前请求 → 下一步段）之外的用户消息，
  // 取最近的几条 —— 用户的约束 / 纠偏 / 改方向是模型后续行为最需要遵守的东西。
  const decisions =
    userTexts.length > 2
      ? userTexts
          .slice(1, -1)
          .slice(-MAX_DECISION_MESSAGES)
          .map((text) => oneLine(text, DECISION_MAX_CHARS))
      : [];
  const next =
    userTexts.length > 1 ? oneLine(userTexts[userTexts.length - 1]!, NEXT_MAX_CHARS) : "";

  const assemble = (opts: { withDecisions: boolean; withEvidence: boolean }): string => {
    const lines: string[] = [];
    for (const section of SUMMARY_SECTIONS) lines.push(`## ${section}`);

    // 目标
    lines.push(goal || "（无）", `## ${SUMMARY_SECTIONS[1]!}`);
    // 已完成：执行过的命令 +（可选）证据
    const completed: string[] = [];
    if (commands.length > 0)
      completed.push(`执行过的命令：${commands.slice(0, MAX_LEDGER_ENTRIES).join("；")}`);
    if (opts.withEvidence && evidence.length > 0)
      completed.push(`过程中出现的错误证据（原样保留）：${evidence.join(" ｜ ")}`);
    lines.push(completed.length > 0 ? completed.join("\n") : "（无）", `## ${SUMMARY_SECTIONS[2]!}`);
    // 关键结论与决策：模型最近结论优先（它是"现在进展到哪"的权威），再补用户中途纠偏
    const conclusions: string[] = [];
    if (conclusionText) conclusions.push(oneLine(conclusionText, CONCLUSION_MAX_CHARS));
    if (opts.withDecisions && decisions.length > 0)
      conclusions.push(`用户中途的约束 / 纠偏：${decisions.join("；")}`);
    lines.push(conclusions.length > 0 ? conclusions.join("\n") : "（无）", `## ${SUMMARY_SECTIONS[3]!}`);
    // 涉及的文件
    lines.push(files.length > 0 ? files.join("\n") : "（无）", `## ${SUMMARY_SECTIONS[4]!}`);
    // 未解决 / 下一步
    lines.push(next && next !== goal ? next : "（无）", "");
    return lines.join("\n").trim();
  };

  let summary = assemble({ withDecisions: true, withEvidence: true });
  if (estimateTokens(summary) > maxTokens) {
    // 保险：极端超预算时丢最贵的两块细节（用户中途决策、证据条目），只留骨架。
    // 五段结构与"目标 / 结论 / 文件"这些骨架事实不能丢。
    summary = assemble({ withDecisions: false, withEvidence: false });
  }
  return summary;
}

// ── strict 保障链编排 ──────────────────────────────────────────────────────

/** 缩减输入重试时，让模型只重摘最近这么多条（对齐回合起点后的区域）。 */
export const STRICT_RETRY_RECENT_MESSAGES = 16;
/** 重试的超时预算：区域比整段小（输入小 → reasoning 温顺），预算也收短。 */
export const STRICT_RETRY_TIMEOUT_MS = 60_000;

export type StrictFallbackResult = {
  /** 拼接好的摘要正文（机械部分 + 模型部分，均为五段格式口径）。 */
  text: string;
  /** 走的哪条保障链路径：retry = 缩减输入后模型重摘成功；mechanical = 纯机械摘要。 */
  mode: "retry" | "mechanical";
};

/**
 * 在 [covered, cut) 的历史里找「缩减输入重试」的起点：只让模型重摘最近
 * STRICT_RETRY_RECENT_MESSAGES 条（对齐到回合起点），更早的部分交给机械摘要器。
 * 区域本来就不够大（≤ 阈值）时返回 null —— 缩减无意义，直接走整段机械摘要。
 */
export function findRetryCut(
  messages: { role?: string; content?: unknown }[],
  covered: number,
  cut: number,
  recentMessages: number = STRICT_RETRY_RECENT_MESSAGES,
): number | null {
  if (cut - covered <= recentMessages) return null;
  const lower = Math.max(covered + 1, cut - recentMessages);
  for (let index = cut - 1; index >= lower; index -= 1) {
    if (isTurnStart(messages[index])) return index;
  }
  return null;
}

/**
 * strict 模式的摘要保障链：模型摘要失败后，产物仍然必须是摘要（不允许占位）。
 *
 * 第 1 层 —— 缩减输入重试：整段摘要失败多半是**输入太大**（reasoning 爆发），
 * 只把最近一段交给模型重摘，更早的部分由机械摘要器覆盖。机械头 + 模型尾拼接，
 * 整体仍是五段口径。
 * 第 2 层 —— 整段机械摘要：零模型调用，模型彻底挂了也能产出事实摘要。
 *
 * 返回 null = 区域为空或机械摘要器也提不出任何东西（实际只有空区域会走到），
 * 调用方此时不应伪造占位，而应放弃本次压缩（保留原上下文，收口层兜窗口）。
 */
export async function strictSummaryFallback(input: {
  messages: { role?: string; content?: unknown }[];
  covered: number;
  cut: number;
  models: Models;
  model: Model<Api>;
  previousSummary: string | null;
  recalled?: string | null;
  signal?: AbortSignal;
  maxTokens?: number;
}): Promise<StrictFallbackResult | null> {
  const { messages, covered, cut } = input;
  const region = messages.slice(covered, cut);
  if (region.length === 0) return null;

  // 第 1 层：缩减输入重试（模型只摘最近一段，更早的机械覆盖）
  const retryFrom = findRetryCut(messages, covered, cut);
  if (retryFrom !== null && retryFrom > covered) {
    const mechHead = mechanicalSummary(messages.slice(covered, retryFrom));
    if (mechHead) {
      const outcome = await summarizeHistory({
        messages: messages as never,
        from: retryFrom,
        cut,
        models: input.models,
        model: input.model,
        previousSummary: input.previousSummary,
        recalled: input.recalled,
        signal: input.signal,
        timeoutMs: STRICT_RETRY_TIMEOUT_MS,
        maxTokens: input.maxTokens,
      });
      if (outcome.ok) {
        return { text: `${mechHead}\n\n${outcome.summary}`, mode: "retry" };
      }
    }
  }

  // 第 2 层：整段机械摘要（零调用，永不失败）
  const mechanical = mechanicalSummary(region);
  if (mechanical) return { text: mechanical, mode: "mechanical" };
  return null;
}