/**
 * 记忆实体知识图谱（对齐文档 P3 第 10 条「实体知识图谱记忆」）。
 *
 * 从记忆内容中 LLM 抽取实体-关系-宾语三元组，构建记忆间的图谱关联：
 * - **加分**：查询里出现的实体，把含该实体的记忆检索分抬一截
 * - **扩池**：查询实体经三元组多跳关联到对端实体，把含对端实体的记忆拉进候选池
 * - **关联推荐**：从一条记忆出发，经共享实体找到相关记忆
 *
 * 与 kb-triples.ts 平行设计，但服务于记忆系统而非知识库文档检索。
 * 记忆通常很短（<500 字），无需分块，单次 LLM 调用即可抽取。
 *
 * 依赖方向：只依赖 db 层、chat-endpoint、chat-model、app-log；
 * 不 import memory.ts（memory.ts 反过来 import 本模块做 best-effort 抽取）。
 */

import { and, eq, sql, ne, isNull, or } from "drizzle-orm";

import { db } from "./db";
import { memoryTriples, memories } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { getChatBaseUrl, openAiApiRoot } from "./chat-endpoint";
import { getChatModelLabel, getChatRequestModelId } from "./chat-model";
import { getMemoryGraphBoostParams } from "./memory-graph-boost-detector";
import { detectMemoryGraphExtractTimeout } from "./memory-graph-extract-timeout-detector";
import { inferenceTimeoutMs } from "./inference-timeout-policy";

// ---------------------------------------------------------------------------
// 参数
// ---------------------------------------------------------------------------

/** 开关设置键（默认 "1" 开）。 */
export const MEMORY_GRAPH_ENABLED_KEY = "MEMORY_GRAPH_ENABLED";

/** 抽取输出的最大 token 数。 */
const EXTRACT_MAX_TOKENS = 512;

/** 每条记忆最多抽多少条三元组。 */
const MAX_TRIPLES_PER_MEMORY = 6;

/** 参与匹配的实体最短长度：单字实体全是噪音。 */
const ENTITY_MIN_LEN = 2;

/** 扩池上限：一次检索最多经图谱拉进这么多新记忆。 */
const GRAPH_EXPAND_MAX = 5;

/** 图谱信号查询的行数上限。 */
const GRAPH_SCAN_CAP = 10_000;

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

export interface MemoryTriple {
  id: number;
  subject: string;
  relation: string;
  object: string;
  memoryId: number;
  confidence: number | null;
  createdAt: number | null;
}

export interface MemoryGraphStats {
  totalTriples: number;
  totalEntities: number;
  totalMemoriesWithTriples: number;
  avgTriplesPerMemory: number;
}

export interface GraphSignalResult {
  /** 加分映射：memoryId → boost 分数。 */
  boosts: Map<number, number>;
  /** 扩池记忆 ID（经多跳拉进的新记忆）。 */
  expandedIds: number[];
}

export interface RelatedMemory {
  memoryId: number;
  content: string;
  category: string;
  /** 关联路径（共享实体或三元组关系）。 */
  via: string;
  /** 跳数（1 = 直接共享实体，2 = 经一跳三元组）。 */
  hops: number;
}

// ---------------------------------------------------------------------------
// LLM 抽取
// ---------------------------------------------------------------------------

type RawTriple = { s: string; r: string; o: string };

const EXTRACT_SYSTEM_PROMPT = [
  "你是记忆图谱抽取器。从给定记忆文本中抽取实体关系三元组（主语-关系-宾语）。",
  "规则：",
  "1. 只抽取文本明确陈述的事实关系，不要推测；",
  "2. 实体名归一化为短词（人名/产品名/概念名/工具名/项目名），去掉修饰和代词；",
  "3. 关系用简短的动词性短语（如 偏好/使用/负责/位于/包含/依赖/基于/属于）；",
  "4. 最多抽 6 条，宁缺毋滥；没有明确关系就返回空数组；",
  '5. 只输出 JSON：{"triples":[{"s":"主语","r":"关系","o":"宾语"}]}',
].join("\n");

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
    const { s, r, o } = item as Record<string, unknown>;
    if (typeof s !== "string" || typeof r !== "string" || typeof o !== "string") continue;
    const sub = s.trim(),
      rel = r.trim(),
      obj = o.trim();
    if (sub.length < ENTITY_MIN_LEN || obj.length < ENTITY_MIN_LEN || !rel) continue;
    if (sub.length > 40 || obj.length > 40 || rel.length > 24) continue;
    out.push({ s: sub, r: rel, o: obj });
  }
  return out.slice(0, MAX_TRIPLES_PER_MEMORY);
}

