/**
 * Agent 持久化状态（跨重启保留的键值对存储）。
 *
 * 做什么：把模块级变量（如 lowConfidenceStreak、lastFallbackAt）持久化到 DB，
 * 避免进程重启后丢失关键状态。
 *
 * 设计原则：
 * 1. **no_raise**：读写失败不抛异常，返回默认值（与 agent 其他观测层一致）。
 * 2. **JSON 序列化**：value 存 JSON 字符串，支持任意可序列化类型。
 * 3. **惰性加载**：首次读取时从 DB 加载，后续写操作同步更新 DB。
 * 4. **内存缓存**：读过的值缓存在内存中，避免每次都查库。
 */
import { eq } from "drizzle-orm";

import { db } from "./db";
import { agentPersistentState } from "./db/schema";
import { logEvent } from "./app-log";

// ── 内存缓存 ──────────────────────────────────────────────────────

const cache = new Map<string, unknown>();

// ── 核心函数 ──────────────────────────────────────────────────────

/**
 * 读取持久化状态。
 *
 * 优先从内存缓存读取，缓存未命中则查库。
 * 查库失败或键不存在时返回 defaultValue。
 */
export function getPersistentState<T>(key: string, defaultValue: T): T {
  // 1. 内存缓存
  if (cache.has(key)) {
    // 返回深拷贝，防止调用方意外修改缓存中的对象（如对返回数组执行 splice）。
    return structuredClone(cache.get(key) as T);
  }

  // 2. 查库
  try {
    const row = db
      .select({ value: agentPersistentState.value })
      .from(agentPersistentState)
      .where(eq(agentPersistentState.key, key))
      .get();
    if (row) {
      const parsed = JSON.parse(row.value) as T;
      cache.set(key, parsed);
      // 返回深拷贝，与缓存命中路径保持一致。
      return structuredClone(parsed);
    }
  } catch {
    // 查库失败，返回默认值
  }

  // 3. 键不存在，返回默认值并缓存
  // 深拷贝 defaultValue，防止外部引用与缓存共享同一对象。
  const cloned = structuredClone(defaultValue);
  cache.set(key, cloned);
  return cloned;
}

/**
 * 写入持久化状态。
 *
 * 同时更新内存缓存和 DB（INSERT OR REPLACE）。
 * 写入失败只记日志，不抛异常。
 */
export function setPersistentState<T>(key: string, value: T): void {
  // 深拷贝后缓存，防止调用方后续修改 value 时意外污染缓存。
  cache.set(key, structuredClone(value));
  try {
    const json = JSON.stringify(value);
    // 使用 insert + onConflictDoUpdate 实现 upsert
    const existing = db
      .select({ id: agentPersistentState.id })
      .from(agentPersistentState)
      .where(eq(agentPersistentState.key, key))
      .get();
    if (existing) {
      db.update(agentPersistentState)
        .set({ value: json, updatedAt: Date.now() })
        .where(eq(agentPersistentState.key, key))
        .run();
    } else {
      db.insert(agentPersistentState).values({ key, value: json, updatedAt: Date.now() }).run();
    }
  } catch (error) {
    const msg = error instanceof Error ? error.message : String(error);
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.persistent_state_write_failed",
      message: `持久化状态写入失败：${key} — ${msg}`,
    });
  }
}

/**
 * 删除持久化状态。
 *
 * 同时清除内存缓存和 DB 记录。
 */
export function deletePersistentState(key: string): void {
  cache.delete(key);
  try {
    db.delete(agentPersistentState).where(eq(agentPersistentState.key, key)).run();
  } catch {
    // 删除失败不影响运行
  }
}

/**
 * 列出所有持久化状态键值对（调试用）。
 */
export function listPersistentState(): Array<{
  key: string;
  value: string;
  updatedAt: number | null;
}> {
  try {
    return db
      .select({
        key: agentPersistentState.key,
        value: agentPersistentState.value,
        updatedAt: agentPersistentState.updatedAt,
      })
      .from(agentPersistentState)
      .all();
  } catch {
    return [];
  }
}
