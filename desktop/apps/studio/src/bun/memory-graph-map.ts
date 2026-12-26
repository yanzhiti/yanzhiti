/**
 * 记忆图谱数据构建：把长期记忆库投影成两张可直接渲染的图。
 *
 * - tag    ：标签共现地图（记忆 → 标签集合 → 标签两两连边，权重=共同出现次数）
 * - entity ：实体关系图（memory_triples 的主-谓-宾聚合，边权=提及次数）
 *
 * 只读取 active 且未过期的记忆；节点上限、每点最多 5 条边，避免变成毛球。
 * 坐标由 memory-graph-layout.ts 在主进程算好，前端零物理计算。
 */
import { and, eq, isNull, or, sql } from "drizzle-orm";

import { db } from "./db";
import { memories, memoryTriples } from "./db/schema";
import { layoutMemoryGraph, type LayoutLinkInput, type LayoutNodeInput } from "./memory-graph-layout";
import type {
  MemoryCategory,
  MemoryGraphData,
  MemoryGraphMode,
  MemoryGraphSample,
} from "../shared/memory";

const MAX_TAG_NODES = 180;
const MAX_ENTITY_NODES = 200;
const MAX_EDGES_PER_NODE = 5;
const MAX_SAMPLES_PER_NODE = 3;
const MAX_MEMORY_SCAN = 5000;
const MAX_TRIPLE_SCAN = 10000;
const SAMPLE_CHARS = 160;

interface TagMemoryRow {
  id: number;
  content: string;
  category: string;
  tags: string;
}

interface TripleRow {
  memoryId: number;
  subject: string;
  relation: string;
  object: string;
  content: string;
  category: string;
}

function parseTags(raw: string | null): string[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const out: string[] = [];
    const seen = new Set<string>();
    for (const item of parsed) {
      if (typeof item !== "string") continue;
      const tag = item.trim();
      if (!tag || seen.has(tag)) continue;
      seen.add(tag);
      out.push(tag);
    }
    return out;
  } catch {
    return [];
  }
}

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

function sampleOf(row: { id: number; content: string; category: string }): MemoryGraphSample {
  return {
    id: row.id,
    content: truncate(row.content, SAMPLE_CHARS),
    category: row.category as MemoryCategory,
  };
}

function addSample(map: Map<string, MemoryGraphSample[]>, key: string, sample: MemoryGraphSample) {
  const list = map.get(key) ?? [];
  if (list.length >= MAX_SAMPLES_PER_NODE) return;
  if (list.some((s) => s.id === sample.id)) return;
  list.push(sample);
  map.set(key, list);
}

function pruneLinks(
  links: LayoutLinkInput[],
  ids: Set<string>,
  perNode = MAX_EDGES_PER_NODE,
): LayoutLinkInput[] {
  // 全局容量剪枝：按权重从高到低取边，任一端点满额就丢弃。
  // 只按单点 top5 取并集会保留枢纽的全部连边（每个叶子都把枢纽当 top1），
  // 结果仍然是毛球，所以必须对每个节点做硬上限。
  const sorted = links
    .filter((l) => ids.has(l.source) && ids.has(l.target) && l.source !== l.target)
    .sort(
      (a, b) =>
        b.weight - a.weight ||
        `${a.source}\u0000${a.target}`.localeCompare(`${b.source}\u0000${b.target}`),
    );
  const used = new Map<string, number>();
  for (const id of ids) used.set(id, 0);
  const kept: LayoutLinkInput[] = [];
  for (const l of sorted) {
    const s = used.get(l.source) ?? 0;
    const t = used.get(l.target) ?? 0;
    if (s >= perNode || t >= perNode) continue;
    used.set(l.source, s + 1);
    used.set(l.target, t + 1);
    kept.push(l);
  }
  return kept;
}