function chatEndpoint(): { apiRoot: string; model: string; apiKey: string } | null {
  const base = getChatBaseUrl();
  if (!base) return null;
  const model = getChatRequestModelId() ?? getChatModelLabel() ?? "";
  if (!model) return null;
  const apiKey = getSetting("VLLM_API_KEY");
  return { apiRoot: openAiApiRoot(base), model, apiKey };
}

// ---------------------------------------------------------------------------
// 核心函数
// ---------------------------------------------------------------------------

/**
 * 对一条记忆抽取三元组：删旧 → LLM 抽取 → 批量插入。
 *
 * best-effort：任何一步失败只 logEvent，不抛出。
 * 在 memory.ts 的 saveMemory / saveAgentMemory 之后 best-effort 调用。
 */
/** 抽取选项。 */
export interface ExtractTriplesOptions {
  /**
   * 内容已变更时置 true：抽取失败则清掉旧三元组（fail-closed）。
   * 宁可这条记忆暂时没有图谱关联，也不留下与当前正文不符的陈旧实体关系；
   * 下次编辑或维护会重新抽取。内容未变的调用点（状态恢复）不应置 true，
   * 旧三元组仍然匹配正文，保留它们能避免一次无谓的丢失。
   */
  clearStaleOnFailure?: boolean;
}

export async function extractMemoryTriples(
  memoryId: number,
  content: string,
  opts: ExtractTriplesOptions = {},
): Promise<number> {
  try {
    if (getSetting(MEMORY_GRAPH_ENABLED_KEY) !== "1") return 0;
  } catch {
    return 0;
  }
  if (!content || content.length < ENTITY_MIN_LEN * 2) return 0;

  let endpoint: ReturnType<typeof chatEndpoint>;
  try {
    endpoint = chatEndpoint();
  } catch {
    return 0;
  }
  if (!endpoint) return 0;

  // LLM 抽取（先抽取成功再删旧，避免抽取失败丢旧三元组）
  const controller = new AbortController();
  const timer = setTimeout(
    () => controller.abort(),
    inferenceTimeoutMs(detectMemoryGraphExtractTimeout(content.length)),
  );
  let rawTriples: RawTriple[] = [];
  try {
    const headers: Record<string, string> = { "content-type": "application/json" };
    if (endpoint.apiKey && endpoint.apiKey !== "EMPTY")
      headers.Authorization = `Bearer ${endpoint.apiKey}`;
    const res = await fetch(`${endpoint.apiRoot}/chat/completions`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        model: endpoint.model,
        temperature: 0,
        max_tokens: EXTRACT_MAX_TOKENS,
        stream: false,
        messages: [
          { role: "system", content: EXTRACT_SYSTEM_PROMPT },
          { role: "user", content: content.slice(0, 800) },
        ],
      }),
      signal: controller.signal,
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = (await res.json()) as { choices?: { message?: { content?: string } }[] };
    rawTriples = parseTriples(data.choices?.[0]?.message?.content ?? "");
  } catch (err) {
    logEvent({
      source: "agent",
      event: "memory_graph.extract_error",
      level: "warn",
      message: `记忆图谱：抽取失败 memoryId=${memoryId}：${err instanceof Error ? err.message : String(err)}`,
    });
    // fail-closed：正文已变的记忆抽取失败时，陈旧三元组表达的是错误关联，清掉而不是留着。
    if (opts.clearStaleOnFailure) {
      try {
        db.delete(memoryTriples).where(eq(memoryTriples.memoryId, memoryId)).run();
      } catch {
        // 清理失败（如下一轮维护重试）不影响主流程
      }
    }
    return 0;
  } finally {
    clearTimeout(timer);
  }

  // 抽取成功后删旧 + 插新
  // 竞态保护：抽取期间用户可能归档/取代/删除了这条记忆，
  // 此时不应再插入三元组（否则已归档记忆仍参与图谱检索）
  try {
    // 事务保护：状态复查 + delete + insert 必须在同一事务里原子完成。
    // 此前状态检查在事务外，删除恰好发生在「检查通过 → 事务写入」之间时，会向已删记忆插三元组。
    db.transaction(() => {
      const currentMem = db
        .select({ status: memories.status })
        .from(memories)
        .where(eq(memories.id, memoryId))
        .get();
      // pending（待确认）同样不参与图谱检索，与 archived / superseded 一并不抽取。
      if (
        !currentMem ||
        currentMem.status === "archived" ||
        currentMem.status === "superseded" ||
        currentMem.status === "pending"
      ) {
        db.delete(memoryTriples).where(eq(memoryTriples.memoryId, memoryId)).run();
        return;
      }
      db.delete(memoryTriples).where(eq(memoryTriples.memoryId, memoryId)).run();
      if (rawTriples.length > 0) {
        db.insert(memoryTriples)
          .values(
            rawTriples.map((t) => ({
              subject: t.s,
              relation: t.r,
              object: t.o,
              memoryId,
              confidence: 1.0,
            })),
          )
          .run();
      }
    });

    if (rawTriples.length === 0) return 0;
  } catch (err) {
    logEvent({
      source: "agent",
      event: "memory_graph.db_error",
      level: "warn",
      message: `记忆图谱：DB 操作失败 memoryId=${memoryId}：${err instanceof Error ? err.message : String(err)}`,
    });
    return 0;
  }

  logEvent({
    source: "agent",
    event: "memory_graph.extracted",
    level: "info",
    message: `记忆图谱：从 memoryId=${memoryId} 抽取 ${rawTriples.length} 条三元组`,
  });

  return rawTriples.length;
}

