/**
 * 推理服务器错误回退分类模型 — 逻辑回归（10特征）
 *
 * 替代 server-manager.ts:240-254 的 8 组正则：
 *   不可回退 = 环境问题（端口占用/引擎未装/未配置模型）
 *   可回退 = 模型问题（架构不支持/超时/OOM/权重损坏/进程崩溃）
 *
 * 小模型优势：处理正则重叠的边缘情况（如同时含 "port" 和 "memory"），
 * 学习关键词组合权重而非硬匹配，可扩展新特征。
 *
 * 训练: scripts/silence-detector/train_fallback_eligible_model.py
 * 准确率: 99.76% (5折CV 99.76%)
 */

const WEIGHTS = [
  -4.48561155094794, -4.426614431258374, -3.9951064246153627, 1.1867877696228062, 1.206245666524851,
  0.6221892445419608, 1.488371082499558, 1.2152609316260854, 0.6264966981853827,
  -0.09627169125562461,
];
const BIAS = 2.030241493908956;

function extractFeatures(error: string): number[] {
  const e = error.toLowerCase();
  return [
    /address already in use|port.*in use|in use.*port|端口.*占用|已被占用|eaddrinuse/.test(e)
      ? 1.0
      : 0.0,
    /no such file|command not found|binary not|未安装|not installed|enoent|cannot find/.test(e)
      ? 1.0
      : 0.0,
    /no model configured/.test(e) ? 1.0 : 0.0,
    /architecture|unsupported|unknown model|not supported/.test(e) ? 1.0 : 0.0,
    /timeout|timed out/.test(e) ? 1.0 : 0.0,
    /out of memory|oom|cannot allocate|cuda error/.test(e) ? 1.0 : 0.0,
    /invalid|corrupt|unexpected|mismatch|weight|tensor/.test(e) ? 1.0 : 0.0,
    /exited with code|crashed|killed|signal/.test(e) ? 1.0 : 0.0,
    e.includes("memory") ? 1.0 : 0.0,
    Math.min(e.length, 500) / 500.0,
  ];
}

function sigmoid(x: number): number {
  return 1.0 / (1.0 + Math.exp(-x));
}

/**
 * 判断推理服务器启动错误是否值得回退到 FALLBACK_MODEL。
 *
 * 返回 { eligible, prob }：
 * - eligible: true = 可回退（模型问题），false = 不可回退（环境问题）
 * - prob: 可回退概率 [0, 1]
 *
 * 阈值 0.5：概率 > 0.5 判为可回退。
 * 未知错误默认可回退（bias 为正，空特征 → prob ≈ 0.77）。
 */
export function predictFallbackEligible(error: string): {
  eligible: boolean;
  prob: number;
} {
  const features = extractFeatures(error);
  let z = BIAS;
  for (let i = 0; i < WEIGHTS.length; i++) {
    z += WEIGHTS[i]! * features[i]!;
  }
  const prob = sigmoid(z);
  return { eligible: prob > 0.5, prob };
}
