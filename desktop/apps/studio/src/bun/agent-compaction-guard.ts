/**
 * 压缩守卫（对齐 YANZHITI07 的 `compaction_guard`）。
 *
 * 为什么需要：压缩（摘要 / 裁剪）本质是"丢信息换窗口"，而丢掉的东西里最要命的是
 * **用户的原始指令与硬性约束**（"只在 src/ 下改"、"别动数据库"、"必须保持向后
 * 兼容"）。模型一旦看不见这些，后面做得越多偏得越远，而且它**自己不会察觉** ——
 * 用户只会觉得"它怎么又忘了"，这正是之前"之前说过了！"的另一半成因（另一半是
 * 工具历史配对错位，已在 agent-history.ts 修掉）。
 *
 * 做法：压缩**前**抽一次关键指令，压缩**后**再比对一次，缺什么就把什么原样补回去。
 */

import { detectConstraint } from "./constraint-detector";
import { getMaxConstraintsPerMessage } from "./max-constraints-detector";
import { stripInjectedProfilePrefix } from "../shared/profile-prefix";

/** 关键指令的种类：任务陈述 / 硬性约束。 */
export type KeyInstructionKind = "task" | "constraint";

export type KeyInstruction = {
  kind: KeyInstructionKind;
  /** 原样保留的指令文本（补回模型时用它，不做任何改写）。 */
  text: string;
};

/**
 * 宽松的消息形状：与 `agent-compaction.ts` 的 `RoughMessage` 同一用意 ——
 * 便于单测直接喂普通对象，不必构造完整的 AgentMessage。
 */
export type RoughMessage = { role?: string; content?: unknown };

/** 判定为约束的**最短**长度：太短的碎片（"必须"）补回去没意义。 */
const MIN_CONSTRAINT_CHARS = 6;

/** 把消息 content 归一成纯文本（兼容字符串与 [{type:"text",text}] 两种形态）。 */
export function messageText(message: RoughMessage): string {
  const content = message?.content;
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return "";
  return content
    .map((block) => {
      if (!block || typeof block !== "object") return "";
      const text = (block as { text?: unknown }).text;
      return typeof text === "string" ? text : "";
    })
    .join("\n");
}

/** 归一化：只留用于比对的特征（去空白、去标点、转小写）。 */
function normalize(text: string): string {
  return text.toLowerCase().replace(/[\s\p{P}\p{S}]/gu, "");
}

/** 系统注入到 transcript 里的 user 消息（压缩占位、交接指南、提醒等）不是用户原始指令。 */
function isInjectedUserMessage(text: string): boolean {
  const t = text.trim();
  return t.startsWith("（") || t.startsWith("#");
}

/**
 * 从若干条消息里抽出「关键指令」。
 *
 * - `task`：第一条用户消息 —— 它是整个会话的任务陈述，压缩后必须还在
 *   （`compactMessages` 本来就保留 messages[0]，但摘要路径会把它整段改写掉）；
 * - `constraint`：用户消息里带约束信号词的**整句**，按标点/换行切句后逐句判。
 */