/**
 * 删除一条记忆的所有三元组。
 */
export function deleteMemoryTriples(memoryId: number): void {
  try {
    db.delete(memoryTriples).where(eq(memoryTriples.memoryId, memoryId)).run();
  } catch {
    // DB 锁定：best-effort，不阻断记忆删除
  }
}

/**
 * 列出记忆三元组（分页）。
 */
export function listMemoryTriples(limit = 100, offset = 0): MemoryTriple[] {
  const safeLimit = Math.max(1, Math.min(1000, Math.trunc(limit) || 100));
  const safeOffset = Math.max(0, Math.trunc(offset) || 0);
  try {
    return db
      .select()
      .from(memoryTriples)
      .limit(safeLimit)
      .offset(safeOffset)
      .all()
      .map(rowToTriple);
  } catch {
    return [];
  }
}

/**
 * 列出某条记忆的三元组。
 */
export function listTriplesForMemory(memoryId: number): MemoryTriple[] {
  try {
    return db
      .select()
      .from(memoryTriples)
      .where(eq(memoryTriples.memoryId, memoryId))
      .all()
      .map(rowToTriple);
  } catch {
    return [];
  }
}

/**
 * 图谱统计。
 */
export function getMemoryGraphStats(): MemoryGraphStats {
  try {
    const totalTriples =
      db
        .select({ count: sql<number>`count(*)` })
        .from(memoryTriples)
        .get()?.count ?? 0;
    if (totalTriples === 0) {
      return {
        totalTriples: 0,
        totalEntities: 0,
        totalMemoriesWithTriples: 0,
        avgTriplesPerMemory: 0,
      };
    }
    const entities = new Set<string>();
    const rows = db
      .select({ subject: memoryTriples.subject, object: memoryTriples.object })
      .from(memoryTriples)
      .limit(GRAPH_SCAN_CAP)
      .all();
    for (const r of rows) {
      entities.add(r.subject);
      entities.add(r.object);
    }
    const totalMemoriesWithTriples =
      db
        .select({ count: sql<number>`count(distinct ${memoryTriples.memoryId})` })
        .from(memoryTriples)
        .get()?.count ?? 0;
    return {
      totalTriples,
      totalEntities: entities.size,
      totalMemoriesWithTriples,
      avgTriplesPerMemory:
        totalMemoriesWithTriples > 0 ? totalTriples / totalMemoriesWithTriples : 0,
    };
  } catch {
    return {
      totalTriples: 0,
      totalEntities: 0,
      totalMemoriesWithTriples: 0,
      avgTriplesPerMemory: 0,
    };
  }
}

/**
 * 检索时图谱信号：对候选记忆加分 + 扩池。
 *
 * @param query 用户查询文本
 * @param candidateIds 候选记忆 ID 列表（BM25 + 向量检索的初步结果）
 * @returns 加分映射 + 扩池 ID
 */
