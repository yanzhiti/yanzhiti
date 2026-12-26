/**
 * 内在动机：预测误差 + 信息增益驱动的好奇心奖励（no_raise）。
 */
export class IntrinsicMotivation {
  private readonly rewards: number[] = [];
  private lastReward = 0;
  private explore = false;

  /** 归一化奖励 0..1；奖励偏低说明预测不足，触发探索。 */
  reward(predictionError: number, informationGain: number): number {
    const error = this.safe(predictionError);
    const gain = this.safe(informationGain);
    const value = Math.min(1, 0.6 * this.squash(error) + 0.4 * this.squash(gain));
    this.lastReward = value;
    this.rewards.push(value);
    if (this.rewards.length > 50) this.rewards.shift();
    this.explore = value < 0.3;
    return value;
  }

  shouldExplore(): boolean {
    return this.explore;
  }

  summary(): Record<string, number> {
    const total = this.rewards.reduce((sum, v) => sum + v, 0);
    return {
      steps: this.rewards.length,
      last: this.lastReward,
      avg: this.rewards.length ? total / this.rewards.length : 0,
      explore: this.explore ? 1 : 0,
    };
  }

  private safe(value: number): number {
    return typeof value === "number" && Number.isFinite(value) ? Math.max(0, value) : 0;
  }

  private squash(value: number): number {
    return value / (1 + value);
  }
}
