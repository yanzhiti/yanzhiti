/**
 * 基准裁判 —— 把 Bench-Loop 的「总分 ±2%」升级为真进化判据。
 *
 * 为什么存在：原判据是套件平均分的变化幅度，无法区分「真修好 2 题」与
 * 「漂掉的 2 题恰好被别的题补上」。YANZHITI07 的实战档案（rsi_archive.json，
 * rounds 2-15）证明缺真裁判时自进化会陷入「重复采纳零改进」的空转——
 * 采用率 93.3% 而指标纹丝不动。判据设计翻译自其 `fitness_judge.py` 的三条铁律。
 *
 * 三条铁律：
 * 1. **只看失败集合差分，不看计数**。`new_failures = after − before` 必须为空；
 *    总分上涨但出现任何一道「之前通过、现在失败」的题 → 一票否决（REJECT）。
 * 2. **优化集 / 评估集分离**。评估集（id 哈希确定性分桶，见 bench-loop 的
 *    `splitEvalOptimizationSet`）只用于 ACCEPT 后的复核，日常评分只跑优化集——
 *    防进化系统学会「讨好评测」：改技能去命中评测题，比真正变强便宜得多。
 * 3. **判定可复现**。抽样已固定种子（`seededRandom(42)`），题 id 用套件内稳定
 *    下标；两次评测若题目集合不一致（题库更新、抽样漂移），差分不可比 →
 *    强制 NEUTRAL，绝不在不可信的判据输入上下结论。
 *
 * P0' 边界：本模块只做**判定**（纯函数、无 IO）。REJECT 的处置——技能版本
 * 回退（`agentSkillVersions` 版本管理已就绪）——在 P1a 接线；现阶段 REJECT
 * 仅落审计日志并阻断「improvement」汇报，外层的连续退化自动暂停语义不变。
 */

/** 单题成败（id 为套件内稳定下标，如 `gsm8k:7`）。 */
export type QuestionOutcome = { id: string; ok: boolean };

/** 失败集合差分结果。 */
export type FailureDiff = {
  /** before 通过、after 失败的题 —— 一票否决依据。 */
  newFailures: string[];
  /** before 失败、after 通过的题 —— 真修复证据。 */
  fixed: string[];
  /** 两次都失败的题。 */
  stillFailing: string[];
};

/** 可比性校验失败时的哨兵返回：差分不可信，不产生任何结论。 */
export const INCOMPARABLE_DIFF: FailureDiff = {
  newFailures: [],
  fixed: [],
  stillFailing: [],
};

/** 判定结论。 */
export type BenchVerdict = "ACCEPT" | "REJECT" | "NEUTRAL";

/**
 * 计算两次评测的失败集合差分。
 *
 * 题目集合不一致时返回 `INCOMPARABLE_DIFF`——调用方必须先检查
 * `isComparable` 再使用差分结果，否则差分会把「题库变了」误读成「能力变了」。
 */
export function computeFailureDiff(
  before: QuestionOutcome[],
  after: QuestionOutcome[],
): FailureDiff & { isComparable: boolean } {
  const beforeById = new Map(before.map((q) => [q.id, q.ok]));
  const afterById = new Map(after.map((q) => [q.id, q.ok]));

  const idsMatch =
    beforeById.size === afterById.size && [...beforeById.keys()].every((id) => afterById.has(id));
  if (!idsMatch || beforeById.size === 0) {
    return { ...INCOMPARABLE_DIFF, isComparable: false };
  }

  const newFailures: string[] = [];
  const fixed: string[] = [];
  const stillFailing: string[] = [];
  for (const [id, beforeOk] of beforeById) {
    const afterOk = afterById.get(id)!;
    if (beforeOk && !afterOk) newFailures.push(id);
    else if (!beforeOk && afterOk) fixed.push(id);
    else if (!beforeOk && !afterOk) stillFailing.push(id);
  }
  return { newFailures, fixed, stillFailing, isComparable: true };
}

/**
 * 三铁律判定。
 *
 * - REJECT：出现任何新失败题（一票否决，fail-closed——哪怕总分在涨）。
 * - ACCEPT：无新失败且分数提升达到阈值。
 * - NEUTRAL：无新失败但分数变化不显著；或差分不可比（判据输入不可信）。
 *
 * 分数退化但不产生新失败题时判 NEUTRAL 而非 REJECT：连续退化的兜底
 * （自动暂停进化）由 bench-loop 外层既有逻辑负责，两层语义互不覆盖。
 */
export function judgeVerdict(input: {
  diff: FailureDiff & { isComparable: boolean };
  scoreDelta: number;
  improvementThreshold: number;
}): { verdict: BenchVerdict; reason: string } {
  const { diff, scoreDelta, improvementThreshold } = input;

  if (!diff.isComparable) {
    return {
      verdict: "NEUTRAL",
      reason: "两次评测题目集合不一致，差分不可比，按保守处理不判定改进",
    };
  }
  if (diff.newFailures.length > 0) {
    return {
      verdict: "REJECT",
      reason: `失败集合差分非空：${diff.newFailures.length} 道题从通过变为失败（${diff.newFailures.slice(0, 5).join(", ")}${diff.newFailures.length > 5 ? " 等" : ""}）`,
    };
  }
  if (scoreDelta >= improvementThreshold) {
    return {
      verdict: "ACCEPT",
      reason: `无新失败题且分数提升 ${scoreDelta}%（修复 ${diff.fixed.length} 题，持续失败 ${diff.stillFailing.length} 题）`,
    };
  }
  return {
    verdict: "NEUTRAL",
    reason: `无新失败题，分数变化 ${scoreDelta}% 未达改进阈值 ${improvementThreshold}%`,
  };
}
