/**
 * 饱和检测：连续 N 个样本速度 <= 1.0 视为饱和（no_raise）。
 */
const LIMIT = 1.0;
const WINDOW = 3;

export class SaturationDetector {
  private readonly speeds: number[] = [];
  private saturated = false;

  record(speed: number): void {
    const value = typeof speed === "number" && Number.isFinite(speed) ? speed : 0;
    this.speeds.push(value);
    if (this.speeds.length > WINDOW) this.speeds.shift();
    this.saturated = this.speeds.length >= WINDOW && this.speeds.every((v) => v <= LIMIT);
  }

  isSaturated(): boolean {
    return this.saturated;
  }

  summary(): Record<string, number> {
    const total = this.speeds.reduce((sum, v) => sum + v, 0);
    let streak = 0;
    for (let i = this.speeds.length - 1; i >= 0; i -= 1) {
      const value = this.speeds[i];
      if (value === undefined || value > LIMIT) break;
      streak += 1;
    }
    return {
      samples: this.speeds.length,
      avg: this.speeds.length ? total / this.speeds.length : 0,
      streak,
      saturated: this.saturated ? 1 : 0,
    };
  }
}
