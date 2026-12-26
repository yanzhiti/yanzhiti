/**
 * 元学习回路：按上下文关键词 + 历史轮转确定性推荐策略，轨迹落 JSONL（no_raise）。
 */
import { JsonlStore } from "./store";
import { nowIso, uid } from "./util";

const STRATEGIES = [
  "exploit_best", "explore_alternative", "conservative_patch",
  "aggressive_refactor", "seek_feedback", "defer_decision",
] as const;

interface Step {
  action: string;
  adopted: boolean;
  score: number;
}

const trajectory = new JsonlStore<Record<string, unknown>>("rsi-meta.jsonl");

export class MetaLearningLoop {
  private history: Step[] = [];
  private recommendations = 0;

  constructor() {
    this.history = this.load();
  }

  recommend(context: string): { strategy: string; rationale: string } {
    const ctx = typeof context === "string" ? context.toLowerCase() : "";
    const preferred = this.prefer(ctx);
    let strategy: string;
    if (preferred) {
      const recent = this.history.slice(-3);
      const stagnant = recent.length >= 2 && recent.every((s) => s.action === preferred);
      strategy = stagnant ? this.next(preferred) : preferred;
    } else {
      strategy = STRATEGIES[this.history.length % STRATEGIES.length] ?? "exploit_best";
    }
    this.recommendations += 1;
    return {
      strategy,
      rationale: `上下文「${ctx.slice(0, 60) || "空"}」→ ${strategy}；历史 ${this.history.length} 步`,
    };
  }

  recordStep(step: { action: string; adopted: boolean; score: number }): void {
    if (!step || typeof step !== "object") return;
    const action = typeof step.action === "string" ? step.action.slice(0, 200) : "";
    const adopted = step.adopted === true;
    const score = typeof step.score === "number" && Number.isFinite(step.score) ? step.score : 0;
    const clean: Step = { action, adopted, score };
    this.history.push(clean);
    if (this.history.length > 200) this.history.shift();
    trajectory.append({ id: uid("meta-"), ts: nowIso(), action, adopted, score });
  }

  summary(): Record<string, number> {
    let adopted = 0;
    let scoreSum = 0;
    for (const step of this.history) {
      if (step.adopted) adopted += 1;
      scoreSum += step.score;
    }
    return {
      steps: this.history.length,
      adopted,
      rejected: this.history.length - adopted,
      avgScore: this.history.length ? scoreSum / this.history.length : 0,
      recommendations: this.recommendations,
    };
  }

  private prefer(ctx: string): string | undefined {
    if (/bug|error|fail|crash|fix|修复|失败|错误|异常/.test(ctx)) return "conservative_patch";
    if (/perf|slow|optimi|speed|性能|优化|加速/.test(ctx)) return "aggressive_refactor";
    if (/risk|danger|security|安全|风险|危险/.test(ctx)) return "defer_decision";
    if (/uncertain|unknown|clarif|不确定|未知|澄清/.test(ctx)) return "seek_feedback";
    if (/new|feature|create|新增|创新|扩展/.test(ctx)) return "explore_alternative";
    if (/stable|reuse|复用|稳定/.test(ctx)) return "exploit_best";
    return undefined;
  }

  private next(current: string): string {
    const typed: readonly string[] = STRATEGIES;
    const at = typed.indexOf(current);
    return typed[(at < 0 ? 0 : at + 1) % typed.length] ?? "exploit_best";
  }

  private load(): Step[] {
    const out: Step[] = [];
    for (const row of trajectory.tail(200)) {
      const action = typeof row["action"] === "string" ? row["action"] : "";
      const adopted = row["adopted"] === true;
      const score = typeof row["score"] === "number" && Number.isFinite(row["score"])
        ? row["score"] : 0;
      out.push({ action, adopted, score });
    }
    return out;
  }
}