/** 标签共现图（纯函数，便于单测）。 */
export function buildTagGraph(
  rows: TagMemoryRow[],
  maxNodes = MAX_TAG_NODES,
): MemoryGraphData {
  const counts = new Map<string, number>();
  const samples = new Map<string, MemoryGraphSample[]>();
  for (const row of rows) {
    const tags = parseTags(row.tags);
    const sample = sampleOf(row);
    for (const tag of tags) {
      counts.set(tag, (counts.get(tag) ?? 0) + 1);
      addSample(samples, tag, sample);
    }
  }

  const candidates = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  // 小记忆库允许只出现一次的标签，否则地图会空。
  const minCount = candidates.length >= 8 ? 2 : 1;
  const kept = candidates.filter(([, n]) => n >= minCount).slice(0, maxNodes);
  const idOf = new Map(kept.map(([tag]) => [tag, `tag:${tag}`]));
  const ids = new Set(idOf.values());

  const weighted = new Map<string, LayoutLinkInput>();
  for (const row of rows) {
    const tags = parseTags(row.tags)
      .filter((t) => idOf.has(t))
      .slice(0, 10);
    for (let i = 0; i < tags.length; i++) {
      for (let j = i + 1; j < tags.length; j++) {
        const ta = tags[i];
        const tb = tags[j];
        if (!ta || !tb) continue;
        const a = idOf.get(ta)!;
        const b = idOf.get(tb)!;
        const source = a < b ? a : b;
        const target = a < b ? b : a;
        const key = `${source}\u0000${target}`;
        const prev = weighted.get(key);
        if (prev) prev.weight += 1;
        else weighted.set(key, { source, target, weight: 1 });
      }
    }
  }

  const allLinks = [...weighted.values()];
  const links = pruneLinks(allLinks, ids);
  const nodeInputs: LayoutNodeInput[] = kept.map(([tag, count]) => ({
    id: idOf.get(tag)!,
    label: tag,
    kind: "tag",
    count,
    samples: samples.get(tag) ?? [],
  }));

  const layout = layoutMemoryGraph(nodeInputs, links);
  return {
    mode: "tag",
    nodes: layout.nodes,
    links: layout.links,
    stats: {
      mode: "tag",
      memories: rows.length,
      triples: 0,
      candidates: candidates.length,
      nodes: layout.nodes.length,
      links: layout.links.length,
      droppedNodes: candidates.length - layout.nodes.length,
      droppedLinks: allLinks.length - layout.links.length,
      generatedAt: Date.now(),
    },
  };
}

/** 实体关系图（纯函数，便于单测）。 */
export function buildEntityGraph(
  rows: TripleRow[],
  maxNodes = MAX_ENTITY_NODES,
): MemoryGraphData {
  const counts = new Map<string, number>();
  const samples = new Map<string, MemoryGraphSample[]>();
  for (const row of rows) {
    const sample = sampleOf({ id: row.memoryId, content: row.content, category: row.category });
    for (const entity of [row.subject, row.object]) {
      const name = entity.trim();
      if (!name) continue;
      counts.set(name, (counts.get(name) ?? 0) + 1);
      addSample(samples, name, sample);
    }
  }

  const candidates = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
  const kept = candidates.slice(0, maxNodes);
  const idOf = new Map(kept.map(([name]) => [name, `entity:${name}`]));
  const ids = new Set(idOf.values());

  const weighted = new Map<string, LayoutLinkInput & { relations: Map<string, number> }>();
  for (const row of rows) {
    const a = idOf.get(row.subject);
    const b = idOf.get(row.object);
    if (!a || !b || a === b) continue;
    const source = a < b ? a : b;
    const target = a < b ? b : a;
    const key = `${source}\u0000${target}`;
    const prev = weighted.get(key);
    if (prev) {
      prev.weight += 1;
      prev.relations.set(row.relation, (prev.relations.get(row.relation) ?? 0) + 1);
    } else {
      weighted.set(key, {
        source,
        target,
        weight: 1,
        relations: new Map([[row.relation, 1]]),
      });
    }
  }

  const allLinks: LayoutLinkInput[] = [...weighted.values()].map((l) => {
    const relation = [...l.relations.entries()]
      .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
      .slice(0, 3)
      .map(([r]) => r)
      .join(" / ");
    return { source: l.source, target: l.target, weight: l.weight, relation };
  });
  const links = pruneLinks(allLinks, ids);
  const nodeInputs: LayoutNodeInput[] = kept.map(([name, count]) => ({
    id: idOf.get(name)!,
    label: name,
    kind: "entity",
    count,
    samples: samples.get(name) ?? [],
  }));

  const layout = layoutMemoryGraph(nodeInputs, links);
  return {
    mode: "entity",
    nodes: layout.nodes,
    links: layout.links,
    stats: {
      mode: "entity",
      memories: new Set(rows.map((r) => r.memoryId)).size,
      triples: rows.length,
      candidates: candidates.length,
      nodes: layout.nodes.length,
      links: layout.links.length,
      droppedNodes: candidates.length - layout.nodes.length,
      droppedLinks: allLinks.length - layout.links.length,
      generatedAt: Date.now(),
    },
  };
}

