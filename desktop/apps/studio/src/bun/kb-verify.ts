/**
 * 答案归因校验（逐句核对回答是否被检索资料支持）。
 *
 * 设计四条铁律（来自 2026-10 的 RAG 技术调研，对照"本地 RAG 规划"的校验器设计
 * 并修正了它的两处硬伤）：
 * 1. **标注不拦截**：校验结果只展示（徽章 + 无据句清单），绝不拦答案、绝不改写。
 *    校验器自己也是模型，也会幻觉 —— 硬拦截会把正确答案误杀。
 * 2. **复用主模型，不另起校验模型**：规划里独立的 4B 校验器是被 16GB 显存逼出来
 *    的妥协；这里一次非流式调用复用当前会话模型，答案已经证明它认识这批资料。
 * 3. **异步收尾后跑**：emitDone 之后再触发，答案先回用户手里；校验完成经
 *    `chatVerified` 推送补上徽章。失败安静放弃（logEvent 留痕），用户零感知。
 * 4. **证据即检索结果**：chat 链路用 citations 回表取分块全文，agent 链路用本轮
 *    `knowledge_search` 的 tool_end 输出 —— 不做第二次检索（查一遍没查到的东西，
 *    再查一遍还是查不到，只会白花钱）。
 *
 * 与其余子系统的关系：不 import chat.ts（避免 chat ↔ kb-verify 循环依赖，
 * base/model 由调用方传入）；只依赖 db 层与 shared 类型。
 */
import { and, eq, inArray } from "drizzle-orm";

import { db } from "./db";
import { knowledgeChunks, messages } from "./db/schema";
import { logEvent } from "./app-log";
import { detectVerifyTimeout } from "./verify-timeout-detector";
import { inferenceTimeoutMs } from "./inference-timeout-policy";
import { detectVerifyMaxSentences } from "./verify-max-sentences-detector";
import { detectVerifyMaxTokens } from "./verify-max-tokens-detector";
import { detectPerChunkCharCap } from "./per-chunk-char-cap-detector";
import type { KbCitation, KbVerification } from "../shared/knowledge";

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** 证据总字符预算：参考资料再多也得给答案留地方（128k 窗口的小模型更紧）。 */
export const VERIFY_EVIDENCE_CHAR_BUDGET = 12_000;

/** 开关设置键（db/settings.ts 注册，默认 "1" 开）。 */
export const KB_VERIFY_ENABLED_KEY = "KB_VERIFY_ENABLED";

// ---------------------------------------------------------------------------
// 分句
// ---------------------------------------------------------------------------

/**
 * 把回答拆成"待核查的断言句"。
 *
 * 只拆**事实断言**：标题行、列表标记、表格、代码块、纯引用标注（[1][2]）这些
 * 结构性内容直接跳过 —— 让模型对着"## 总结"打 supported/unsupported 没有意义，
 * 还会稀释真断言的判定质量。句末的 [n] 引用标记保留：它帮校验模型对上证据编号。
 */
export function splitSentences(answer: string): string[] {
  // 代码块整体剔除（``` 围栏内的内容是工具产物/示例，不是断言）。
  const withoutCode = answer.replace(/```[\s\S]*?```/g, "");

  const sentences: string[] = [];
  for (const rawLine of withoutCode.split(/\n+/)) {
    const line = rawLine.trim();
    if (!line) continue;
    // 结构性内容跳过：标题 / 列表标记 / 表格行 / 引用块 / 纯引用标注。
    if (/^#{1,6}\s/.test(line)) continue;
    if (/^[-*+]\s*$/.test(line)) continue;
    if (/^\|/.test(line)) continue;
    if (/^>\s?/.test(line)) continue;
    if (/^(?:\[\d+\]\s*)+$/.test(line)) continue;
    // 列表项：剥掉标记后按普通句处理（"- 退款需在 7 天内申请" 是真断言）。
    const bare = line.replace(/^[-*+]\s+/, "").replace(/^\d+[.)]\s+/, "");
    if (!bare.trim()) continue;
    // 按中英文句末标点切分（保留标点，方便模型读）。
    for (const s of bare.split(/(?<=[。！？；!?;])/)) {
      const trimmed = s.trim();
      // 过短的碎片（"是的。""如上。"）不是可判定的断言。
      if (trimmed.length < 4) continue;
      sentences.push(trimmed);
    }
  }
  return sentences;
}

// ---------------------------------------------------------------------------
// 证据组装
// ---------------------------------------------------------------------------

/**
 * chat 链路的证据：citations（docId + seq）回 `knowledge_chunks` 表取分块全文。
 *
 * citation.snippet 只是 120 字摘要，直接拿它当证据会把"部分支持"放大成
 * "无依据"；回表取全文才能做诚实的逐句判定。
 */
