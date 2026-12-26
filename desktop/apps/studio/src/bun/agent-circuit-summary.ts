/**
 * P2 IMPL-4：熔断打开后的摘要供给策略（D6=(a) 确定性结构化摘要）。
 *
 * 现状背景（阶段③已在位）：agent.ts 的 stickySummary 由 renderDeterministicTaskSummary
 * 生成、unconditional 常驻注入受保护段（摘要失败/熔断/从未成功都在场）；空串由
 * .filter(Boolean) 门控。本模块把这条「熔断打开时不调模型、用结构化摘要供给」的决策
 * 显式化为纯函数，便于单测钉住约束⑤⑥——不改熔断阈值/冷却、不改摘要逻辑本身。
 *
 * 约束⑤：本函数返回的 injectText **只供模型 prompt 消费**，不得作为任何判据/守卫输入
 *（不作完成判据、不作 doom 判据、不作熔断/成本门输入）。renderDeterministicTaskSummary
 * 的「恒非空」问题阶段③已修，此处不去查它，只防止其输出被接回判据。
 *
 * 约束⑥：结构化摘要返回空串（台账无实质内容）→ 回退到仅裁剪（trim_only），不回注空摘要。
 */

export type CircuitSummaryMode = "structured" | "trim_only";

export interface CircuitSummarySupply {
  mode: CircuitSummaryMode;
  /** 仅用于 prompt 注入的文本；空串 = 不注入（回退仅裁剪）。 */
  injectText: string;
  /** 透传熔断状态，供调用方决定是否记可观测事件；不参与文本决策。 */
  circuitOpen: boolean;
}

/**
 * 熔断打开时的摘要供给决策。
 * - structuredSummary 非空 → mode=structured，注入结构化摘要（常驻台账，与熔断开关无关）；
 * - structuredSummary 空串 → mode=trim_only，injectText=""（约束⑥：回退仅裁剪，不注空摘要）。
 *
 * circuitOpen 不改变 injectText：结构化摘要是常驻权威状态，熔断只影响「是否调模型摘要」，
 * 不影响常驻台账是否注入——这正是 D6=(a) 相对「熔断后只裁不摘要导致失忆」的改进点。
 */
export function supplyCircuitSummary(args: {
  structuredSummary: string | null | undefined;
  circuitOpen: boolean;
}): CircuitSummarySupply {
  const hasText = typeof args.structuredSummary === "string" && args.structuredSummary.trim().length > 0;
  return hasText
    ? { mode: "structured", injectText: args.structuredSummary as string, circuitOpen: args.circuitOpen }
    : { mode: "trim_only", injectText: "", circuitOpen: args.circuitOpen };
}
