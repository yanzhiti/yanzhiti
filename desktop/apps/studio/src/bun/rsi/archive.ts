/**
 * L1 存档 / 谱系：记录每次采纳与拒绝，供经验注入、无效动作黑名单、
 * 元学习与 APEX 谱系消费。
 */
import { JsonlStore } from "./store";
import type { ActionType, ArchiveEntry, Experience, GateResult } from "./types";

function fromRow(row: Record<string, unknown>): ArchiveEntry | undefined {
  if (typeof row.id !== "string" || typeof row.file !== "string") return undefined;
  const gates: GateResult[] = Array.isArray(row.gates)
    ? row.gates
        .filter((g): g is Record<string, unknown> => typeof g === "object" && g !== null)
        .map((g) => ({
          name: String(g.name ?? ""),
          ok: Boolean(g.ok),
          reason: String(g.reason ?? ""),
        }))
    : [];
  const experience = row.experience && typeof row.experience === "object" && !Array.isArray(row.experience)
    ? (row.experience as unknown as Experience)
    : undefined;
  return {
    id: row.id,
    round: Number(row.round ?? 0),
    file: row.file,
    action: String(row.action ?? "modify_source_diff") as ActionType,
    reason: String(row.reason ?? ""),
    adopted: Boolean(row.adopted),
    score: Number(row.score ?? 0),
    gates,
    experience,
    parent: typeof row.parent === "string" ? row.parent : undefined,
    timestamp: String(row.timestamp ?? ""),
    llmShouldAdopt: typeof row.llmShouldAdopt === "boolean" ? row.llmShouldAdopt : undefined,
    machineShouldAdopt: typeof row.machineShouldAdopt === "boolean" ? row.machineShouldAdopt : undefined,
    machineReason: typeof row.machineReason === "string" ? row.machineReason : undefined,
    confidence: typeof row.confidence === "number" ? row.confidence : undefined,
    benchmarkScore: typeof row.benchmarkScore === "number" ? row.benchmarkScore : undefined,
    benchmarkTotal: typeof row.benchmarkTotal === "number" ? row.benchmarkTotal : undefined,
  };
}

export class Archive {
  private readonly store = new JsonlStore<Record<string, unknown>>("rsi-archive.jsonl");

  record(entry: ArchiveEntry): void {
    this.store.append({ ...entry });
  }

  all(): ArchiveEntry[] {
    return this.store.all().map(fromRow).filter((e): e is ArchiveEntry => e !== undefined);
  }

  accepted(): ArchiveEntry[] {
    return this.all().filter((e) => e.adopted);
  }

  rejected(): ArchiveEntry[] {
    return this.all().filter((e) => !e.adopted);
  }

  recent(n = 20): ArchiveEntry[] {
    return this.all().slice(-Math.max(0, n));
  }

  /** 最近 N 条采纳记录里的经验（供 prompt 注入）。 */
  experiences(limit = 5): Experience[] {
    const out: Experience[] = [];
    for (const entry of this.accepted().slice(-30).reverse()) {
      if (entry.experience) out.push(entry.experience);
      if (out.length >= limit) break;
    }
    return out;
  }

  /** 成功率低于 20% 的 (action,target) 组合（至少 3 次样本）。 */
  ineffectivePairs(): Array<[string, string]> {
    const stats = new Map<string, { ok: number; total: number }>();
    for (const entry of this.all()) {
      const key = `${entry.action}\u0000${entry.file}`;
      const row = stats.get(key) ?? { ok: 0, total: 0 };
      row.total += 1;
      if (entry.adopted) row.ok += 1;
      stats.set(key, row);
    }
    const out: Array<[string, string]> = [];
    for (const [key, row] of stats) {
      if (row.total >= 3 && row.ok / row.total < 0.2) {
        const [action, target] = key.split("\u0000");
        if (action && target) out.push([action, target]);
      }
    }
    return out;
  }

  /**
   * champion 合入门基准（P1-5B）：adopted 且带**机器验收证据**
   * （machineShouldAdopt=true）、benchmarkScore>0 的条目中基准分最高者。
   * 不回退旧口径（未带机器证据的旧条目不算 champion）。
   */
  championEntry(): ArchiveEntry | undefined {
    let best: ArchiveEntry | undefined;
    for (const entry of this.all()) {
      if (!entry.adopted) continue;
      if (entry.machineShouldAdopt !== true) continue;
      const score = entry.benchmarkScore ?? 0;
      if (score <= 0) continue;
      if (!best || score > (best.benchmarkScore ?? 0)) best = entry;
    }
    return best;
  }

  /** 当日已用的「受控渐进采纳」次数（YZT_RSI_PROGRESSIVE_MAX_PER_DAY 配额）。 */
  progressiveAdoptionsToday(now: Date = new Date()): number {
    const day = now.toISOString().slice(0, 10);
    return this.accepted().filter(
      (e) =>
        e.machineReason === "machine_verified_progressive_no_regression" &&
        e.timestamp.slice(0, 10) === day,
    ).length;
  }

  summary(): Record<string, number> {
    const rows = this.all();
    return {
      total: rows.length,
      accepted: rows.filter((r) => r.adopted).length,
      rejected: rows.filter((r) => !r.adopted).length,
      avgScore: rows.length > 0 ? rows.reduce((sum, r) => sum + r.score, 0) / rows.length : 0,
    };
  }
}
