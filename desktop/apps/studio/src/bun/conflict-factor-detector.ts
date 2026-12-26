/**
 * 记忆冲突解决因子模型 — 线性回归（8特征→2输出）
 *
 * 替代 memory-evolution.ts:82-83 的固定 CONFLICT_OLD_FACTOR=0.5 / CONFLICT_NEW_FACTOR=0.8。
 *
 * 小模型优势：
 * - 偏好冲突→低old(0.3)高new(0.9)，几乎完全替换
 * - 事实冲突→中old(0.5)高new(0.8)，部分覆盖
 * - 经验冲突→高old(0.7)中new(0.7)，两者并存
 * - 高权重记忆更抗冲突（old_factor 提高）
 * - 时间越久远，旧记忆越容易被替换（old_factor 降低）
 *
 * 训练: scripts/silence-detector/train_conflict_factor_model.py
 * MAE: old=0.024, new=0.022
 */

import type { MemoryCategory } from "../shared/memory";

const WEIGHTS_OLD = [
  -0.15429975819996203, 0.044721143627915835, 0.23950896590691334, -0.05625846781144129,
  0.12999214205271348, -0.04114387075204125, -0.06497323600244292, 0.022126885493027583,
];
const BIAS_OLD = 0.3917866504756993;

const WEIGHTS_NEW = [
  0.1532260426787199, 0.05372130598488254, -0.045036828363934744, 0.10300686272708953,
  0.10444447368594773, 0.08615025138620387, -0.10132297236265406, -0.021523180973464378,
];
const BIAS_NEW = 0.6893258111505898;

function extractFeatures(
  category: MemoryCategory,
  oldWeight: number,
  timeGapDays: number,
): number[] {
  const isPref = category === "preference" ? 1.0 : 0.0;
  const isFact = category === "fact" ? 1.0 : 0.0;
  const isExp = category === "experience" ? 1.0 : 0.0;
  const isSkill = category === "skill" ? 1.0 : 0.0;
  const wNorm = Math.min(oldWeight / 10.0, 1.0);
  const tNorm = Math.min(timeGapDays / 365.0, 1.0);
  return [isPref, isFact, isExp, isSkill, wNorm, tNorm, wNorm * tNorm, oldWeight > 5 ? 1.0 : 0.0];
}

/**
 * 预测记忆冲突解决因子。
 *
 * @param category     旧记忆的类别
 * @param oldWeight    旧记忆的权重
 * @param timeGapDays  旧记忆距今的天数
 * @returns { oldFactor, newFactor }
 */
export function predictConflictFactors(
  category: MemoryCategory,
  oldWeight: number,
  timeGapDays: number,
): { oldFactor: number; newFactor: number } {
  const features = extractFeatures(category, oldWeight, timeGapDays);
  const oldFactor = Math.max(
    0.1,
    Math.min(
      0.9,
      WEIGHTS_OLD.reduce((sum, w, j) => sum + w * features[j]!, BIAS_OLD),
    ),
  );
  const newFactor = Math.max(
    0.3,
    Math.min(
      0.95,
      WEIGHTS_NEW.reduce((sum, w, j) => sum + w * features[j]!, BIAS_NEW),
    ),
  );
  return { oldFactor, newFactor };
}
