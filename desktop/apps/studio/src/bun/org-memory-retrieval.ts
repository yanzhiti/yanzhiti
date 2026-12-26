import { eq } from "drizzle-orm";
import { deviceDb } from "./db";
import { orgSharedMemories } from "./db/device-schema";
import { buildBm25Index, bm25Rank } from "./text-search";
import { filterVisible, resolveViewerAccountId } from "./org-access";

/**
 * 安全解析 tags 字段：tags 由写入方 JSON.stringify，正常合法，但数据库可能因
 * 历史迁移 / 并发写入出现脏数据。解析失败回退空数组，避免一行脏数据让整个
 * BM25 索引构建（含其它全部可见记录）抛 SyntaxError、功能整体不可用。
 */
function safeParseTags(raw: string | null | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

export interface QueryOrgMemoryRequest {
  query?: string;
  orgId: string;
  departmentId?: string;
  projectId?: string;
  /** 兼容字段，已被忽略：身份只取本机 session，不接受前端传入。 */
  viewerAccountId?: string;
  timeRangeDays?: number;
  limit?: number;
}

export interface OrgMemoryEntry {
  id: number;
  content: string;
  category: string;
  tags: string[];
  orgScope: string;
  sharedBy: string;
  createdAt: number;
  score?: number;
}

export function queryOrgMemory(req: QueryOrgMemoryRequest): OrgMemoryEntry[] {
  const limit = Math.min(req.limit ?? 20, 100);
  const cutoff = req.timeRangeDays ? Date.now() - req.timeRangeDays * 86_400_000 : 0;

  let rows = deviceDb
    .select()
    .from(orgSharedMemories)
    .where(eq(orgSharedMemories.orgId, req.orgId))
    .all();

  if (cutoff > 0) {
    rows = rows.filter((r) => (r.createdAt ?? 0) >= cutoff);
  }

  const visible = filterVisible(
    rows,
    {
      orgId: req.orgId,
      departmentId: req.departmentId,
      projectId: req.projectId,
      accountId: resolveViewerAccountId(),
    },
    (r) => r.orgScope as "public" | "department" | "project" | "private",
    (r) => r.sharedBy,
    (r) => ({ departmentId: r.departmentId, projectId: r.projectId }),
  );

  if (visible.length === 0) return [];

  if (req.query) {
    const index = buildBm25Index(
      visible.map((r) => ({
      id: r.id,
      text: r.content,
      tags: safeParseTags(r.tags),
    })),
    );
    const ranked = bm25Rank(index, req.query, limit);
    const byId = new Map(visible.map((r) => [r.id, r]));
    return ranked
      .map((r): OrgMemoryEntry | null => {
        const row = byId.get(r.id);
        if (!row) return null;
        return {
          id: row.id,
          content: row.content,
          category: row.category,
          tags: safeParseTags(row.tags),
          orgScope: row.orgScope,
          sharedBy: row.sharedBy,
          createdAt: row.createdAt ?? 0,
          score: r.score,
        };
      })
      .filter((h): h is OrgMemoryEntry => h !== null);
  }

  return visible
    .sort((a, b) => (b.createdAt ?? 0) - (a.createdAt ?? 0))
    .slice(0, limit)
    .map((r) => ({
      id: r.id,
      content: r.content,
      category: r.category,
      tags: safeParseTags(r.tags),
      orgScope: r.orgScope,
      sharedBy: r.sharedBy,
      createdAt: r.createdAt ?? 0,
    }));
}
