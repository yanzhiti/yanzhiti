/**
 * 基准一致性度量 —— 对应 KI（Knowledge Infrastructure）论文里的
 * 「重复运行一致性」：其 3000 次试验中，30 个『Agent—流域』组合里有 15 个
 * 跑 100 次 NSE 方差为零，说明配备 KI 后不只成功率提高，结果还可复现。
 *
 * 为什么要这个指标：bench-verdict 的失败集合差分只看「上一轮 → 这一轮」的两端，
 * 无法识别同一道题在多轮之间反复横跳（忽过忽挂）的抖动。抖动题会让总分在阈值
 * 附近假性波动，误导连续退化检测与真裁判判定。这里把「方差为零」翻译成离散量：
 * 一道题在它出现过的所有轮次里 ok 值恒定（全过或全挂）即为 stable，否则 flaky。
 *
 * 边界（fail-closed / 纯观测）：
 * - 模块是纯函数，零 IO，不改任何判定逻辑、不写历史、不触发暂停。
 * - 只统计出现次数 >= minRuns 的题（默认 2）——只出现一次的题无从谈一致性。
 * - 题 id 已在 bench-loop 里带套件前缀（`gsm8k:7`），跨套件全局唯一，可直接按 id 聚合。
 * - measured=0 时 flakyRate 返回 null（无可判据不下结论，与 bench-verdict 同风格）。
 */

/** 单题成败（id 跨套件全局唯一）。 */
export type OutcomeRun = { id: string; ok: boolean };

/** 一致性统计结果。 */
export type ConsistencyStats = {
  /** 纳入统计的题数（出现次数 >= minRuns）。 */
  measured: number;
  /** 成败恒定（全过或全挂）的题数。 */
  stable: number;
  /** 出现过 ok 翻转的题数。 */
  flaky: number;
  /** flaky / measured，0..1；measured=0 时为 null。 */
  flakyRate: number | null;
  /** 抖动题 id（截断展示，最多 maxReport 个）。 */
  flakyIds: string[];
};

/**
 * 计算跨多轮的单题成败一致性。
 *
 * @param runs 每轮的单题成败明细；undefined 表示该轮未产出明细（跳过）。
 * @param opts.minRuns 至少出现这么多次的题才纳入统计（默认 2）。
 * @param opts.maxReport flakyIds 最多返回多少个（默认 10）。
 */
export function computeOutcomeConsistency(
  runs: readonly (readonly OutcomeRun[] | undefined)[],
  opts: { minRuns?: number; maxReport?: number } = {},
): ConsistencyStats {
  const minRuns = opts.minRuns ?? 2;
  const maxReport = opts.maxReport ?? 10;

  // id -> 出现次数、是否见过 true/false
  const seen = new Map<string, { count: number; sawTrue: boolean; sawFalse: boolean }>();
  for (const run of runs) {
    if (!run) continue;
    for (const { id, ok } of run) {
      let rec = seen.get(id);
      if (!rec) {
        rec = { count: 0, sawTrue: false, sawFalse: false };
        seen.set(id, rec);
      }
      rec.count += 1;
      if (ok) rec.sawTrue = true;
      else rec.sawFalse = true;
    }
  }

  let measured = 0;
  let stable = 0;
  let flaky = 0;
  const flakyIds: string[] = [];
  for (const [id, rec] of seen) {
    if (rec.count < minRuns) continue;
    measured += 1;
    if (rec.sawTrue && rec.sawFalse) {
      flaky += 1;
      if (flakyIds.length < maxReport) flakyIds.push(id);
    } else {
      stable += 1;
    }
  }

  return {
    measured,
    stable,
    flaky,
    flakyRate: measured === 0 ? null : Number((flaky / measured).toFixed(4)),
    flakyIds,
  };
}
