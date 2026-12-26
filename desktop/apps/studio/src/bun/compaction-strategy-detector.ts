/**
 * Agent 上下文压缩策略选择模型 — 逻辑回归（8特征→4类，softmax）
 *
 * 替代 agent.ts:2807-2909 的固定压缩参数：
 *   pressure_decay=0.7, keep_recent=0.25, budget_ratio=0.6, summary_ratio=0.2
 *
 * 4种策略：
 *   0: 温和（decay=0.85, keep=0.35, budget=0.7, summary=0.25）
 *   1: 标准（decay=0.7, keep=0.25, budget=0.6, summary=0.2）
 *   2: 激进（decay=0.5, keep=0.15, budget=0.4, summary=0.15）
 *   3: 紧急（decay=0.3, keep=0.1, budget=0.25, summary=0.1）
 *
 * 训练: scripts/silence-detector/train_compaction_strategy_model.py
 * 准确率: 89.76% (5折CV 88.00%)
 */

const WEIGHTS = [
  [
    -3.6990834435748825, -1.354403933831622, -2.8881446363582413, 0.9994592355144795,
    -2.3174917532726576, 0.032344590367111556, -2.0341001772068035, -1.9594667643082937,
  ],
  [
    -3.135062985541775, 0.3823191968934103, 1.434501491027794, 0.22334728295952017,
    -0.6762291017432975, 0.115375701434262, 0.4020258735528304, 0.37488233209916455,
  ],
  [
    -1.7289429010899726, 0.6413275269461967, 1.095712061786107, -0.8766276376144747,
    1.4839853958472828, -0.25570090213738067, 0.7583675499594258, 0.8926087040545936,
  ],
  [
    8.563089330206624, 0.3307572099920139, 0.3579310835443381, -0.34617888085952614,
    1.50973545916867, 0.10798061033600716, 0.8737067536945444, 0.6919757281545348,
  ],
];
const BIAS = [4.733689508442767, -0.3765530907948707, -0.19423777042822032, -4.16289864721967];

function extractFeatures(
  overflow: number,
  estimatedTokens: number,
  contextWindow: number,
  messageCount: number,
  scaleRatio: number,
  hasSummary: boolean,
  toolCallDensity: number,
  budgetPressure: number,
): number[] {
  return [
    Math.min(overflow, 10) / 10.0,
    contextWindow > 0 ? Math.min(estimatedTokens, contextWindow * 2) / (contextWindow * 2) : 1.0,
    Math.min(scaleRatio, 3.0) / 3.0,
    Math.min(contextWindow, 262144) / 262144.0,
    Math.min(messageCount, 100) / 100.0,
    hasSummary ? 1.0 : 0.0,
    Math.min(toolCallDensity, 1.0),
    Math.min(budgetPressure, 2.0) / 2.0,
  ];
}

function softmax(z: number[]): number[] {
  const maxZ = Math.max(...z);
  const exps = z.map((zi) => Math.exp(zi - maxZ));
  const sum = exps.reduce((a, b) => a + b, 0);
  return exps.map((ei) => ei / sum);
}

export type CompactionStrategy = {
  strategy: 0 | 1 | 2 | 3;
  pressureDecay: number;
  keepRecentRatio: number;
  budgetRatio: number;
  summaryRatio: number;
  prob: number;
};

const STRATEGY_PARAMS = [
  { decay: 0.85, keep: 0.35, budget: 0.7, summary: 0.25 },
  { decay: 0.7, keep: 0.25, budget: 0.6, summary: 0.2 },
  { decay: 0.5, keep: 0.15, budget: 0.4, summary: 0.15 },
  { decay: 0.3, keep: 0.1, budget: 0.25, summary: 0.1 },
];

/**
 * 根据上下文状态选择压缩策略。
 */
export function predictCompactionStrategy(
  overflow: number,
  estimatedTokens: number,
  contextWindow: number,
  messageCount: number,
  scaleRatio: number,
  hasSummary: boolean,
  toolCallDensity: number,
  budgetPressure: number,
): CompactionStrategy {
  const features = extractFeatures(
    overflow,
    estimatedTokens,
    contextWindow,
    messageCount,
    scaleRatio,
    hasSummary,
    toolCallDensity,
    budgetPressure,
  );
  const z = BIAS.map((bi, c) => {
    let zi = bi;
    for (let i = 0; i < features.length; i++) {
      zi += WEIGHTS[c]![i]! * features[i]!;
    }
    return zi;
  });
  const probs = softmax(z);
  let bestCls = 0;
  for (let c = 1; c < 4; c++) {
    if (probs[c]! > probs[bestCls]!) bestCls = c;
  }
  const params = STRATEGY_PARAMS[bestCls]!;
  return {
    strategy: bestCls as 0 | 1 | 2 | 3,
    pressureDecay: params.decay,
    keepRecentRatio: params.keep,
    budgetRatio: params.budget,
    summaryRatio: params.summary,
    prob: probs[bestCls]!,
  };
}
