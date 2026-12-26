/**
 * 弱点冷却：同一弱点在窗口内不再重复提案（no_raise）。
 */
const DEFAULT_COOLDOWN_MS = 120_000;

export class WeaknessCooldown {
  private readonly until = new Map<string, number>();
  private total = 0;

  cooldown(key: string): void {
    if (typeof key !== "string" || !key) return;
    this.until.set(key, Date.now() + DEFAULT_COOLDOWN_MS);
    this.total += 1;
  }

  isCooling(key: string): boolean {
    if (typeof key !== "string" || !key) return false;
    const end = this.until.get(key);
    if (end === undefined) return false;
    if (Date.now() >= end) {
      this.until.delete(key);
      return false;
    }
    return true;
  }

  summary(): Record<string, number> {
    const now = Date.now();
    let active = 0;
    for (const end of this.until.values()) if (end > now) active += 1;
    return {
      active,
      expired: Math.max(0, this.until.size - active),
      total: this.total,
    };
  }
}
