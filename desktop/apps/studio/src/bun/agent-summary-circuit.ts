/**
 * 摘要压缩熔断（对齐 CodeArts agentkernel auto_compact 的 consecutive_failures ≥ 3 熔断）。
 *
 * 为什么需要：摘要是"锦上添花"（失败退回确定性裁剪），但失败本身**不是免费的** ——
 * 每次失败意味着已经烧掉一次模型调用（有的还带着 30k+ tokens 的输入），且失败往往
 * 是持续性的（模型把 maxTokens 整个烧在 reasoning 上 / 服务过载 / 上下文超模型自身上限），
 * 连着失败几次还继续试，就是把预算反复倒进同一个坑。2026-11-16 的 app.log 里就有
 * 连续 8 次 `compact.summary_failed` 的现场。
 *
 * 规则（fail-closed 方向是"少花钱"，不会造成信息丢失 —— 摘要不成功本来就走裁剪）：
 * - 连续失败 ≥ 3 次 → 熔断打开，本会话暂停摘要尝试，只走确定性裁剪；
 * - 摘要成功一次 → 计数清零、熔断复位；
 * - 打开/复位都只记一次事件，避免每轮刷屏。
 *
 * **半开探针（修复"永久死锁"）**：早期实现里熔断打开 = `!summaryCircuitOpen()` 永远为 false，
 * 摘要再也不会被尝试 → 永远不可能成功 → "成功一次即复位"是死代码。弱模型一次抖动
 * （连续 3 次空摘要）就让整段会话永久失去摘要能力、退化成裸裁剪 → 模型失忆 → doom-loop。
 * 现在熔断打开后按冷却窗口做**半开探针**：每攒够 `COOLDOWN_PROBE_EVERY` 次失败允许再试一次，
 * 成功即复位、失败继续熔断。既保住"别把预算倒进坑"的初衷，又给模型留恢复通道。
 */
/** 连续失败多少次后熔断（对齐 agentkernel 的 3 次阈值）。 */
export const SUMMARY_CIRCUIT_THRESHOLD = 3;
/**
 * 熔断打开后，每累计这么多次新失败允许做一次半开探针（试探一次模型摘要）。
 * 3 = 探针失败后再等 3 次压缩才探下一次，避免每次都烧一次摘要调用。
 */
export const SUMMARY_CIRCUIT_COOLDOWN = 3;

export type SummaryCircuitHost = {
  /** 连续摘要失败次数（会话级，成功清零）。 */
  summaryFailCount?: number;
};

/** 当前熔断状态：open = 暂停摘要尝试（半开探针除外）。 */
export function summaryCircuitOpen(host: SummaryCircuitHost): boolean {
  return (host.summaryFailCount ?? 0) >= SUMMARY_CIRCUIT_THRESHOLD;
}

/**
 * 熔断打开时，本轮是否允许一次半开探针（试着再调一次模型摘要）。
 *
 * 规则：只有在 `summaryFailCount` 刚好落在"阈值 + N×冷却"上才放行一次，
 * 这样探针之间隔着冷却窗口，不会每轮都试。例（阈值=3、冷却=3）：
 * failCount 3(熔断开了，本轮刚打开，不试) → 4 → 5 → 6(试一次) → 7 → 8 → 9(试一次)…
 * 探针成功后计数据清零、熔断关闭，回到正常路径。
 */
export function summaryCircuitHalfOpenProbe(host: SummaryCircuitHost): boolean {
  const count = host.summaryFailCount ?? 0;
  if (count < SUMMARY_CIRCUIT_THRESHOLD) return false;
  const sinceOpen = count - SUMMARY_CIRCUIT_THRESHOLD;
  return sinceOpen >= SUMMARY_CIRCUIT_COOLDOWN && sinceOpen % SUMMARY_CIRCUIT_COOLDOWN === 0;
}

/** 摘要成功：计数清零。返回 true 表示这次成功把**已打开的熔断**复位了（调用方据此记一次事件）。 */
export function recordSummarySuccess(host: SummaryCircuitHost): boolean {
  const wasOpen = summaryCircuitOpen(host);
  host.summaryFailCount = 0;
  return wasOpen;
}

/**
 * 摘要失败：计数 +1。返回 `"just_opened"` 表示这次失败恰好把熔断打开
 * （调用方据此记一次事件），`"counting"` 表示还在累计，`"already_open"` 表示熔断早已打开。
 */
export function recordSummaryFailure(
  host: SummaryCircuitHost,
): "just_opened" | "counting" | "already_open" {
  const next = (host.summaryFailCount ?? 0) + 1;
  host.summaryFailCount = next;
  if (next === SUMMARY_CIRCUIT_THRESHOLD) return "just_opened";
  return next > SUMMARY_CIRCUIT_THRESHOLD ? "already_open" : "counting";
}