function emptyGraph(mode: MemoryGraphMode): MemoryGraphData {
  return {
    mode,
    nodes: [],
    links: [],
    stats: {
      mode,
      memories: 0,
      triples: 0,
      candidates: 0,
      nodes: 0,
      links: 0,
      droppedNodes: 0,
      droppedLinks: 0,
      generatedAt: Date.now(),
    },
  };
}

let cache: { key: string; at: number; data: MemoryGraphData } | null = null;
const CACHE_MS = 5_000;

/** RPC 入口：构建指定模式的图谱（带 15s 进程内缓存）。 */
export function buildMemoryGraph(
  mode: MemoryGraphMode = "tag",
  maxNodes?: number,
): MemoryGraphData {
  const safeMax =
    mode === "tag"
      ? Math.max(20, Math.min(MAX_TAG_NODES, Math.trunc(maxNodes ?? MAX_TAG_NODES)))
      : Math.max(20, Math.min(MAX_ENTITY_NODES, Math.trunc(maxNodes ?? MAX_ENTITY_NODES)));
  const key = `${mode}:${safeMax}`;
  if (cache && cache.key === key && Date.now() - cache.at < CACHE_MS) return cache.data;

  const now = Date.now();
  try {
    if (mode === "tag") {
      const rows = db
        .select({
          id: memories.id,
          content: memories.content,
          category: memories.category,
          tags: memories.tags,
        })
        .from(memories)
        .where(
          and(
            eq(memories.status, "active"),
            or(isNull(memories.validUntil), sql`${memories.validUntil} > ${now}`),
          ),
        )
        .limit(MAX_MEMORY_SCAN)
        .all();
      const graph = buildTagGraph(rows, safeMax);
      cache = { key, at: Date.now(), data: graph };
      return graph;
    }

    const rows = db
      .select({
        memoryId: memoryTriples.memoryId,
        subject: memoryTriples.subject,
        relation: memoryTriples.relation,
        object: memoryTriples.object,
        content: memories.content,
        category: memories.category,
      })
      .from(memoryTriples)
      .innerJoin(memories, eq(memoryTriples.memoryId, memories.id))
      .where(
        and(
          eq(memories.status, "active"),
          or(isNull(memories.validUntil), sql`${memories.validUntil} > ${now}`),
        ),
      )
      .limit(MAX_TRIPLE_SCAN)
      .all();
    const graph = buildEntityGraph(rows, safeMax);
    cache = { key, at: Date.now(), data: graph };
    return graph;
  } catch {
    return emptyGraph(mode);
  }
}

/** 测试用：清掉缓存。 */
export function clearMemoryGraphCache(): void {
  cache = null;
}



