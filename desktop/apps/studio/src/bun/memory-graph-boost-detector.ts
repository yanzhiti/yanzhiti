/**
 * 记忆图谱加分权重自适应 — 规则模型
 *
 * 替代 agent-memory-graph.ts 的固定 GRAPH_BOOST_PER_HIT=0.08 / GRAPH_BOOST_CAP=0.24 / GRAPH_EXPAND_MAX=5。
 *
 * 核心思路：查询命中实体时给记忆检索分加多少。不同图谱规模下最优值不同：
 * - 图谱大（三元组多）→ 每次命中加分小（命中实体多，不能过度放大）
 * - 图谱小 → 每次命中加分大（每次命中都很有意义）
 * - 图谱大 → 扩池上限高（更多关联可探索）
 * - 图谱小 → 扩池上限低（没那么多关联可找）
 *
 * 纯函数（每次检索调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_GRAPH_BOOST_PER_HIT = 0.08;
export const DEFAULT_GRAPH_BOOST_CAP = 0.24;
export const DEFAULT_GRAPH_EXPAND_MAX = 5;

export interface MemoryGraphBoostParams {
  boostPerHit: number;
  boostCap: number;
  expandMax: number;
}

/**
 * 获取自适应图谱加分参数。
 *
 * @param totalTriples 图谱中三元组总数
 */
export function getMemoryGraphBoostParams(totalTriples: number): MemoryGraphBoostParams {
  let boostPerHit = DEFAULT_GRAPH_BOOST_PER_HIT;
  let boostCap = DEFAULT_GRAPH_BOOST_CAP;
  let expandMax = DEFAULT_GRAPH_EXPAND_MAX;

  // 图谱大（>500 三元组）→ 每次命中加分小（命中实体多，不能过度放大）
  if (totalTriples > 500) {
    boostPerHit = 0.05;
    boostCap = 0.15;
  }

  // 图谱很大（>2000）→ 更保守
  if (totalTriples > 2000) {
    boostPerHit = 0.03;
    boostCap = 0.1;
    expandMax = 8;
  }

  // 图谱小（<50）→ 每次命中加分大（每次命中都很有意义）
  if (totalTriples < 50) {
    boostPerHit = 0.12;
    boostCap = 0.3;
  }

  // 图谱极小（<10）→ 更激进
  if (totalTriples < 10) {
    boostPerHit = 0.15;
    boostCap = 0.36;
    expandMax = 3;
  }

  // 图谱中等（100-500）→ 扩池上限提高
  if (totalTriples > 100 && totalTriples <= 500) {
    expandMax = 7;
  }

  return { boostPerHit, boostCap, expandMax };
}
