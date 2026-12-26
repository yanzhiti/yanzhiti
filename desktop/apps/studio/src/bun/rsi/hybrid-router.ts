/**
 * 混合路由：按估算 token 数在规则/轻/重模型间选择；重模型成败可观测（no_raise）。
 */
import type { ModelTier } from "./types";

/** <= 50 token 走规则，> 200 token 走重模型，中间走轻模型。 */
const RULE_MAX = 50;
const HEAVY_MIN = 200;

export class HybridRouter {
  private heavyFailures = 0;
  private heavySuccesses = 0;

  decide(task: string): ModelTier {
    const text = typeof task === "string" ? task : "";
    const tokens = this.estimate(text);
    if (tokens <= RULE_MAX) return "rule";
    if (tokens > HEAVY_MIN) return "heavy";
    return "light";
  }

  reportHeavyFailure(): void {
    this.heavyFailures += 1;
  }

  reportHeavySuccess(): void {
    this.heavySuccesses += 1;
  }

  summary(): Record<string, number> {
    const calls = this.heavyFailures + this.heavySuccesses;
    return {
      heavyFailures: this.heavyFailures,
      heavySuccesses: this.heavySuccesses,
      heavyCalls: calls,
      successRate: calls === 0 ? 0 : this.heavySuccesses / calls,
    };
  }

  /** CJK 按字计、其余按空白切分，粗略但稳定，不依赖外部 tokenizer。 */
  private estimate(text: string): number {
    const cjk = text.match(/[\u3400-\u9fff]/g)?.length ?? 0;
    const rest = text.replace(/[\u3400-\u9fff]/g, " ").trim();
    const words = rest ? rest.split(/\s+/).length : 0;
    return cjk + words;
  }
}

/** 重模型不可用时的本地兜底层级。 */
export function fallbackLocal(): 'local' {
  return 'local';
}