export function extractKeyInstructions(messages: RoughMessage[]): KeyInstruction[] {
  const out: KeyInstruction[] = [];
  const seen = new Set<string>();

  const push = (kind: KeyInstructionKind, text: string) => {
    const trimmed = text.trim();
    if (trimmed.length === 0) return;
    const key = `${kind}:${normalize(trimmed)}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push({ kind, text: trimmed });
  };

  const firstUser = messages.find(
    (m) => m?.role === "user" && !isInjectedUserMessage(stripInjectedProfilePrefix(messageText(m))),
  );
  if (firstUser) push("task", stripInjectedProfilePrefix(messageText(firstUser)));

  for (const message of messages) {
    if (message?.role !== "user") continue;
    // 历史消息可能带编排层注入的画像前缀，剥掉后再抽约束；
    // 系统注入的提醒/交接段同样排除，避免把「不要…」当成用户硬性约束反复补回。
    const text = stripInjectedProfilePrefix(messageText(message));
    if (isInjectedUserMessage(text)) continue;
    // 按句切：句末标点、换行、以及冒号与逗号都算边界。
    // 冒号/逗号必须算：「再说一遍：不要动数据库」不切开的话，整句会当成一条
    // 与「不要动数据库」不同的新约束，去重就失效了（重复指令被补回两遍）。
    const sentences = text.split(/[\n。！？；：，,.!?;:]+/);
    const maxConstraints = getMaxConstraintsPerMessage(text.length);
    let taken = 0;
    for (const sentence of sentences) {
      if (taken >= maxConstraints) break;
      const trimmed = sentence.trim();
      if (trimmed.length < MIN_CONSTRAINT_CHARS) continue;
      if (!detectConstraint(trimmed).isConstraint) continue;
      push("constraint", trimmed);
      taken += 1;
    }
  }

  return out;
}

/**
 * 比对「压缩前」与「压缩后」，返回**丢失**的关键指令。
 *
 * 判重是归一化后的子串包含：压缩后的历史里只要还留着这句话（哪怕被摘要改写过、
 * 只要特征串还在）就算保留住了。
 */
export function findMissingInstructions(
  before: RoughMessage[],
  after: RoughMessage[],
): KeyInstruction[] {
  const instructions = extractKeyInstructions(before);
  if (instructions.length === 0) return [];

  // 一次拼好压缩后的全文，避免每条指令都遍历一遍消息数组。
  const afterText = normalize(after.map(messageText).join("\n"));
  if (afterText.length === 0) return instructions;

  return instructions.filter((item) => {
    const needle = normalize(item.text);
    return needle.length === 0 || !afterText.includes(needle);
  });
}

/**
 * 归一化后的判重键：跨请求锚定已补回指令用（摘要路径每轮重建上下文，
 * 只能靠归一化文本判"同一条指令"）。
 */
export function instructionKey(item: KeyInstruction): string {
  return `${item.kind}:${normalize(item.text)}`;
}

/**
 * 把本轮丢失的指令并入「已补回」清单（按 instructionKey 去重）。
 *
 * 摘要路径会把任务陈述整段改写掉，守卫每轮都会重新发现同一条"丢失"——
 * 补回本身必须每轮做（不在上下文里模型就真看不见），但报警与反馈闭环
 * 只该记**首次**丢失。这个清单就是"哪些已经补过了"的台账。
 */
export function mergeRecoveredInstructions(
  existing: KeyInstruction[] | undefined,
  missing: KeyInstruction[],
): KeyInstruction[] {
  if (missing.length === 0) return existing ?? [];
  const out = [...(existing ?? [])];
  const seen = new Set(out.map(instructionKey));
  for (const item of missing) {
    const key = instructionKey(item);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(item);
  }
  return out;
}

/** 在 missing 里挑出从未补回过的（首次丢失）：只有它们才该报警 / 进反馈闭环。 */
export function newlyLostInstructions(
  missing: KeyInstruction[],
  recovered: KeyInstruction[] | undefined,
): KeyInstruction[] {
  if (!recovered || recovered.length === 0) return missing;
  const seen = new Set(recovered.map(instructionKey));
  return missing.filter((item) => !seen.has(instructionKey(item)));
}

/**
 * 已补回指令的**锚定区**文本：并进摘要消息正文（见 agent.ts 的 summaryMessage），
 * 让补回的指令随保护头每轮在场 —— 守卫比对时自然命中、不再报警，也不再需要
 * 单独注入提醒消息。空清单返回空串（调用方原样跳过）。
 */
export function keyInstructionAnchor(recovered: KeyInstruction[] | undefined): string {
  if (!recovered || recovered.length === 0) return "";
  const tasks = recovered.filter((item) => item.kind === "task");
  const constraints = recovered.filter((item) => item.kind === "constraint");
  const lines: string[] = [
    "（压缩守卫锚定：以下原始指令曾随历史压缩被省略，原样保留在此，继续执行时必须遵守：）",
  ];
  for (const item of tasks) lines.push(`- 原始任务：${item.text}`);
  for (const item of constraints) lines.push(`- 约束：${item.text}`);
  return lines.join("\n");
}

/**
 * 把丢失的指令包装成一条补给模型的消息正文。
 *
 * 用 user 角色而不是 system：这里的上下文流水线最终只往 `user` / `assistant` /
 * `toolResult` 里塞内容，硬塞 system 反而会让线上协议不认。
 */
export function keyInstructionReminder(missing: KeyInstruction[]): string {
  if (missing.length === 0) return "";

  const tasks = missing.filter((item) => item.kind === "task");
  const constraints = missing.filter((item) => item.kind === "constraint");
  const lines: string[] = [
    "（压缩守卫）下面的原始指令在上下文压缩中被省略了，继续执行时请一并遵守：",
  ];

  for (const item of tasks) lines.push(`- 原始任务：${item.text}`);
  for (const item of constraints) lines.push(`- 约束：${item.text}`);

  return lines.join("\n");
}
