/**
 * 自我认知：从采纳档案归纳稳定优势与薄弱点（no_raise）。
 */
export class SelfKnowledge {
  private strengths: string[] = [];
  private weaknesses: string[] = [];
  private observations = 0;
  private lastAdoption = 0;
  private lastScore = 0;
  private lastSamples = 0;

  observe(archive: Array<{ adopted: boolean; score: number; file: string }>): {
    strengths: string[];
    weaknesses: string[];
  } {
    const raw: unknown = archive;
    const rows: unknown[] = Array.isArray(raw) ? (raw as unknown[]) : [];
    const byFile = new Map<string, { total: number; adopted: number; score: number }>();
    let total = 0;
    let adoptedTotal = 0;
    let scoreSum = 0;
    for (const row of rows) {
      if (!row || typeof row !== "object" || Array.isArray(row)) continue;
      const entry = row as Record<string, unknown>;
      const file = typeof entry["file"] === "string" && entry["file"]
        ? entry["file"] : "unknown";
      const adopted = entry["adopted"] === true;
      const score = typeof entry["score"] === "number" && Number.isFinite(entry["score"])
        ? entry["score"] : 0;
      const cur = byFile.get(file) ?? { total: 0, adopted: 0, score: 0 };
      cur.total += 1;
      cur.adopted += adopted ? 1 : 0;
      cur.score += score;
      byFile.set(file, cur);
      total += 1;
      adoptedTotal += adopted ? 1 : 0;
      scoreSum += score;
    }
    const adoption = total ? adoptedTotal / total : 0;
    const avg = total ? scoreSum / total : 0;
    this.lastAdoption = adoption;
    this.lastScore = avg;
    this.lastSamples = total;
    this.observations += 1;

    const strengths: string[] = [];
    const weaknesses: string[] = [];
    if (adoption >= 0.5) strengths.push(`采纳率 ${(adoption * 100).toFixed(0)}%`);
    else weaknesses.push(`采纳率偏低 ${(adoption * 100).toFixed(0)}%`);
    if (avg >= 0.6) strengths.push(`平均得分 ${avg.toFixed(2)}`);
    else weaknesses.push(`平均得分偏低 ${avg.toFixed(2)}`);
    for (const [file, stat] of byFile) {
      const rate = stat.total ? stat.adopted / stat.total : 0;
      const mean = stat.total ? stat.score / stat.total : 0;
      if (stat.total >= 2 && rate >= 0.7 && mean >= 0.6) strengths.push(`${file}: 稳定产出`);
      else if (rate <= 0.3 || mean < 0.3) weaknesses.push(`${file}: 需改进`);
    }
    this.strengths = strengths.slice(0, 8);
    this.weaknesses = weaknesses.slice(0, 8);
    return { strengths: [...this.strengths], weaknesses: [...this.weaknesses] };
  }

  profile(): Record<string, number> {
    return {
      observations: this.observations,
      samples: this.lastSamples,
      adoption: this.lastAdoption,
      score: this.lastScore,
      strengths: this.strengths.length,
      weaknesses: this.weaknesses.length,
    };
  }
}