export function memoryGraphSignals(query: string, candidateIds: number[]): GraphSignalResult {
  const boosts = new Map<number, number>();
  const expandedIds: number[] = [];

  try {
    if (getSetting(MEMORY_GRAPH_ENABLED_KEY) !== "1") return { boosts, expandedIds };
  } catch {
    return { boosts, expandedIds };
  }
  if (!query || candidateIds.length === 0) return { boosts, expandedIds };

  // 只取「当前有效记忆」的三元组：pending / archived / superseded / 已过期的三元组
  // 不得参与加分与扩池。此前全表扫描会让待确认记忆的实体经多跳把无关 active 记忆拉进候选。
  const now = Date.now();
  let allTriples: (typeof memoryTriples.$inferSelect)[];
  try {
    allTriples = db
      .select({
        id: memoryTriples.id,
        subject: memoryTriples.subject,
        relation: memoryTriples.relation,
        object: memoryTriples.object,
        memoryId: memoryTriples.memoryId,
        confidence: memoryTriples.confidence,
        createdAt: memoryTriples.createdAt,
      })
      .from(memoryTriples)
      .innerJoin(memories, eq(memoryTriples.memoryId, memories.id))
      .where(
        and(
          eq(memories.status, "active"),
          or(isNull(memories.validUntil), sql`${memories.validUntil} > ${now}`),
        ),
      )
      .limit(GRAPH_SCAN_CAP)
      .all();
  } catch {
    return { boosts, expandedIds };
  }

  if (allTriples.length === 0) return { boosts, expandedIds };

  // 自适应图谱加分参数：基于图谱规模动态调整
  const { boostPerHit, boostCap, expandMax } = getMemoryGraphBoostParams(allTriples.length);

  // 1. 直接命中：查询包含实体 → 加分
  const candidateSet = new Set(candidateIds);
  for (const t of allTriples) {
    if (query.includes(t.subject) || query.includes(t.object)) {
      if (candidateSet.has(t.memoryId)) {
        const current = boosts.get(t.memoryId) ?? 0;
        boosts.set(t.memoryId, Math.min(current + boostPerHit, boostCap));
      }
    }
  }

  // 2. 扩池：查询包含实体 → 经三元组找到关联实体 → 含关联实体的记忆拉进候选池
  const queryEntities = new Set<string>();
  for (const t of allTriples) {
    if (query.includes(t.subject)) queryEntities.add(t.object);
    if (query.includes(t.object)) queryEntities.add(t.subject);
  }

  if (queryEntities.size > 0) {
    const expandCandidates: number[] = [];
    for (const t of allTriples) {
      if (
        (queryEntities.has(t.subject) || queryEntities.has(t.object)) &&
        !candidateSet.has(t.memoryId)
      ) {
        expandCandidates.push(t.memoryId);
      }
    }
    // 去重 + 截断
    const unique = [...new Set(expandCandidates)].slice(0, expandMax);
    expandedIds.push(...unique);
  }

  return { boosts, expandedIds };
}

/**
 * 从一条记忆出发，经共享实体找到相关记忆（多跳）。
 *
 * @param memoryId 起始记忆
 * @param maxHops 最大跳数（1 = 直接共享实体，2 = 经一跳三元组）
 * @param limit 返回上限
 */
export function findRelatedMemories(memoryId: number, maxHops = 2, limit = 10): RelatedMemory[] {
  const safeLimit = Math.max(1, Math.min(100, Math.trunc(limit) || 10));
  try {
    return findRelatedMemoriesInner(memoryId, maxHops, safeLimit);
  } catch {
    return [];
  }
}

