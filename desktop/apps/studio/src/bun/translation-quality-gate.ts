/**
 * 翻译生成后质量门禁 —— 唤醒睡着的 quality-detector。
 *
 * 背景：quality-detector.ts 是训练好的 8 特征逻辑回归（测试准确率 0.85），
 * 但此前只有测试文件引用它，生产管线零调用。黎曼事件的教训是
 * "验证器的强弱决定生成的上限"——有验证器不接上等于没有。
 *
 * 本模块只做**附加式验证**：不改译文、不阻塞主流程，
 * 低质量时 logEvent + 返回信号，由调用方推 pipelineDebug 提示。
 * 复用 quality-detector 的中英互译特征假设（CJK ratio / 数字 / 重复）。
 */
import { logEvent } from "./app-log";
import { assessQuality, QUALITY_MODEL_META } from "./quality-detector";

export interface TranslationQualitySignal {
  checked: boolean;
  isPoorQuality: boolean;
  probability: number;
  /** 原因摘要（给 pipelineDebug 显示）。 */
  reason: string;
}

/**
 * 提示阈值：模型训练边界是 0.5，但实测正常翻译样本（含数字的中文长句）
 * 概率可达 0.59，直接用 0.5 会误报骚扰用户。低质量样本最低 0.66，
 * 取 0.65 作为"高置信度低质量"提示线——宁可漏报，不可误报。
 */
const POOR_THRESHOLD = 0.65;

/** 纯函数：评估一对源/译文，返回质量信号（不产生副作用）。 */
export function evaluateTranslationQuality(
  source: string,
  target: string,
): TranslationQualitySignal {
  const s = source.trim();
  const t = target.trim();
  if (!s || !t) {
    return { checked: false, isPoorQuality: true, probability: 1, reason: "空源文或空译文" };
  }
  const result = assessQuality(s, t);
  const isPoor = result.probability >= POOR_THRESHOLD;
  const reason = isPoor
    ? `疑似低质量（P(poor)=${result.probability.toFixed(2)}）：数字丢失 / 源文泄漏 / 重复 / 长度异常`
    : `质量合格（P(poor)=${result.probability.toFixed(2)}）`;
  return {
    checked: true,
    isPoorQuality: isPoor,
    probability: result.probability,
    reason,
  };
}

/**
 * 带日志的门禁：低质量时写 app-log（事件级，可诊断）。
 * 返回信号供调用方决定是否推前端提示。
 */
export function checkTranslationQuality(
  source: string,
  target: string,
  opts?: { participantId?: string; direction?: string; conversationId?: number },
): TranslationQualitySignal {
  const signal = evaluateTranslationQuality(source, target);
  if (signal.checked && signal.isPoorQuality) {
    logEvent({
      level: "warn",
      source: "translate",
      event: "translate.quality.poor",
      message: `同传译文疑似低质量：${signal.reason}`,
      detail: {
        participantId: opts?.participantId,
        direction: opts?.direction,
        conversationId: opts?.conversationId,
        probability: signal.probability,
        model: QUALITY_MODEL_META.modelType,
        testAccuracy: QUALITY_MODEL_META.testAccuracy,
        sourceLen: source.length,
        targetLen: target.length,
      },
    });
  }
  return signal;
}
