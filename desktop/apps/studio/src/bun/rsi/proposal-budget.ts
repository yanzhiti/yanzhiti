/**
 * 提案预算：按 token 计费，超额拒绝（no_raise）。
 * 默认上限取 rsiConfig().budgets.tokensPerCycle。
 */
import { rsiConfig } from "./config";

export class ProposalBudget {
  private readonly limit: number;
  private spent = 0;

  constructor(limit?: number) {
    const fallback = rsiConfig().budgets?.tokensPerCycle ?? 0;
    const requested = typeof limit === "number" && Number.isFinite(limit) && limit >= 0
      ? limit
      : fallback;
    this.limit = Number.isFinite(requested) && requested > 0 ? Math.floor(requested) : 0;
  }

  canSpend(cost: number): boolean {
    const value = this.clean(cost);
    return value >= 0 && this.spent + value <= this.limit;
  }

  spend(cost: number): void {
    const value = this.clean(cost);
    if (value <= 0 || !this.canSpend(value)) return;
    this.spent += value;
  }

  reset(): void {
    this.spent = 0;
  }

  summary(): Record<string, number> {
    return {
      limit: this.limit,
      spent: this.spent,
      remaining: Math.max(0, this.limit - this.spent),
    };
  }

  private clean(cost: number): number {
    return typeof cost === "number" && Number.isFinite(cost) && cost > 0
      ? Math.floor(cost)
      : 0;
  }
}