function findRelatedMemoriesInner(
  memoryId: number,
  maxHops: number,
  limit: number,
): RelatedMemory[] {
  const result: RelatedMemory[] = [];
  const seen = new Set<number>([memoryId]);

  // 起始记忆的实体
  const startTriples = db
    .select()
    .from(memoryTriples)
    .where(eq(memoryTriples.memoryId, memoryId))
    .all();

  if (startTriples.length === 0) return result;

  const startEntities = new Set<string>();
  for (const t of startTriples) {
    startEntities.add(t.subject);
    startEntities.add(t.object);
  }

  // Hop 1：共享实体的记忆
  const hop1Map = new Map<number, string[]>();
  for (const entity of startEntities) {
    const matches = db
      .select({
        memoryId: memoryTriples.memoryId,
        subject: memoryTriples.subject,
        object: memoryTriples.object,
      })
      .from(memoryTriples)
      .where(
        and(
          ne(memoryTriples.memoryId, memoryId),
          sql`(${memoryTriples.subject} = ${entity} OR ${memoryTriples.object} = ${entity})`,
        ),
      )
      .limit(GRAPH_SCAN_CAP)
      .all();
    for (const m of matches) {
      if (!hop1Map.has(m.memoryId)) hop1Map.set(m.memoryId, []);
      hop1Map.get(m.memoryId)!.push(entity);
    }
  }

  // 加入 hop 1 结果
  for (const [relatedId, viaEntities] of hop1Map) {
    if (seen.has(relatedId)) continue;
    seen.add(relatedId);
    const mem = db.select().from(memories).where(eq(memories.id, relatedId)).get();
    if (mem && mem.status === "active") {
      result.push({
        memoryId: relatedId,
        content: mem.content,
        category: mem.category,
        via: `共享实体: ${viaEntities.join(", ")}`,
        hops: 1,
      });
    }
  }

  // Hop 2：经三元组关系扩展
  if (maxHops >= 2 && result.length < limit) {
    const hop1Ids = new Set(result.map((r) => r.memoryId));
    for (const entity of startEntities) {
      // 找到 entity 的关系对端：entity 既可能作 subject 也可能作 object，
      // 两个方向都要查，否则只覆盖出边关系、漏掉入边关系。
      const asSubject = db
        .select({ endpoint: memoryTriples.object, relation: memoryTriples.relation })
        .from(memoryTriples)
        .where(eq(memoryTriples.subject, entity))
        .limit(GRAPH_SCAN_CAP)
        .all();
      const asObject = db
        .select({ endpoint: memoryTriples.subject, relation: memoryTriples.relation })
        .from(memoryTriples)
        .where(eq(memoryTriples.object, entity))
        .limit(GRAPH_SCAN_CAP)
        .all();
      const related = [...asSubject, ...asObject];
      for (const r of related) {
        // 找含对端实体的记忆
        const hop2 = db
          .select({ memoryId: memoryTriples.memoryId })
          .from(memoryTriples)
          .where(
            and(
              ne(memoryTriples.memoryId, memoryId),
              sql`(${memoryTriples.subject} = ${r.endpoint} OR ${memoryTriples.object} = ${r.endpoint})`,
            ),
          )
          .limit(GRAPH_EXPAND_MAX)
          .all();
        for (const h of hop2) {
          if (seen.has(h.memoryId) || hop1Ids.has(h.memoryId)) continue;
          seen.add(h.memoryId);
          const mem = db.select().from(memories).where(eq(memories.id, h.memoryId)).get();
          if (mem && mem.status === "active") {
            result.push({
              memoryId: h.memoryId,
              content: mem.content,
              category: mem.category,
              via: `${entity} —${r.relation}→ ${r.endpoint}`,
              hops: 2,
            });
            if (result.length >= limit) break;
          }
        }
        if (result.length >= limit) break;
      }
      if (result.length >= limit) break;
    }
  }

  return result.slice(0, limit);
}

/**
 * 查询某个实体的所有邻居（含该实体的所有记忆）。
 */
export function getEntityNeighbors(
  entity: string,
): { memoryId: number; content: string; relation: string; object: string }[] {
  try {
    return getEntityNeighborsInner(entity);
  } catch {
    return [];
  }
}

function getEntityNeighborsInner(
  entity: string,
): { memoryId: number; content: string; relation: string; object: string }[] {
  // 实体既可作为 subject 也可作为 object 出现，两边都要查
  const asSubject = db
    .select({
      memoryId: memoryTriples.memoryId,
      relation: memoryTriples.relation,
      object: memoryTriples.object,
    })
    .from(memoryTriples)
    .where(eq(memoryTriples.subject, entity))
    .limit(GRAPH_SCAN_CAP)
    .all();

  const asObject = db
    .select({
      memoryId: memoryTriples.memoryId,
      relation: memoryTriples.relation,
      object: memoryTriples.subject,
    })
    .from(memoryTriples)
    .where(eq(memoryTriples.object, entity))
    .limit(GRAPH_SCAN_CAP)
    .all();

  const triples = [...asSubject, ...asObject];

  const result: { memoryId: number; content: string; relation: string; object: string }[] = [];
  for (const t of triples) {
    const mem = db.select().from(memories).where(eq(memories.id, t.memoryId)).get();
    if (mem) {
      result.push({
        memoryId: t.memoryId,
        content: mem.content,
        relation: t.relation,
        object: t.object,
      });
    }
  }
  return result;
}

// ---------------------------------------------------------------------------
// 辅助函数
// ---------------------------------------------------------------------------

function rowToTriple(row: typeof memoryTriples.$inferSelect): MemoryTriple {
  return {
    id: row.id,
    subject: row.subject,
    relation: row.relation,
    object: row.object,
    memoryId: row.memoryId,
    confidence: row.confidence,
    createdAt: row.createdAt,
  };
}
