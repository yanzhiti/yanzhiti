/**
 * 成本追踪：累计 token 与成功/失败次数（no_raise）。
 */
export class CostTracker {
  private calls = 0;
  private ok = 0;
  private failed = 0;
  private tokens = 0;
  private okTokens = 0;
  private failedTokens = 0;

  record(tokens: number, ok: boolean): void {
    const value = typeof tokens === "number" && Number.isFinite(tokens) && tokens > 0
      ? Math.floor(tokens)
      : 0;
    this.calls += 1;
    this.tokens += value;
    if (ok === true) {
      this.ok += 1;
      this.okTokens += value;
    } else {
      this.failed += 1;
      this.failedTokens += value;
    }
  }

  summary(): Record<string, number> {
    return {
      calls: this.calls,
      ok: this.ok,
      failed: this.failed,
      tokens: this.tokens,
      okTokens: this.okTokens,
      failedTokens: this.failedTokens,
      successRate: this.calls ? this.ok / this.calls : 0,
      avgTokens: this.calls ? this.tokens / this.calls : 0,
    };
  }
}
