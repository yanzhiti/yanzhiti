import { eq } from "drizzle-orm";
import { registerOrgCopyCleanup } from "./memory";
import { deviceDb, db } from "./db";
import { orgSharedMemories } from "./db/device-schema";
import { memories } from "./db/schema";
import { buildBm25Index, bm25Rank } from "./text-search";
import { logEvent } from "./app-log";
import { assertOrgAccess, filterVisible, resolveViewerAccountId } from "./org-access";

/**
 * 安全解析 tags 字段：tags 由写入方 JSON.stringify，正常是合法 JSON，但数据库
 * 可能因历史迁移 / 并发写入 / 手动改库出现脏数据。这里解析失败回退空数组，避免
 * 一行脏数据让整个 BM25 索引构建（含其它全部可见记录）抛 SyntaxError、功能整体不可用。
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

// 组织共享副本是「内容复制」而非引用视图：主记忆被遗忘时必须同步删除副本，
// 否则用户明确要求忘掉的内容仍能被组织内其他成员检索到。注册到 memory.ts 的统一删除入口。
registerOrgCopyCleanup((memoryId: number) => {
  deviceDb.delete(orgSharedMemories).where(eq(orgSharedMemories.sourceMemoryId, memoryId)).run();
});

export interface ShareMemoryToOrgRequest {
  memoryId: number;
  orgScope: "public" | "department" | "project";
  orgId: string;
  departmentId?: string;
  projectId?: string;
}

export interface ShareMemoryToOrgResult {
  ok: boolean;
  error?: string;
}

export function shareMemoryToOrg(req: ShareMemoryToOrgRequest): ShareMemoryToOrgResult {
  const accountId = resolveViewerAccountId();
  const access = assertOrgAccess({
    orgId: req.orgId,
    action: "org:write",
    scope: req.orgScope,
    departmentId: req.departmentId,
    projectId: req.projectId,
    accountId,
  });
  if (!access.ok) return { ok: false, error: access.error };

  const memory = db.select().from(memories).where(eq(memories.id, req.memoryId)).get();
  if (!memory) return { ok: false, error: `记忆 #${req.memoryId} 不存在` };

  try {
    db.update(memories)
      .set({
        sharedToOrg: 1,
        orgScope: req.orgScope,
        orgId: req.orgId,
        departmentId: req.departmentId ?? "",
        projectId: req.projectId ?? "",
        sharedBy: accountId,
      })
      .where(eq(memories.id, req.memoryId))
      .run();

    // 同一条记忆只保留一份组织副本：重新共享（比如从 public 收窄成 department）时
    // 先清掉旧副本，否则旧副本还带着旧可见范围继续对外可见，等于收窄没生效，
    // 检索里也会出现两条一模一样的内容。
    deviceDb
      .delete(orgSharedMemories)
      .where(eq(orgSharedMemories.sourceMemoryId, req.memoryId))
      .run();

    deviceDb
      .insert(orgSharedMemories)
      .values({
        sourceMemoryId: req.memoryId,
        content: memory.content,
        category: memory.category,
        tags: memory.tags,
        orgScope: req.orgScope,
        orgId: req.orgId,
        departmentId: req.departmentId ?? "",
        projectId: req.projectId ?? "",
        sharedBy: accountId,
        contentHash: memory.contentHash,
        embedding: memory.embedding,
      })
      .run();
  } catch (e) {
    logEvent({
      level: "error",
      source: "memory",
      event: "org_memory_share_failed",
      message: `组织记忆共享失败：${e instanceof Error ? e.message : String(e)}`,
      detail: { memoryId: req.memoryId, error: String(e) },
    });
    return { ok: false, error: String(e) };
  }

  return { ok: true };
}

export interface RecallSharedMemoryRequest {
  query: string;
  orgId: string;
  departmentId?: string;
  projectId?: string;
  /** 兼容字段，已被忽略：身份只取本机 session，不接受前端传入。 */
  viewerAccountId?: string;
  limit?: number;
}

export interface SharedMemoryHit {
  id: number;
  content: string;
  category: string;
  tags: string[];
  orgScope: string;
  sharedBy: string;
  score: number;
}

export function recallSharedMemory(req: RecallSharedMemoryRequest): SharedMemoryHit[] {
  const limit = Math.min(req.limit ?? 8, 20);
  const rows = deviceDb
    .select()
    .from(orgSharedMemories)
    .where(eq(orgSharedMemories.orgId, req.orgId))
    .all();

  // 身份一律取本机 session，不信任前端传来的 viewerAccountId（可伪造）。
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
    .map((r): SharedMemoryHit | null => {
      const row = byId.get(r.id);
      if (!row) return null;
      return {
        id: row.id,
        content: row.content,
        category: row.category,
        tags: safeParseTags(row.tags),
        orgScope: row.orgScope,
        sharedBy: row.sharedBy,
        score: r.score,
      };
    })
    .filter((h): h is SharedMemoryHit => h !== null);
}