export function citationEvidence(citations: KbCitation[]): string[] {
  const parts: string[] = [];
  try {
    for (const c of citations) {
      const row = db
        .select({ content: knowledgeChunks.content, headingPath: knowledgeChunks.headingPath })
        .from(knowledgeChunks)
        .where(and(eq(knowledgeChunks.docId, c.docId), eq(knowledgeChunks.seq, c.seq)))
        .get();
      const head = row?.headingPath ? `（${c.docName} › ${row.headingPath}）` : `（${c.docName}）`;
      const body = (row?.content ?? c.snippet).slice(0, detectPerChunkCharCap(citations.length));
      parts.push(`[${c.n}]${head}\n${body}`);
    }
  } catch {
    // 回表失败：用 snippet 摘要兜底（比没有证据强，判定会偏保守）。
    return citations.map((c) => `[${c.n}]（${c.docName}）\n${c.snippet}`);
  }
  return parts;
}

/** 按字符预算拼证据文本（超出预算的后面的条目截断或丢弃，编号保留）。 */
export function buildEvidenceText(
  parts: string[],
  budget: number = VERIFY_EVIDENCE_CHAR_BUDGET,
): string {
  let used = 0;
  const kept: string[] = [];
  for (const part of parts) {
    if (used >= budget) break;
    const slice = part.length > budget - used ? part.slice(0, budget - used) : part;
    kept.push(slice);
    used += slice.length;
  }
  return kept.join("\n\n");
}

// ---------------------------------------------------------------------------
// 校验调用
// ---------------------------------------------------------------------------

/** 从模型输出里抠出 verdicts JSON（容忍 ```json 围栏 / 前后闲话）。 */
function parseVerdicts(raw: string): Array<{ i: number; v: string }> | null {
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");
  if (start < 0 || end <= start) return null;
  try {
    const parsed = JSON.parse(raw.slice(start, end + 1)) as { verdicts?: unknown };
    if (!Array.isArray(parsed.verdicts)) return null;
    const out: Array<{ i: number; v: string }> = [];
    for (const item of parsed.verdicts) {
      if (typeof item !== "object" || item === null) continue;
      const { i, v } = item as { i?: unknown; v?: unknown };
      if (typeof i !== "number" || typeof v !== "string") continue;
      if (v !== "supported" && v !== "unsupported") continue;
      out.push({ i, v });
    }
    return out.length > 0 ? out : null;
  } catch {
    return null;
  }
}

/**
 * 逐句核对答案与证据的支持性。
 *
 * 返回 null = 不具备校验条件（无证据 / 无断言句 / 句子超上限），调用方不该落库；
 * 返回 status=failed 的对象 = 具备条件但校验没跑成（超时 / 模型输出不可解析），
 * 同样不落库（列空 = 未校验），只在 app.log 留痕。
 */
export async function verifyAnswerSupport(opts: {
  answer: string;
  /** 证据文本（已按预算拼好）。 */
  evidence: string;
  /** OpenAI 兼容 API 根（含 /v1，由调用方用 openAiApiRoot 处理过）。 */
  apiRoot: string;
  /** 请求体里的 model id（本地是解析后的路径）。 */
  model: string;
}): Promise<KbVerification | null> {
  const sentences = splitSentences(opts.answer);
  if (sentences.length === 0) return null;
  if (sentences.length > detectVerifyMaxSentences(opts.answer.length)) return null;

  const isLocal = opts.apiRoot.includes("127.0.0.1") || opts.apiRoot.includes("localhost");
  const timeoutMs = inferenceTimeoutMs(
    detectVerifyTimeout({
      sentenceCount: sentences.length,
      evidenceChars: opts.evidence.length,
      isLocal,
    }),
  );

  const started = Date.now();
  const listing = sentences.map((s, i) => `${i + 1}. ${s}`).join("\n");
  const system =
    "你是事实核查员。给你【参考资料】和【待核查回答】，回答已按句编号。请逐句判断：" +
    "该句的事实内容是否能被参考资料直接支持或合理推断。\n" +
    "判定规则：\n" +
    "- 资料中有对应内容（含数字、名称、因果的直接对应）= supported\n" +
    "- 过渡语、总结语、礼貌用语、引用标注 = supported\n" +
    "- 资料完全没提、也无法从资料推断 = unsupported\n" +
    "- 拿不准时倾向 supported（宁可漏报误报，不可误杀正确答案）\n" +
    '只输出 JSON：{"verdicts": [{"i": 1, "v": "supported"}, ...]}，i 是句号，' +
    "必须覆盖每一个编号，不要输出其他内容。";

  try {
    const response = await fetch(`${opts.apiRoot}/chat/completions`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        model: opts.model,
        messages: [
          { role: "system", content: system },
          {
            role: "user",
            content: `【参考资料】\n${opts.evidence}\n\n【待核查回答】\n${listing}`,
          },
        ],
        temperature: 0,
        max_tokens: detectVerifyMaxTokens(sentences.length, isLocal),
        stream: false,
      }),
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!response.ok) {
      throw new Error(`verify HTTP ${response.status}`);
    }
    const json = (await response.json()) as {
      choices?: Array<{ message?: { content?: string } }>;
    };
    const content = json.choices?.[0]?.message?.content ?? "";
    const verdicts = parseVerdicts(content);
    if (!verdicts) throw new Error("verify output not parseable");

    const byIndex = new Map(verdicts.map((v) => [v.i, v.v]));
    const unsupported: number[] = [];
    for (let i = 1; i <= sentences.length; i++) {
      if (byIndex.get(i) === "unsupported") unsupported.push(i);
    }
    return {
      status: "done",
      total: sentences.length,
      supported: sentences.length - unsupported.length,
      unsupported,
      model: opts.model,
      elapsedMs: Date.now() - started,
    };
  } catch (error) {
    const elapsedMs = Date.now() - started;
    logEvent({
      level: "warn",
      source: "kb",
      event: "kb.verify.failed",
      message: `答案校验失败：${error instanceof Error ? error.message : String(error)}`,
      detail: { model: opts.model, sentences: sentences.length, elapsedMs },
    });
    return {
      status: "failed",
      total: sentences.length,
      supported: 0,
      unsupported: [],
      model: opts.model,
      elapsedMs,
    };
  }
}

