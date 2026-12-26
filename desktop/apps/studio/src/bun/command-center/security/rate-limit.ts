/**
 * CommandCenter: 令牌桶限流。
 *
 * 体积上限（/rpc 1MB、WS 帧 256KB）挡的是"一次很大"，挡不住"很多次很小"：
 * 一个持有效成员令牌的客户端可以把宿主机的 RPC 队列和 SQLite 写满，
 * 也可以拿高频信令帧把广播放大成 N 倍。这里按调用方身份做速率限制。
 *
 * 两个桶的上限刻意不同：
 * - RPC：人操作触发的调用，120 次突发 / 12 次每秒足够；
 * - WS：鼠标移动是逐帧发的，按 60fps 也只到 60/s，给到 800 突发 / 400 每秒
 *   （4 倍余量），只拦真正的洪泛。
 */

export type RateLimitPolicy = {
  /** 桶容量（允许的突发次数）。 */
  capacity: number;
  /** 每秒补充的令牌数。 */
  refillPerSecond: number;
};

type Bucket = { tokens: number; last: number };

/** 空闲超过这个时长的桶直接丢掉，避免被大量一次性 key 撑大内存。 */
const IDLE_DROP_MS = 10 * 60 * 1000;
const MAX_BUCKETS = 4096;

export class RateLimiter {
  private buckets = new Map<string, Bucket>();
  private policy: RateLimitPolicy;

  constructor(policy: RateLimitPolicy) {
    this.policy = { ...policy };
  }

  /** 测试与热更新用：换策略同时清空已有桶（旧令牌数按新容量没有意义）。 */
  configure(policy: RateLimitPolicy): void {
    this.policy = { ...policy };
    this.buckets.clear();
  }

  getPolicy(): RateLimitPolicy {
    return { ...this.policy };
  }

  /**
   * 取一个令牌。返回 ok=false 时 retryAfterMs 是"最早可以再试"的等待时间，
   * 供 HTTP 回 Retry-After / WS 断线原因使用。
   */
  take(key: string, now = Date.now()): { ok: boolean; retryAfterMs: number; remaining: number } {
    const { capacity, refillPerSecond } = this.policy;
    if (capacity <= 0 || refillPerSecond <= 0) {
      // 策略关掉限流时一律放行（配置错误不该变成"谁都调不通"）。
      return { ok: true, retryAfterMs: 0, remaining: capacity };
    }
    this.sweep(now);
    const bucket = this.buckets.get(key) ?? { tokens: capacity, last: now };
    const elapsed = Math.max(0, now - bucket.last);
    bucket.tokens = Math.min(capacity, bucket.tokens + (elapsed * refillPerSecond) / 1000);
    bucket.last = now;

    if (bucket.tokens >= 1) {
      bucket.tokens -= 1;
      this.buckets.set(key, bucket);
      return { ok: true, retryAfterMs: 0, remaining: Math.floor(bucket.tokens) };
    }
    this.buckets.set(key, bucket);
    const needed = 1 - bucket.tokens;
    return {
      ok: false,
      retryAfterMs: Math.ceil((needed * 1000) / refillPerSecond),
      remaining: 0,
    };
  }

  reset(): void {
    this.buckets.clear();
  }

  /** 当前跟踪的 key 数量（测试断言内存不失控用）。 */
  size(): number {
    return this.buckets.size;
  }

  private sweep(now: number): void {
    if (this.buckets.size < MAX_BUCKETS) {
      // 常态下不遍历：只在超过阈值时清扫一轮。
      if (this.buckets.size < 64) return;
      for (const [key, bucket] of this.buckets) {
        if (now - bucket.last > IDLE_DROP_MS) this.buckets.delete(key);
      }
      return;
    }
    for (const [key, bucket] of this.buckets) {
      if (now - bucket.last > IDLE_DROP_MS) this.buckets.delete(key);
    }
  }
}

/** 默认策略：RPC 与信令帧各一套（见文件头）。 */
export const DEFAULT_RPC_RATE_LIMIT: RateLimitPolicy = { capacity: 120, refillPerSecond: 12 };
export const DEFAULT_WS_RATE_LIMIT: RateLimitPolicy = { capacity: 800, refillPerSecond: 400 };
