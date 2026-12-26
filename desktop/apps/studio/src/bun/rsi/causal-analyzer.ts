/**
 * 因果分析：按证据权重与目标相关性排序来源（no_raise）。
 */
export class CausalAnalyzer {
  private analyses = 0;
  private evidenceSeen = 0;

  analyze(goal: string, evidence: Array<{ source: string; weight: number }>): {
    goal: string;
    ranking: Array<{ source: string; score: number }>;
  } {
    const text = typeof goal === "string" ? goal : "";
    const raw: unknown = evidence;
    const rows: unknown[] = Array.isArray(raw) ? (raw as unknown[]) : [];
    const scored: Array<{ source: string; score: number }> = [];
    for (const row of rows) {
      if (!row || typeof row !== "object" || Array.isArray(row)) continue;
      const entry = row as Record<string, unknown>;
      const source = typeof entry["source"] === "string" ? entry["source"].trim() : "";
      const provided = entry["weight"];
      const weight = typeof provided === "number" && Number.isFinite(provided)
        ? Math.max(0, provided) : 0;
      if (!source) continue;
      scored.push({ source, score: weight * (0.5 + this.overlap(text, source)) });
    }
    scored.sort((a, b) => b.score - a.score);
    this.analyses += 1;
    this.evidenceSeen += scored.length;
    return { goal: text, ranking: scored };
  }

  summary(): Record<string, number> {
    return {
      analyses: this.analyses,
      evidence: this.evidenceSeen,
      avgEvidence: this.analyses ? this.evidenceSeen / this.analyses : 0,
    };
  }

  private tokens(text: string): Set<string> {
    const out = new Set<string>();
    const lower = (typeof text === "string" ? text : "").toLowerCase();
    for (const piece of lower.split(/[^a-z0-9\u4e00-\u9fff]+/)) if (piece) out.add(piece);
    return out;
  }

  private overlap(goal: string, source: string): number {
    const a = this.tokens(goal);
    const b = this.tokens(source);
    if (a.size === 0 || b.size === 0) return 0;
    let shared = 0;
    for (const token of a) if (b.has(token)) shared += 1;
    return shared / Math.max(a.size, b.size);
  }
}
