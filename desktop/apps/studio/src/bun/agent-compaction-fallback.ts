/**
 * 第十二批 F2：摘要为空时的兜底——把被压缩的历史落盘，而不是直接丢弃。
 *
 * 背景（S2 只读取证）：conv33 三次压缩摘要正文全空（4 条 summary_empty_raw、
 * 3 条 summary_failed、1 次熔断），host.summary 未更新 → withMemo=current →
 * compactMessages 直接丢弃被压缩消息，模型探查到的目录/文件清单压缩后丢失。
 *
 * 本模块只做三件确定的事（纯函数 + 一个写盘封装，便于单测）：
 * 1. 生成要落盘的内容（被压缩消息原文）+ 系统消息通报（路径 + 工具结果条数）；
 * 2. 写盘到工作区 .loomy/compaction/conv<会话号>-<序号>.md（写失败返回 null，不抛）；
 * 3. 构造结构化日志 compaction.fallback（事件名只在此处定义）。
 *
 * 摘要请求本身已有「重试 1 次」（agent-summary.ts 的 for attempt<2，13107→19660），
 * 本兜底只在两次都空、重试用尽后由 agent.ts 摘要失败分支触发。
 */
import { mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";

/** 宽松消息形状：压缩链路同样只看 role/content。 */
export type RoughMessageLike = { role?: string; content?: unknown };

/** 工作区相对路径：.loomy/compaction/conv<会话号>-<序号>.md。 */
export function compactionFallbackRelPath(conversationId: number, seq: number): string {
  return `.loomy/compaction/conv${conversationId}-${seq}.md`.replaceAll("\\", "/");
}

/** 数被压缩段里的「工具结果」条数（role 为 tool / toolResult）。 */
export function countToolResults(messages: RoughMessageLike[]): number {
  return messages.filter((m) => {
    const role = String(m.role ?? "").toLowerCase();
    return role === "tool" || role === "toolresult";
  }).length;
}

/** 把一条消息正文序列化为可读文本（落盘用）。 */
function serializeMessage(msg: RoughMessageLike): string {
  const role = msg.role ?? "unknown";
  let text = "";
  const c = msg.content;
  if (typeof c === "string") {
    text = c;
  } else if (Array.isArray(c)) {
    text = c
      .map((b) => {
        if (!b || typeof b !== "object") return "";
        const blk = b as { type?: string; text?: string; name?: string; arguments?: unknown };
        if (blk.type === "text" && typeof blk.text === "string") return blk.text;
        if (blk.type === "toolCall") {
          return `[toolCall ${blk.name ?? "?"} ${JSON.stringify(blk.arguments ?? {})}]`;
        }
        if (typeof blk.text === "string") return blk.text;
        return "";
      })
      .filter(Boolean)
      .join("\n");
  } else if (c != null) {
    text = JSON.stringify(c);
  }
  return `### ${role}\n${text}`;
}

export type CompactionFallbackBuilt = {
  /** 工作区相对路径（注入系统消息、写日志用）。 */
  filePath: string;
  /** 注入压缩后上下文的系统消息原文。 */
  notice: string;
  /** 被压缩段里的工具结果条数。 */
  toolResultCount: number;
  /** 要写入文件的正文（含标题与消息原文）。 */
  body: string;
};

/**
 * 构造兜底内容（纯函数，不写盘）。
 * notice 文案固定："上一步之前的对话已完整保存到 <路径>，包含 N 条工具结果，可用 read_file 分页读取"。
 */
export function buildCompactionFallback(input: {
  conversationId: number;
  seq: number;
  messages: RoughMessageLike[];
}): CompactionFallbackBuilt {
  const filePath = compactionFallbackRelPath(input.conversationId, input.seq);
  const toolResultCount = countToolResults(input.messages);
  const header =
    `# 会话 ${input.conversationId} 压缩前历史兜底（第 ${input.seq} 次压缩）\n\n` +
    `本文件由摘要为空兜底写入：摘要请求重试后正文仍为空，为避免丢弃历史，` +
    `将被压缩掉的 ${input.messages.length} 条消息（其中 ${toolResultCount} 条工具结果）完整保存于此。\n\n` +
    `---\n\n`;
  const body = header + input.messages.map(serializeMessage).join("\n\n") + "\n";
  const notice =
    `上一步之前的对话已完整保存到 ${filePath}，包含 ${toolResultCount} 条工具结果，可用 read_file 分页读取。`;
  return { filePath, notice, toolResultCount, body };
}

/** 写盘封装：失败返回 null，绝不抛异常（磁盘满/权限不能阻断压缩链路）。 */
export function writeCompactionFallback(input: {
  workspace: string;
  built: CompactionFallbackBuilt;
}): string | null {
  try {
    const abs = path.join(input.workspace, input.built.filePath);
    mkdirSync(path.dirname(abs), { recursive: true });
    writeFileSync(abs, input.built.body, "utf8");
    return abs;
  } catch {
    return null;
  }
}

/** 构造结构化日志 compaction.fallback（事件名只在此处定义）。 */
export function buildCompactionFallbackLog(input: {
  conversationId: number;
  filePath: string;
  absPath: string | null;
  toolResultCount: number;
  attempts: number;
  dropped: number;
}) {
  return {
    level: "warn" as const,
    source: "agent" as const,
    event: "compaction.fallback",
    message:
      `摘要为空且重试 ${input.attempts} 次仍无正文，被压缩历史已兜底保存：` +
      `${input.filePath}（${input.toolResultCount} 条工具结果，${input.dropped} 条消息）`,
    detail: {
      conversationId: input.conversationId,
      filePath: input.filePath,
      absPath: input.absPath,
      toolResultCount: input.toolResultCount,
      attempts: input.attempts,
      dropped: input.dropped,
      written: input.absPath !== null,
    },
  };
}
