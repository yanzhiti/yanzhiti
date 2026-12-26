/**
 * 知识图谱三元组：摄取时 LLM 抽取实体关系，检索时实体匹配加分 / 扩池。
 *
 * 为什么不上图数据库：个人知识库的实体规模（百~千级）用 SQLite 的两列索引
 * （subject / object）就能毫秒级完成等值查找，引入 Neo4j 只会换来部署与
 * 运维负担。多跳推理的收益主要来自两件事，都不需要图查询语言：
 *   1. **加分**：查询里出现的实体，把它所在分块的融合分抬一截 —— 解决
 *      「关键词和向量都没排上来，但实体确实在这篇文档里」；
 *   2. **扩池**：查询实体经三元组关联到对端实体（A—属于—B），把含 B 的
 *      分块拉进候选池 —— 解决「答案文档根本没提查询里的词，多跳才到得了」。
 *
 * 依赖方向（与 kb-verify 同律）：只依赖 db 层、chat-endpoint（端点解析）、
 * chat-model（模型解析）与 kb-events（审计）；**不 import chat.ts /
 * knowledge.ts / kb-ingest.ts** —— 它们反过来 import 本模块，成环就乱了。
 *
 * 抽取的失败语义：best-effort。LLM 抽取在摄取管线末尾触发，失败只 logEvent，
 * 不回滚文档状态、不阻塞队列 —— 三元组是召回增强，不是索引本体。
 */
import { and, eq, inArray, sql } from "drizzle-orm";

import { db } from "./db";
import { kbTriples, knowledgeChunks, knowledgeDocs } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { recordKbEvent } from "./kb-events";
import { getChatBaseUrl, openAiApiRoot } from "./chat-endpoint";
import { getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { getKbGraphBoostParams } from "./kb-triples-boost-detector";
import { detectTripleTimeout } from "./triple-timeout-detector";
import { inferenceTimeoutMs } from "./inference-timeout-policy";
import { getTripleBatchSize } from "./triple-batch-size-detector";
import type { KbTripleView } from "../shared/knowledge";

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** 开关设置键（db/settings.ts 注册，默认 "1" 开）。 */
export const KB_TRIPLE_EXTRACT_ENABLED_KEY = "KB_TRIPLE_EXTRACT_ENABLED";

/** 单块文本送入 prompt 的字符上限：截断保头，抽取靠前句子就够。 */
const TRIPLE_CHUNK_CHAR_CAP = 800;

/** 每块最多抽多少条三元组：贪多只会抽出噪音关系。 */
const TRIPLE_MAX_PER_CHUNK = 8;

/** 抽取输出的最大 token 数：4 块 × 8 条短 JSON，1024 绰绰有余。 */
const TRIPLE_MAX_TOKENS = 1024;

/** 单条插入批量上限（SQLite 默认 999 参数限制，7 列 × 100 = 700 安全）。 */
const INSERT_BATCH = 100;

/** 参与匹配的实体最短长度：单字实体（"的"/"我"）全是噪音。 */
const GRAPH_ENTITY_MIN_LEN = 2;

/** 图谱信号查询的行数上限：防御性，个人库远到不了。 */
const GRAPH_TRIPLE_SCAN_CAP = 20_000;

// ---------------------------------------------------------------------------
// 端点与开关
// ---------------------------------------------------------------------------

/** 三元组抽取是否开启（设置项默认开；无可用模型时自动跳过）。 */
function tripleExtractEnabled(): boolean {
  return getSetting(KB_TRIPLE_EXTRACT_ENABLED_KEY) !== "0";
}

/** 解析当前对话模型的 OpenAI 兼容端点；无可用模型返回 null（抽取跳过）。 */
function chatEndpoint(): { apiRoot: string; model: string } | null {
  const base = getChatBaseUrl();
  if (!base) return null;
  const model = getChatRequestModelId() ?? getChatModelLabel() ?? "";
  if (!model) return null;
  return { apiRoot: openAiApiRoot(base), model };
}

// ---------------------------------------------------------------------------
// LLM 抽取
// ---------------------------------------------------------------------------

type RawTriple = { s: string; r: string; o: string; b?: number };

const TRIPLE_SYSTEM_PROMPT = [
  "你是知识图谱抽取器。从给定文本中抽取实体关系三元组（主语-关系-宾语）。",
  "规则：",
  "1. 只抽取文本明确陈述的事实关系，不要推测或补全；",
  "2. 实体名归一化为短词（人名/产品名/概念名/机构名），去掉修饰和代词；",
  "3. 关系用简短的动词性短语（如 属于/负责/位于/包含/依赖/基于）；",
  "4. 每块最多抽 8 条，宁缺毋滥；没有明确关系就返回空数组；",
  "5. 每条标注来源块号 b（从 1 起）；",
  '6. 只输出 JSON：{"triples":[{"s":"主语","r":"关系","o":"宾语","b":1}]}',
].join("\n");

/** 容忍围栏与闲话的 JSON 抽取（与 kb-verify.parseVerdicts 同思路）。 */
function parseTriples(raw: string): RawTriple[] {
  const start = raw.indexOf("{");
  const end = raw.lastIndexOf("}");
  if (start < 0 || end <= start) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw.slice(start, end + 1));
  } catch {
    return [];
  }
  const arr = (parsed as { triples?: unknown })?.triples;
  if (!Array.isArray(arr)) return [];
  const out: RawTriple[] = [];
  for (const item of arr) {
    if (!item || typeof item !== "object") continue;
    const { s, r, o, b } = item as Record<string, unknown>;
    if (typeof s !== "string" || typeof r !== "string" || typeof o !== "string") continue;
    const sub = s.trim(),
      rel = r.trim(),
      obj = o.trim();
    if (sub.length < GRAPH_ENTITY_MIN_LEN || obj.length < GRAPH_ENTITY_MIN_LEN || !rel) continue;
    if (sub.length > 40 || obj.length > 40 || rel.length > 24) continue;
    out.push({ s: sub, r: rel, o: obj, b: typeof b === "number" ? b : undefined });
  }
  return out;
}

