/**
 * 压缩守卫约束检测模型 — 逻辑回归（8特征）
 *
 * 替代 agent-compaction-guard.ts:36-39 的 2 组正则：
 *   中文：/不要|不能|别[改动静]|禁止|不可[以要]|务必|必须|只能|仅限|不得/
 *   英文：/never|do not|don't|must not|avoid|only|always|required/i
 *
 * 小模型优势：覆盖正则漏掉的约束信号词（请保持/确保/记住/keep/make sure），
 * 学习关键词组合关系，泛化到未见过的表达方式。
 *
 * 训练: scripts/silence-detector/train_constraint_detect_model.py
 * 准确率: 97.25% (5折CV 97.25%)
 */

const WEIGHTS = [
  3.303854077075525, 3.723829802075335, 3.934591381041686, 3.344665996741224, 1.1279278569565083,
  1.1316515881697966, 1.276743324854095, 1.1839085084071008,
];
const BIAS = -3.3517842262829363;

const CN_RE = /[\u4e00-\u9fff]/;

function extractFeatures(sentence: string): number[] {
  const s = sentence.toLowerCase();
  return [
    /不要|不能|别|不可|不得|never|don'?t|do\s+not|must\s+not|cannot|禁止/.test(s) ? 1.0 : 0.0,
    /务必|必须|一定要|always|must|ensure|千万/.test(s) ? 1.0 : 0.0,
    /请|确保|记住|记得|保持|保留|keep|make\s+sure|remember|preserve/.test(s) ? 1.0 : 0.0,
    /只能|仅限|仅|只|avoid|only|restrict|limit|不超过|最多|至少/.test(s) ? 1.0 : 0.0,
    Math.min(sentence.length, 100) / 100.0,
    CN_RE.test(s) ? 1.0 : 0.0,
    sentence.length >= 10 ? 1.0 : 0.0,
    /数据库|文件|代码|配置|端口|内存|database|file|code|config|port|memory|api|token|secret|密码|密钥/.test(
      s,
    )
      ? 1.0
      : 0.0,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

/**
 * 判断一个句子是否是约束指令。
 *
 * @returns { isConstraint: boolean, prob: number }
 */
export function detectConstraint(sentence: string): {
  isConstraint: boolean;
  prob: number;
} {
  const features = extractFeatures(sentence);
  if (features[0] === 0 && features[1] === 0 && features[2] === 0 && features[3] === 0) {
    return { isConstraint: false, prob: 0 };
  }
  let z = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    z += WEIGHTS[i]! * features[i]!;
  }
  const prob = sigmoid(z);
  return { isConstraint: prob > 0.5, prob };
}
