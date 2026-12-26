/**
 * K2（第六批）：被裁剪工具的恢复提示与连续调用引导（纯逻辑，可单测）。
 * 背景（Z1/Z2）：超窗裁剪把非核心工具定义整个移除，模型调用即 "Tool X not found"，
 * 且不区分"永久没有"与"本轮暂裁"，还白耗 200 上限。本模块提供：
 * - 被裁工具调用时的中文恢复提示（"因上下文裁剪暂不可用，下一轮恢复"）；
 * - 连续 3 次调用同一被裁工具仍不可用时，注入换路径引导；
 * - 轮次 reset（对应"下一轮恢复"语义）。
 * 面向用户的文案一律中文（项目约定）。
 */
export const TRIMMED_TOOL_PROMPT =
  "该工具因上下文裁剪暂不可用，会在下一轮恢复；本轮请改用其它可用工具继续。";
export const TRIMMED_TOOL_NUDGE =
  "你已连续 3 次调用这个因裁剪暂不可用的工具，它本轮不会恢复。请换一条路径：用当前可用工具，或用 ask_user 说明卡点。";

export type TrimmedCallResult = { text: string; nudge: boolean; count: number };

export class TrimmedToolTracker {
  private counts = new Map<string, number>();
  private static readonly NUDGE_AFTER = 3;

  /** 记录一次对被裁工具的调用，返回应回给模型的提示。 */
  onCall(toolName: string): TrimmedCallResult {
    const count = (this.counts.get(toolName) ?? 0) + 1;
    this.counts.set(toolName, count);
    if (count >= TrimmedToolTracker.NUDGE_AFTER) {
      return { text: TRIMMED_TOOL_NUDGE, nudge: true, count };
    }
    return { text: TRIMMED_TOOL_PROMPT, nudge: false, count };
  }

  /** 下一轮开始时清空：被裁工具在新一轮从全量快照恢复，计数不再累计。 */
  reset(): void {
    this.counts.clear();
  }

  countOf(toolName: string): number {
    return this.counts.get(toolName) ?? 0;
  }
}