/**
 * 把整批三元组归位到具体分块：模型标注的块号优先，未标注时按实体词出现在
 * 哪块归位，都对不上挂到首块（同文档，文档级正确性已保证）。
 */
function assignToChunks(
  batch: { chunkId: number; text: string }[],
  triples: RawTriple[],
): { chunkId: number; triple: RawTriple }[] {
  const out: { chunkId: number; triple: RawTriple }[] = [];
  const counts = new Map<number, number>();
  for (const t of triples) {
    let idx = typeof t.b === "number" && t.b >= 1 && t.b <= batch.length ? t.b - 1 : -1;
    if (idx < 0) idx = batch.findIndex((b) => b.text.includes(t.s) || b.text.includes(t.o));
    if (idx < 0) idx = 0;
    const chunkId = batch[idx]!.chunkId;
    const n = (counts.get(chunkId) ?? 0) + 1;
    counts.set(chunkId, n);
    if (n <= TRIPLE_MAX_PER_CHUNK) out.push({ chunkId, triple: t });
  }
  return out;
}

/** 对一批分块做一次非流式 LLM 调用，返回 (chunkId, 三元组) 对。 */
async function extractBatch(
  endpoint: { apiRoot: string; model: string },
  batch: { chunkId: number; text: string }[],
): Promise<{ chunkId: number; triple: RawTriple }[]> {
  const user = batch
    .map((b, i) => `[块${i + 1}]\n${b.text.slice(0, TRIPLE_CHUNK_CHAR_CAP)}`)
    .join("\n\n");
  const controller = new AbortController();
  const timer = setTimeout(
    () => controller.abort(),
    inferenceTimeoutMs(detectTripleTimeout(batch.length)),
  );
  try {
    const res = await fetch(`${endpoint.apiRoot}/chat/completions`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({
        model: endpoint.model,
        temperature: 0,
        max_tokens: TRIPLE_MAX_TOKENS,
        stream: false,
        messages: [
          { role: "system", content: TRIPLE_SYSTEM_PROMPT },
          { role: "user", content: user },
        ],
      }),
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = (await res.json()) as { choices?: { message?: { content?: string } }[] };
    return assignToChunks(batch, parseTriples(data.choices?.[0]?.message?.content ?? ""));
  } finally {
    clearTimeout(timer);
  }
}

// ---------------------------------------------------------------------------
// 抽取编排（摄取管线末尾调用）
// ---------------------------------------------------------------------------

/**
 * 对一篇文档抽取三元组：删旧 → 按批 LLM 抽取 → 批量插入 → 记审计。
 *
 * best-effort：任何一步失败只 logEvent 并返回，不抛出 —— 调用方（摄取队列）
 * 把它当增强步骤，不应因图谱抽取失败把文档打回 parsing。单批失败不中断
 * 整篇：部分三元组也有价值。
 */
export async function extractDocTriples(
  kbId: number,
  docId: number,
): Promise<{ inserted: number; skipped: string | null }> {
  if (!tripleExtractEnabled()) return { inserted: 0, skipped: "disabled" };
  const endpoint = chatEndpoint();
  if (!endpoint) return { inserted: 0, skipped: "no-model" };

  const started = Date.now();
  const chunks = db
    .select({ id: knowledgeChunks.id, content: knowledgeChunks.content })
    .from(knowledgeChunks)
    .where(and(eq(knowledgeChunks.docId, docId), eq(knowledgeChunks.kbId, kbId)))
    .all();
  if (chunks.length === 0) return { inserted: 0, skipped: "no-chunks" };

  // 重新索引先清旧三元组（调用方事务里已删时这里是无害的空操作）
  db.delete(kbTriples).where(eq(kbTriples.docId, docId)).run();

  const collected: { chunkId: number; triple: RawTriple }[] = [];
  const batchSize = getTripleBatchSize(chunks.length);
  for (let i = 0; i < chunks.length; i += batchSize) {
    const batch = chunks.slice(i, i + batchSize).map((c) => ({ chunkId: c.id, text: c.content }));
    try {
      collected.push(...(await extractBatch(endpoint, batch)));
    } catch (e) {
      logEvent({
        source: "kb",
        event: "triple_extract.batch_failed",
        message: `batch extract failed (doc=${docId} batch=${i}): ${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }
  if (collected.length === 0) return { inserted: 0, skipped: "no-triples" };

  // 同文档内去重（不同块可能抽到同一条关系）
  const seen = new Set<string>();
  const rows = collected
    .filter(({ triple }) => {
      const key = `${triple.s}\u0000${triple.r}\u0000${triple.o}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    })
    .map(({ chunkId, triple }) => ({
      kbId,
      docId,
      chunkId,
      subject: triple.s,
      relation: triple.r,
      object: triple.o,
      createdAt: Date.now(),
    }));

  for (let i = 0; i < rows.length; i += INSERT_BATCH) {
    db.insert(kbTriples)
      .values(rows.slice(i, i + INSERT_BATCH))
      .run();
  }
  recordKbEvent({
    kbId,
    docId,
    action: "triple_extract",
    detail: {
      inserted: rows.length,
      chunks: chunks.length,
      elapsedMs: Date.now() - started,
      model: endpoint.model,
    },
  });
  return { inserted: rows.length, skipped: null };
}

// ---------------------------------------------------------------------------
// 检索期：实体匹配加分 + 多跳扩池
// ---------------------------------------------------------------------------

export type GraphSignals = {
  /** chunkId → 图谱加分（叠加到融合分上，受 GRAPH_BOOST_CAP 约束）。 */
  boosts: Map<number, number>;
  /** 不在候选池里、但经实体关联应拉进来的分块 id（已按关联强度排序截断）。 */
  expandIds: number[];
};

/**
 * 从查询里识别已知实体，算出加分与扩池信号。
 *
 * 一次查询取库内全量三元组（3 小列，个人库毫秒级），在内存里建实体→分块
 * 与实体→邻接实体的倒排：直接命中的实体给其分块记权重 2，经一跳关联到的
 * 对端实体记权重 1 —— 多跳扩池就靠这层邻接。候选池内的分块转成加分，
 * 池外的按权重排序取前几个扩池。
 */
export function graphSignals(kbId: number, query: string, poolChunkIds: Set<number>): GraphSignals {
  const boosts = new Map<number, number>();
  const expandIds: number[] = [];
  const q = query.trim();
  if (!q) return { boosts, expandIds };

  const rows = db
    .select({
      subject: kbTriples.subject,
      object: kbTriples.object,
      chunkId: kbTriples.chunkId,
    })
    .from(kbTriples)
    .where(eq(kbTriples.kbId, kbId))
    .limit(GRAPH_TRIPLE_SCAN_CAP)
    .all();
  if (rows.length === 0) return { boosts, expandIds };

  // 实体 → 出现过的分块；实体 → 邻接实体（无向，多跳扩池用）
  const entityChunks = new Map<string, Set<number>>();
  const neighbors = new Map<string, Set<string>>();
  for (const r of rows) {
    let sc = entityChunks.get(r.subject);
    if (!sc) entityChunks.set(r.subject, (sc = new Set()));
    sc.add(r.chunkId);
    let oc = entityChunks.get(r.object);
    if (!oc) entityChunks.set(r.object, (oc = new Set()));
    oc.add(r.chunkId);
    let sn = neighbors.get(r.subject);
    if (!sn) neighbors.set(r.subject, (sn = new Set()));
    sn.add(r.object);
    let on = neighbors.get(r.object);
    if (!on) neighbors.set(r.object, (on = new Set()));
    on.add(r.subject);
  }

  // 查询直接命中的实体（含子串匹配：查「张三的职责」，实体「张三」应命中）
  const direct = new Set<string>();
  for (const entity of entityChunks.keys()) {
    if (entity.length >= GRAPH_ENTITY_MIN_LEN && q.includes(entity)) direct.add(entity);
  }
  if (direct.size === 0) return { boosts, expandIds };

  // 自适应图谱加分参数（按图谱规模 / 命中密度 / 候选池大小）
  const params = getKbGraphBoostParams(rows.length, direct.size, poolChunkIds.size);

  // 分块权重：直接命中记 2，一跳关联实体记 1
  const chunkWeight = new Map<number, number>();
  const addWeight = (chunkId: number, w: number) =>
    chunkWeight.set(chunkId, (chunkWeight.get(chunkId) ?? 0) + w);
  for (const e of direct) {
    for (const c of entityChunks.get(e) ?? []) addWeight(c, 2);
  }
  for (const e of direct) {
    for (const n of neighbors.get(e) ?? []) {
      if (direct.has(n)) continue;
      for (const c of entityChunks.get(n) ?? []) addWeight(c, 1);
    }
  }

  for (const [chunkId, w] of chunkWeight) {
    if (poolChunkIds.has(chunkId)) {
      boosts.set(chunkId, Math.min(params.boostCap, w * params.boostPerWeight));
    }
  }
  const outCandidates = [...chunkWeight.entries()]
    .filter(([c]) => !poolChunkIds.has(c))
    .sort((a, b) => b[1] - a[1]);
  expandIds.push(...outCandidates.slice(0, params.expandMax).map(([c]) => c));
  return { boosts, expandIds };
}

// ---------------------------------------------------------------------------
// CRUD（RPC / 删库清理调用）
// ---------------------------------------------------------------------------

/** 文档重新索引前清旧三元组。 */
export function deleteDocTriples(docId: number): void {
  db.delete(kbTriples).where(eq(kbTriples.docId, docId)).run();
}

/** 删知识库时连带清图谱（knowledge.deleteKb 调用）。 */
export function deleteKbTriples(kbId: number): void {
  db.delete(kbTriples).where(eq(kbTriples.kbId, kbId)).run();
}

/** 库内三元组总数（召回测试页 / 治理页展示）。 */
export function countKbTriples(kbId: number): number {
  const row = db
    .select({ n: sql<number>`count(*)` })
    .from(kbTriples)
    .where(eq(kbTriples.kbId, kbId))
    .get();
  return row?.n ?? 0;
}

/** 列出库内三元组（召回测试页图谱面板；支持按实体/关系词过滤）。 */
export function listKbTriples(
  kbId: number,
  opts: { search?: string; limit?: number } = {},
): KbTripleView[] {
  const limit = Math.min(opts.limit ?? 200, 1000);
  const search = opts.search?.trim().toLowerCase();
  const rows = search
    ? db
        .select()
        .from(kbTriples)
        .where(
          and(
            eq(kbTriples.kbId, kbId),
            sql`(lower(${kbTriples.subject}) like ${"%" + search + "%"} or lower(${kbTriples.object}) like ${"%" + search + "%"} or lower(${kbTriples.relation}) like ${"%" + search + "%"})`,
          ),
        )
        .limit(limit)
        .all()
    : db.select().from(kbTriples).where(eq(kbTriples.kbId, kbId)).limit(limit).all();

  const docIds = [...new Set(rows.map((r) => r.docId))];
  const docNames = new Map<number, string>();
  if (docIds.length > 0) {
    const docs = db
      .select({ id: knowledgeDocs.id, name: knowledgeDocs.name })
      .from(knowledgeDocs)
      .where(inArray(knowledgeDocs.id, docIds))
      .all();
    for (const d of docs) docNames.set(d.id, d.name);
  }
  return rows.map((r) => ({
    id: r.id,
    docId: r.docId,
    docName: docNames.get(r.docId) ?? `#${r.docId}`,
    chunkId: r.chunkId,
    subject: r.subject,
    relation: r.relation,
    object: r.object,
  }));
}
