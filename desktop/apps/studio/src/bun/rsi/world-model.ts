/**
 * 世界模型：提案合理性预演与多样本摘要合成（no_raise）。
 */
/** 引擎唯一可写沙箱（与 rsiConfig().sandboxRoots 默认值一致）。 */
const SANDBOX = "apps/studio/src/bun/rsi/";

export class WorldModel {
  private simulations = 0;
  private risky = 0;
  private syntheses = 0;

  simulate(proposal: { action: string; target: string; reason: string }): {
    plausible: boolean;
    risks: string[];
  } {
    const raw: unknown = proposal;
    const p = raw && typeof raw === "object" && !Array.isArray(raw)
      ? (raw as Record<string, unknown>)
      : {};
    const action = typeof p["action"] === "string" ? p["action"].trim().toLowerCase() : "";
    const target = typeof p["target"] === "string" ? p["target"].trim() : "";
    const reason = typeof p["reason"] === "string" ? p["reason"].trim() : "";
    const risks: string[] = [];
    if (!action) risks.push("缺少动作");
    if (!target) risks.push("缺少目标");
    if (!reason) risks.push("缺少理由");
    const dangerous = /^(delete_|remove_|drop_|send_|exec_|git_push|shutdown)/.test(action);
    if (dangerous) risks.push("危险动作需确认");
    const norm = target.replace(/\\/g, "/");
    if (norm && !norm.startsWith(SANDBOX) && !norm.startsWith(`./${SANDBOX}`)) {
      risks.push("目标位于沙箱外");
    }
    if (/\.\.\//.test(norm)) risks.push("目标含路径穿越");
    const plausible = risks.length === 0;
    this.simulations += 1;
    if (!plausible) this.risky += 1;
    return { plausible, risks };
  }

  /** 去重后合成要点行；最多保留 8 条，输入为空返回空串。 */
  synthesize(samples: string[]): string {
    const raw: unknown = samples;
    const rows: unknown[] = Array.isArray(raw) ? (raw as unknown[]) : [];
    const list = rows.filter((s: unknown): s is string => typeof s === "string" && !!s.trim());
    if (list.length === 0) return "";
    const seen = new Set<string>();
    const lines: string[] = [];
    for (const sample of list) {
      const line = sample.trim().slice(0, 200);
      if (seen.has(line)) continue;
      seen.add(line);
      lines.push(`- ${line}`);
      if (lines.length >= 8) break;
    }
    this.syntheses += 1;
    return `综合 ${list.length} 条样本：\n${lines.join("\n")}`;
  }

  summary(): Record<string, number> {
    return {
      simulations: this.simulations,
      risky: this.risky,
      syntheses: this.syntheses,
      plausibleRate: this.simulations ? (this.simulations - this.risky) / this.simulations : 0,
    };
  }
}
