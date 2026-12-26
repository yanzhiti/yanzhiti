/**
 * 模型池：成功率健康度 + 失败冷却（no_raise）。
 * 冷却参数优先读 rsiConfig() 上的 model_pool_cooldown_ms / model_pool_max_failures。
 */
import { rsiConfig } from "./config";

interface ModelState {
  ok: number;
  failures: number;
  cooldownUntil: number;
}

function poolParams(): { cooldownMs: number; maxFailures: number } {
  const raw: unknown = rsiConfig();
  let cooldownMs = 60_000;
  let maxFailures = 3;
  if (raw && typeof raw === "object" && !Array.isArray(raw)) {
    const cfg = raw as Record<string, unknown>;
    const cd = cfg["model_pool_cooldown_ms"];
    const mf = cfg["model_pool_max_failures"];
    if (typeof cd === "number" && Number.isFinite(cd) && cd >= 0) cooldownMs = cd;
    if (typeof mf === "number" && Number.isFinite(mf) && mf > 0) maxFailures = Math.floor(mf);
  }
  return { cooldownMs, maxFailures };
}

export class ModelPool {
  private readonly models = new Map<string, ModelState>();

  register(id: string): void {
    if (typeof id !== "string" || !id) return;
    if (!this.models.has(id)) this.models.set(id, { ok: 0, failures: 0, cooldownUntil: 0 });
  }

  reportOk(id: string): void {
    if (typeof id !== "string" || !id) return;
    const cur = this.models.get(id) ?? { ok: 0, failures: 0, cooldownUntil: 0 };
    this.models.set(id, { ok: cur.ok + 1, failures: 0, cooldownUntil: 0 });
  }

  reportFailure(id: string): void {
    if (typeof id !== "string" || !id) return;
    const { cooldownMs, maxFailures } = poolParams();
    const cur = this.models.get(id) ?? { ok: 0, failures: 0, cooldownUntil: 0 };
    const failures = cur.failures + 1;
    const cooling = failures >= maxFailures;
    this.models.set(id, {
      ok: cur.ok,
      failures: cooling ? 0 : failures,
      cooldownUntil: cooling ? Date.now() + cooldownMs : 0,
    });
  }

  /** 0..1 健康度；未注册或冷却中为 0，Laplace 平滑避免单点定性。 */
  health(id: string): number {
    if (typeof id !== "string" || !id) return 0;
    const cur = this.models.get(id);
    if (!cur) return 0;
    if (cur.cooldownUntil > Date.now()) return 0;
    return (cur.ok + 1) / (cur.ok + cur.failures + 2);
  }

  summary(): Record<string, number> {
    const now = Date.now();
    let healthy = 0;
    let cooling = 0;
    let ok = 0;
    let failures = 0;
    for (const state of this.models.values()) {
      ok += state.ok;
      failures += state.failures;
      if (state.cooldownUntil > now) cooling += 1;
      else healthy += 1;
    }
    return { total: this.models.size, healthy, cooling, ok, failures };
  }
}
