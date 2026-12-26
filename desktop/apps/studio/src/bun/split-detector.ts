/**
 * 断句决策模型 — 逻辑回归（8特征）
 *
 * 替代 simul-interpret.ts splitSentences() 的固定阈值（逗号≥5断、超80断）。
 * 学习标点类型×连接词上下文×累积长度的交互，在逗号处做出更自然的断句决策。
 *
 * 训练: scripts/silence-detector/train_split_model.py
 * 准确率: 90.26% (5折CV 89.95%)
 */

const PUNCT_TYPE_MAP: Record<string, number> = {
  "，": 0,
  ",": 0,
  "、": 0,
  "。": 1,
  ".": 1,
  "？": 2,
  "?": 2,
  "！": 3,
  "!": 3,
  "；": 4,
  ";": 4,
  "\n": 5,
};

const SENTENCE_END_CHARS = new Set("。！？!?；;\n");
const PAUSE_CHARS = new Set("，、,");
const ALL_PUNCT = new Set([...SENTENCE_END_CHARS, ...PAUSE_CHARS]);

const CONJUNCTIONS_BEFORE = new Set([
  "和",
  "与",
  "及",
  "或",
  "但",
  "而",
  "且",
  "则",
  "故",
  "然",
  "虽",
  "即使",
  "虽然",
  "但是",
  "然而",
  "而且",
  "并且",
  "因此",
  "所以",
  "因为",
  "由于",
  "尽管",
  "哪怕",
  "只是",
  "可是",
  "不过",
  "由此",
]);

const CONNECTORS_AFTER = new Set([
  "但",
  "而",
  "且",
  "则",
  "所以",
  "因此",
  "然后",
  "接着",
  "不过",
  "但是",
  "然而",
  "而且",
  "并且",
  "于是",
  "从而",
  "进而",
  "我",
  "你",
  "他",
  "她",
  "它",
  "这",
  "那",
  "哪",
  "其",
  "此",
  "如果",
  "假如",
  "只要",
  "只有",
  "无论",
  "不管",
  "既然",
  "即使",
]);

const WEIGHTS = [
  11.130091702181097, 6.064960841751682, -1.5848537579322186, -3.5088791704757973, 6.50590877165815,
  0.0, 0.0, 2.8062578381169097,
];
const BIAS = -1.536141258146158;

function endsWithConjunction(text: string, pos: number): boolean {
  for (const conj of CONJUNCTIONS_BEFORE) {
    const len = conj.length;
    if (pos >= len && text.slice(pos - len, pos) === conj) return true;
  }
  return false;
}

function startsWithConnector(text: string, pos: number): boolean {
  const suffix = text.slice(pos + 1);
  for (const conn of CONNECTORS_AFTER) {
    if (suffix.startsWith(conn)) return true;
  }
  return false;
}

function hasUnclosedQuote(text: string, pos: number): boolean {
  let open = 0;
  for (let i = 0; i <= pos; i++) {
    const c = text[i]!;
    if (c === '"' || c === "\u201c" || c === "\u300c" || c === "\u300e") open++;
    else if (c === '"' || c === "\u201d" || c === "\u300d" || c === "\u300f") open--;
  }
  return open > 0;
}

function hasUnclosedParen(text: string, pos: number): boolean {
  let open = 0;
  for (let i = 0; i <= pos; i++) {
    const c = text[i]!;
    if (c === "(" || c === "\uff08" || c === "[" || c === "\u3010") open++;
    else if (c === ")" || c === "\uff09" || c === "]" || c === "\u3011") open--;
  }
  return open > 0;
}

function distanceToNextPunct(text: string, pos: number): number {
  for (let i = pos + 1; i < text.length; i++) {
    if (ALL_PUNCT.has(text[i]!)) return i - pos - 1;
  }
  return text.length - pos - 1;
}

function extractFeatures(text: string, pos: number, currentLength: number): number[] {
  const punct = text[pos]!;
  const punctType = PUNCT_TYPE_MAP[punct] ?? 0;

  return [
    punctType / 5.0,
    Math.min(pos, 80) / 80.0,
    endsWithConjunction(text, pos) ? 1.0 : 0.0,
    startsWithConnector(text, pos) ? 1.0 : 0.0,
    Math.min(currentLength, 100) / 100.0,
    hasUnclosedQuote(text, pos) ? 1.0 : 0.0,
    hasUnclosedParen(text, pos) ? 1.0 : 0.0,
    Math.min(distanceToNextPunct(text, pos), 50) / 50.0,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

export interface SplitDecision {
  shouldSplit: boolean;
  probability: number;
}

export function shouldSplitAt(text: string, pos: number, currentLength: number): SplitDecision {
  const features = extractFeatures(text, pos, currentLength);
  let score = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    score += WEIGHTS[i]! * features[i]!;
  }
  const prob = sigmoid(score);
  return { shouldSplit: prob > 0.5, probability: prob };
}

export const SPLIT_MODEL_META = {
  featureNames: [
    "punct_type",
    "chars_before",
    "is_conj_before",
    "is_conn_after",
    "current_length",
    "unclosed_quote",
    "unclosed_paren",
    "dist_to_next_punct",
  ],
  nFeatures: 8,
  cvAccuracy: 0.8995,
  trainAccuracy: 0.9026,
  nSamples: 2289,
};

export { SENTENCE_END_CHARS, PAUSE_CHARS, ALL_PUNCT };
