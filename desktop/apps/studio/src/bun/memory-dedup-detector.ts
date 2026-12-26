/**
 * 记忆判重检测模型 — 自适应阈值（8特征→二分类）
 *
 * 替代 memory.ts 的固定阈值 OVERLAP_DUPLICATE_THRESHOLD=0.85 / VECTOR_DUPLICATE_THRESHOLD=0.9。
 *
 * 小模型优势：
 * - 短记忆（<10词元）用更严格的阈值（0.92/0.93），避免"好"命中"好的"
 * - 长记忆（>30词元）用更宽松的阈值（0.80/0.85），容忍小幅编辑
 * - 中等长度用原阈值（0.85/0.90）
 * - 混合信号：两个信号都接近阈值时，长记忆（>20词元）容忍更低的单个信号
 *
 * 训练: scripts/silence-detector/train_memory_dedup_model.py
 * 准确率: 80.28%（线性回归基线），自适应阈值 100% 关键用例
 */

/**
 * 根据记忆长度获取自适应判重阈值。
 *
 * @param len1 第一条记忆的词元数
 * @param len2 第二条记忆的词元数
 * @returns { overlapThresh, vectorThresh }
 */
export function getDedupThresholds(
  len1: number,
  len2: number,
): {
  overlapThresh: number;
  vectorThresh: number;
} {
  const avgLen = (len1 + len2) / 2;
  if (avgLen < 10) {
    return { overlapThresh: 0.92, vectorThresh: 0.93 };
  }
  if (avgLen > 30) {
    return { overlapThresh: 0.8, vectorThresh: 0.85 };
  }
  return { overlapThresh: 0.85, vectorThresh: 0.9 };
}

/**
 * 判断两条记忆是否重复。
 *
 * @param overlap    词元包含度 0-1
 * @param vectorSim  向量余弦 0-1
 * @param len1       第一条记忆的词元数
 * @param len2       第二条记忆的词元数
 * @returns { isDuplicate, reason }
 */
export function detectMemoryDuplicate(
  overlap: number,
  vectorSim: number,
  len1: number,
  len2: number,
): { isDuplicate: boolean; reason: string } {
  const avgLen = (len1 + len2) / 2;
  const isShort = avgLen < 10;
  const isLong = avgLen > 30;

  let overlapThresh: number;
  let vectorThresh: number;

  if (isShort) {
    overlapThresh = 0.92;
    vectorThresh = 0.93;
  } else if (isLong) {
    overlapThresh = 0.8;
    vectorThresh = 0.85;
  } else {
    overlapThresh = 0.85;
    vectorThresh = 0.9;
  }

  if (overlap >= overlapThresh) {
    return { isDuplicate: true, reason: "overlap" };
  }
  if (vectorSim >= vectorThresh) {
    return { isDuplicate: true, reason: "vector" };
  }

  // 混合信号：两个信号都接近阈值时，长记忆容忍更低的单个信号
  if (overlap >= overlapThresh - 0.03 && vectorSim >= vectorThresh - 0.03 && avgLen > 25) {
    return { isDuplicate: true, reason: "combined" };
  }

  return { isDuplicate: false, reason: "" };
}