// ---------------------------------------------------------------------------
// 落库 + 推送
// ---------------------------------------------------------------------------

type VerifiedListener = (payload: {
  conversationId: number;
  messageId: number;
  verification: KbVerification;
}) => void;

const verifiedListeners = new Set<VerifiedListener>();

/** 校验完成事件（rpc 层转发给 webview，消息气泡上补徽章）。 */
export function onKbVerified(cb: VerifiedListener): () => void {
  verifiedListeners.add(cb);
  return () => verifiedListeners.delete(cb);
}

/**
 * 校验一条已落库的 assistant 消息并把结果补写到消息行上。
 *
 * 全链路 no_raise：这里跑在回合收尾后的 fire-and-forget 里，任何失败都不能
 * 影响 UI。status=failed 不落库（列保持空 = 未校验），成功才写 + 推送。
 */
export async function verifyAndStoreMessage(opts: {
  conversationId: number;
  messageId: number;
  answer: string;
  /** 证据文本（chat 链路 citationEvidence / agent 链路 tool_end 输出）。 */
  evidence: string;
  apiRoot: string;
  model: string;
}): Promise<void> {
  if (!opts.answer.trim() || !opts.evidence.trim()) return;
  const verification = await verifyAnswerSupport({
    answer: opts.answer,
    evidence: opts.evidence,
    apiRoot: opts.apiRoot,
    model: opts.model,
  });
  if (!verification || verification.status !== "done") return;

  try {
    db.update(messages)
      .set({ verification: JSON.stringify(verification) })
      .where(eq(messages.id, opts.messageId))
      .run();
  } catch (error) {
    logEvent({
      level: "warn",
      source: "kb",
      event: "kb.verify.persist_failed",
      message: `校验结果落库失败：${error instanceof Error ? error.message : String(error)}`,
      detail: { messageId: opts.messageId },
    });
    return;
  }
  for (const cb of verifiedListeners) {
    try {
      cb({ conversationId: opts.conversationId, messageId: opts.messageId, verification });
    } catch {
      // 单个监听器异常不影响其他监听者。
    }
  }
}

/** 消息行的 verification 列 → KbVerification（空/坏 JSON 返回 null）。 */
export function parseVerification(row: { verification: string | null }): KbVerification | null {
  if (!row.verification) return null;
  try {
    const parsed = JSON.parse(row.verification) as KbVerification;
    if (parsed && (parsed.status === "done" || parsed.status === "failed")) return parsed;
    return null;
  } catch {
    return null;
  }
}

/** 按文档 id 批量取分块内容（agent 链路的证据补充，当前保留给测试用）。 */
export function chunkContents(docIds: number[]): Map<number, string[]> {
  const out = new Map<number, string[]>();
  if (docIds.length === 0) return out;
  try {
    const rows = db
      .select({ docId: knowledgeChunks.docId, content: knowledgeChunks.content })
      .from(knowledgeChunks)
      .where(inArray(knowledgeChunks.docId, docIds))
      .all();
    for (const row of rows) {
      const list = out.get(row.docId) ?? [];
      list.push(row.content);
      out.set(row.docId, list);
    }
  } catch {
    // ignore
  }
  return out;
}
