import { getSetting } from "./db/settings";

/**
 * 本地推理「免超时」统一策略。
 *
 * 出发点（用户明确诉求）：本地模型跑在自己机器上，不存在云端按量计费的浪费；
 * 机器闲着反而亏，所以本地模式下所有「因为模型推理慢而被砍掉」的超时都该关。
 *
 * 边界（很重要，别扩大）：
 * - 覆盖：主回答流空闲、摘要、自进化、记忆图谱抽取、KB 三元组 / 答案校验、
 *   命令风险判定、完成度比较 —— 这些都是本地模型推理耗时，慢是正常的。
 * - 不覆盖：bash / git / hook / MCP / 网络请求 / ASR / TTS / 路由快速降级。
 *   它们不消耗推理预算，超时是防挂死机制；关掉只会让卡死的子系统永久占着资源。
 *
 * 实现细节：JS 的 setTimeout / AbortSignal.timeout 不接受 Infinity，且 > 2^31-1 ms
 * 会被当成 1ms 立刻触发，所以「不超时」用一个 6 小时的安全哨兵表示（远小于 2^31-1）。
 * 主回答流做得更彻底：开关开启时根本不 arm timer，是真正的无限等待。
 */
export const UNLIMITED_INFERENCE_TIMEOUT_MS = 6 * 60 * 60 * 1000;

/** 纯函数：给定开关决定最终超时值。便于单测，不依赖 DB。 */
export function resolveInferenceTimeoutMs(baseMs: number, noTimeout: boolean): number {
  return noTimeout ? UNLIMITED_INFERENCE_TIMEOUT_MS : baseMs;
}

/** 是否启用本地免超时（SERVER_MODE=local 且 AGENT_LOCAL_NO_TIMEOUT≠0）。DB 异常时安全降级。 */
export function localNoTimeoutEnabled(): boolean {
  try {
    return getSetting("SERVER_MODE") === "local" && getSetting("AGENT_LOCAL_NO_TIMEOUT") !== "0";
  } catch {
    return false;
  }
}

/** 把任意 detector 算出的超时按策略放大；供各推理子系统统一调用。 */
export function inferenceTimeoutMs(baseMs: number): number {
  return resolveInferenceTimeoutMs(baseMs, localNoTimeoutEnabled());
}
