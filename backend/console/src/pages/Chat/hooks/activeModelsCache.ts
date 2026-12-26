/**
 * OPT-A1: 活跃模型校验结果缓存
 *
 * 规范来源：INSIGHT_100_ROUNDS_SPEC.md §4.1 OPT-A1
 *
 * 行为契约：
 * - 按 agentId 缓存 providerApi.getActiveModels 的结果
 * - TTL 30s，过期后缓存未命中
 * - 仅缓存有效模型（active_llm.provider_id 与 model 均非空）
 * - 错误或失效时通过 invalidateActiveModelsCache 清除
 *
 * 设计要点：模块级 Map，跨 customFetch 调用复用；key 为 agentId 实现
 * Agent 切换时的天然隔离，无需显式失效。
 */

/** 活跃模型响应的宽松类型（仅约束缓存用到的字段）。 */
export interface ActiveModelsResponse {
  active_llm?: {
    provider_id?: string;
    model?: string;
  };
}

interface CacheEntry {
  data: ActiveModelsResponse;
  /** 过期时间戳（Date.now() 毫秒）。 */
  expiry: number;
}

/** 缓存 TTL（毫秒）。规范要求 30s。 */
export const ACTIVE_MODELS_CACHE_TTL_MS = 30_000;

const cache = new Map<string, CacheEntry>();

/**
 * 读取缓存。未命中或已过期返回 null（并清理过期项）。
 */
export function getCachedActiveModels(agentId: string): ActiveModelsResponse | null {
  const entry = cache.get(agentId);
  if (entry === undefined) {
    return null;
  }
  if (Date.now() > entry.expiry) {
    cache.delete(agentId);
    return null;
  }
  return entry.data;
}

/**
 * 写入缓存。仅对有效模型调用此函数。
 */
export function setActiveModelsCache(
  agentId: string,
  data: ActiveModelsResponse,
): void {
  cache.set(agentId, {
    data,
    expiry: Date.now() + ACTIVE_MODELS_CACHE_TTL_MS,
  });
}

/**
 * 失效缓存。传入 agentId 失效指定项；不传则清空全部。
 */
export function invalidateActiveModelsCache(agentId?: string): void {
  if (agentId === undefined) {
    cache.clear();
  } else {
    cache.delete(agentId);
  }
}
