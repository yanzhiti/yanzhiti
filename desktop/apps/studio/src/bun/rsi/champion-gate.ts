/**
 * champion 合入门（P1-5B）—— 移植自 YANZHITI07 `champion_gate.py`（2026-12-23）。
 *
 * 机器四件套回答的是「这条候选本身有没有真实改善系统」；它不回答
 * 「它是不是比 master 上已经落袋的最好版本更好」。本门把「机器验收通过」
 * 与「允许落袋」解耦：验收通过只是**必要**条件，还要**不差于当前 champion**
 * 才允许采纳落袋。
 *
 * champion 定义：归档里 adopted=true、未回滚、显式带机器验收证据
 * （machineShouldAdopt === true）且 benchmarkScore > 0 的条目中基准分最高者。
 *
 * 判据：candidateScore >= championScore - TOLERANCE（默认 0.02）。
 * 防死锁三阀：
 *   1. 无 champion / champion 无可比分数 → 放行；
 *   2. 候选未评测（score=0）→ 放行；
 *   3. champion 过期（默认 7 天，YZT_RSI_CHAMPION_MAX_AGE_DAYS）→ 放行；
 *   4. 分母不可比（benchmarkTotal 两边都有且不等）→ 放行留证。
 */

export const DEFAULT_TOLERANCE = 0.02;
export const ENV_TOLERANCE = "YZT_RSI_CHAMPION_TOLERANCE";
export const DEFAULT_MAX_AGE_DAYS = 7;
export const ENV_MAX_AGE_DAYS = "YZT_RSI_CHAMPION_MAX_AGE_DAYS";

export type ChampionGateCode =
  | "champion_gate_no_champion"
  | "champion_gate_champion_expired"
  | "champion_gate_candidate_unmeasured"
  | "champion_gate_denominator_changed"
  | "champion_gate_pass"
  | "champion_gate_below_champion";

export interface ChampionCandidate {
  benchmarkScore?: number;
  benchmarkTotal?: number;
  entryId?: string;
  timestamp?: string;
  ts?: string;
}

export interface ChampionGateVerdict {
  ok: boolean;
  verdict:
    | "no_champion"
    | "champion_expired"
    | "candidate_unmeasured"
    | "denominator_changed"
    | "pass"
    | "below_champion";
  reason: ChampionGateCode;
  candidateScore: number;
  championScore: number;
  championEntry: string;
  tolerance: number;
  championAgeDays?: number | null;
  maxAgeDays?: number;
  candidateTotal?: number;
  championTotal?: number;
}

/** 读取 champion 年龄上限（天）；环境变量非法时回退默认。<=0 = 永不过期。 */
export function championMaxAgeDays(): number {
  const raw = process.env[ENV_MAX_AGE_DAYS];
  if (!raw || !raw.trim()) return DEFAULT_MAX_AGE_DAYS;
  const parsed = Number.parseFloat(raw);
  return Number.isFinite(parsed) ? parsed : DEFAULT_MAX_AGE_DAYS;
}

/** 读取合入门容忍带（0~1 之间裁剪）。 */
export function championTolerance(): number {
  const raw = process.env[ENV_TOLERANCE];
  if (!raw || !raw.trim()) return DEFAULT_TOLERANCE;
  const parsed = Number.parseFloat(raw);
  if (!Number.isFinite(parsed)) return DEFAULT_TOLERANCE;
  return Math.max(0, Math.min(1, parsed));
}

function tsEpoch(ts: unknown): number | undefined {
  const s = String(ts ?? "").trim();
  if (!s) return undefined;
  const ms = Date.parse(s);
  return Number.isFinite(ms) ? ms / 1000 : undefined;
}

/** champion 条目距今多少天（时间解析不了返回 undefined，不凭猜测定罪）。 */
export function championAgeDays(
  champion: ChampionCandidate | undefined,
  nowTs?: number,
): number | undefined {
  const ep = tsEpoch(champion?.ts ?? champion?.timestamp);
  if (ep === undefined) return undefined;
  const now = nowTs ?? Date.now() / 1000;
  return Math.max(0, Math.round(((now - ep) / 86400) * 1000) / 1000);
}

/**
 * 纯函数裁决：候选的 benchmarkScore 是否不差于 champion。
 * candidateScore 0 表示「本轮未评测」。
 */
export function championGateVerdict(input: {
  candidateScore: number;
  champion?: ChampionCandidate | null;
  tolerance?: number;
  nowTs?: number;
  maxAgeDays?: number;
  candidateTotal?: number;
}): ChampionGateVerdict {
  const tol =
    input.tolerance === undefined
      ? championTolerance()
      : Math.max(0, input.tolerance);
  const maxAge = input.maxAgeDays === undefined ? championMaxAgeDays() : input.maxAgeDays;
  const candidate = Number.isFinite(input.candidateScore) ? input.candidateScore : 0;
  const champion = input.champion ?? null;
  const champScoreRaw = Number(champion?.benchmarkScore ?? 0);
  const champScore = Number.isFinite(champScoreRaw) ? champScoreRaw : 0;
  const champId = String(champion?.entryId ?? "");

  const out: ChampionGateVerdict = {
    ok: true,
    verdict: "no_champion",
    reason: "champion_gate_no_champion",
    candidateScore: Math.round(candidate * 10_000) / 10_000,
    championScore: Math.round(champScore * 10_000) / 10_000,
    championEntry: champId,
    tolerance: Math.round(tol * 10_000) / 10_000,
  };
  if (!champion || champScore <= 0) return out;

  // champion 过期阀门：超龄高分旧 champion 不再拦人（分母漂移防死锁）
  const age = championAgeDays(champion, input.nowTs);
  out.championAgeDays = age ?? null;
  out.maxAgeDays = Math.round(maxAge * 1000) / 1000;
  if (maxAge > 0 && age !== undefined && age > maxAge) {
    out.verdict = "champion_expired";
    out.reason = "champion_gate_champion_expired";
    return out;
  }

  if (candidate <= 0) {
    out.verdict = "candidate_unmeasured";
    out.reason = "champion_gate_candidate_unmeasured";
    return out;
  }

  // 分母可比性：两边都记了 benchmarkTotal 且不等 → 不做通过率硬比，放行留证
  const champTotalRaw = Number(champion?.benchmarkTotal ?? 0);
  const champTotal = Number.isFinite(champTotalRaw) ? Math.trunc(champTotalRaw) : 0;
  const candTotalRaw = Number(input.candidateTotal ?? 0);
  const candTotal = Number.isFinite(candTotalRaw) ? Math.trunc(candTotalRaw) : 0;
  if (champTotal > 0 && candTotal > 0 && champTotal !== candTotal) {
    out.candidateTotal = candTotal;
    out.championTotal = champTotal;
    out.verdict = "denominator_changed";
    out.reason = "champion_gate_denominator_changed";
    return out;
  }

  if (candidate >= champScore - tol) {
    out.verdict = "pass";
    out.reason = "champion_gate_pass";
    return out;
  }
  out.ok = false;
  out.verdict = "below_champion";
  out.reason = "champion_gate_below_champion";
  return out;
}