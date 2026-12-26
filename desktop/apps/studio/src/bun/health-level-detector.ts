/**
 * 进化健康等级分类模型 — softmax（13特征→4类）
 *
 * 替代 agent-evolution-health.ts:188-204 的固定权重 0.30/0.25/0.25/0.20 + 阈值 70/50/30。
 *
 * 小模型优势：
 * - 用均值替代固定权重（更民主，不偏向某个维度）
 * - 捕捉木桶效应（最弱维度决定上限）
 * - 检测双低模式（趋势+策略双低 或 技能+宪章双低 → 严重问题）
 * - 学习非线性的计数阈值（2+维度极低 → critical）
 *
 * 训练: scripts/silence-detector/train_health_level_model.py
 * 准确率: 95.41%
 */

const WEIGHTS = [
  [
    -0.0562268370594731, 0.9292467379012189, -0.6227967662940871, -0.2626148830665692,
    -0.3392978180609175, -1.2690245091494963, 0.12076871143107402, -0.07058716007809133,
    -0.08266513866807595, 0.40690398640446995, 0.4105459948520609, 0.8141570394472016,
    3.0366554856331733,
  ],
  [
    0.45380835922668367, 0.2786831001619277, -0.20606259504553284, -0.7922585847828757,
    -0.5569791421531497, -0.8173343354732202, 1.3353948528564148, -0.1521224533858933,
    -0.16131778694305962, 0.6613751132604055, 0.6376468069192704, -0.46821458738145616,
    -1.570609944044763,
  ],
  [
    -0.0233863155752883, 0.4196446170371388, 0.5112477963677959, -0.9306821799738139,
    -0.9741840504749039, 1.2680937457733457, -1.4836648559734644, -0.07695217980062492,
    -0.09311466194136025, -0.41890568315574317, -0.3982825275283396, -0.22521531146328597,
    -0.8736173176797928,
  ],
  [
    -0.35648363822685475, -1.612971426490603, 0.3032870767105706, 1.9715722413369556,
    1.8489237740230724, 0.8146151355987359, 0.010601303200265628, 0.3191720125646932,
    0.3159046862510673, -0.677800358136383, -0.6661069210948588, -0.1733240744563241,
    -0.5904372119489142,
  ],
];
const BIAS = [-1.0007637757753935, -0.3935879666353364, 0.856973876307602, 0.5373778661031324];

const LEVELS = ["healthy", "degraded", "stagnant", "critical"] as const;

function extractFeatures(
  trend: number,
  strategy: number,
  skill: number,
  charter: number,
): number[] {
  const t = trend / 100,
    s = strategy / 100,
    k = skill / 100,
    c = charter / 100;
  const scores = [trend, strategy, skill, charter];
  const normScores = [t, s, k, c];
  const meanS = (t + s + k + c) / 4;
  const countBelow15 = scores.filter((x) => x < 15).length;
  const countBelow20 = scores.filter((x) => x < 20).length;
  const countBelow45 = scores.filter((x) => x < 45).length;
  const countAbove65 = scores.filter((x) => x >= 65).length;
  const doubleLowTs = trend < 30 && strategy < 30 ? 1.0 : 0.0;
  const doubleLowKc = skill < 30 && charter < 30 ? 1.0 : 0.0;
  const minScore = Math.min(...scores);
  return [
    meanS,
    Math.min(...normScores),
    Math.max(...normScores),
    countBelow15 / 4.0,
    countBelow20 / 4.0,
    countBelow45 / 4.0,
    countAbove65 / 4.0,
    doubleLowTs,
    doubleLowKc,
    t * s,
    k * c,
    minScore >= 70 ? 1.0 : 0.0,
    minScore >= 60 ? 1.0 : 0.0,
  ];
}

function softmax(z: number[]): number[] {
  const m = Math.max(...z);
  const exps = z.map((zi) => Math.exp(zi - m));
  const sum = exps.reduce((a, b) => a + b, 0);
  return exps.map((e) => e / sum);
}

/**
 * 预测进化健康等级。
 *
 * @param trendScore    能力趋势分 0-100
 * @param strategyScore 策略执行率分 0-100
 * @param skillScore    技能采纳率分 0-100
 * @param charterScore  宪章合规率分 0-100
 * @returns { level, probs, score }
 */
export function predictHealthLevel(
  trendScore: number,
  strategyScore: number,
  skillScore: number,
  charterScore: number,
): {
  level: "healthy" | "degraded" | "stagnant" | "critical";
  probs: number[];
  score: number;
} {
  const features = extractFeatures(trendScore, strategyScore, skillScore, charterScore);
  const z = WEIGHTS.map((row, c) => row.reduce((sum, w, j) => sum + w * features[j]!, BIAS[c]!));
  const probs = softmax(z);
  const maxIdx = probs.indexOf(Math.max(...probs));
  const score = Math.round(
    trendScore * 0.25 + strategyScore * 0.25 + skillScore * 0.25 + charterScore * 0.25,
  );
  return { level: LEVELS[maxIdx]!, probs, score };
}
