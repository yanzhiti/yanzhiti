/**
 * KB 三元组图谱加分权重自适应 — 规则模型
 *
 * 替代 kb-triples.ts 的固定 GRAPH_BOOST_PER_WEIGHT=0.06 / GRAPH_BOOST_CAP=0.18 / GRAPH_EXPAND_MAX=3。
 *
 * 核心思路：查询命中实体时给 KB 检索融合分加多少、扩池拉几个。不同图谱规模
 * 与命中密度下最优值不同：
 * - 三元组多 → 每次命中加分小（命中实体多，不能过度放大噪声）
 * - 三元组少 → 每次命中加分大（信号稀缺，每次命中都很有意义）
 * - 命中实体多 → 降低 cap（多个信号叠加已经够强，不需要单点再放大）
 * - 候选池大 → 扩池上限高（更多关联可探索）
 * - 候选池小 → 扩池上限低（池子本身就没几个，扩太多引入噪声）
 *
 * 纯函数（每次检索调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_KB_GRAPH_BOOST_PER_WEIGHT = 0.06;
export const DEFAULT_KB_GRAPH_BOOST_CAP = 0.18;
export const DEFAULT_KB_GRAPH_EXPAND_MAX = 3;

/** 钳位区间。 */
const MIN_PER_WEIGHT = 0.02;
const MAX_PER_WEIGHT = 0.2;
const MIN_CAP = 0.05;
const MAX_CAP = 0.4;
const MIN_EXPAND = 1;
const MAX_EXPAND = 8;

export interface KbGraphBoostParams {
  boostPerWeight: number;
  boostCap: number;
  expandMax: number;
}

/**
 * 获取自适应 KB 图谱加分参数。
 *
 * @param totalTriples 图谱中三元组总数（rows.length）
 * @param directHitCount 查询直接命中的实体数（direct.size）
 * @param poolSize 候选池大小（poolChunkIds.size）
 */
export function getKbGraphBoostParams(
  totalTriples: number,
  directHitCount: number,
  poolSize: number,
): KbGraphBoostParams {
  let boostPerWeight = DEFAULT_KB_GRAPH_BOOST_PER_WEIGHT;
  let boostCap = DEFAULT_KB_GRAPH_BOOST_CAP;
  let expandMax = DEFAULT_KB_GRAPH_EXPAND_MAX;

  // 三元组多（>500）→ 每次命中加分小（命中实体多，不能过度放大）
  if (totalTriples > 500) {
    boostPerWeight = 0.05;
    boostCap = 0.15;
  }

  // 三元组很多（>2000）→ 更保守
  if (totalTriples > 2000) {
    boostPerWeight = 0.04;
    boostCap = 0.12;
    expandMax = 4;
  }

  // 三元组少（<50）→ 每次命中加分大（信号稀缺，要够强）
  if (totalTriples < 50) {
    boostPerWeight = 0.1;
    boostCap = 0.25;
    expandMax = 2;
  }

  // 三元组极少（<10）→ 最激进
  if (totalTriples < 10) {
    boostPerWeight = 0.12;
    boostCap = 0.3;
    expandMax = 1;
  }

  // 命中实体多（>5）→ 降低 cap（多个信号叠加已经够强，单点不需要再放大）
  if (directHitCount > 5) {
    boostCap *= 0.8;
  }

  // 命中实体很少（1）→ 提高 cap（唯一信号要够强才能顶上来）
  if (directHitCount === 1) {
    boostCap *= 1.15;
  }

  // 候选池大（>50）→ 扩池上限提高（更多关联可探索）
  if (poolSize > 50) {
    expandMax += 1;
  }

  // 候选池小（<10）→ 扩池上限降低（池子本身就没几个，扩太多引入噪声）
  if (poolSize < 10) {
    expandMax = Math.max(MIN_EXPAND, expandMax - 1);
  }

  // 钳位
  boostPerWeight = Math.min(MAX_PER_WEIGHT, Math.max(MIN_PER_WEIGHT, boostPerWeight));
  boostCap = Math.min(MAX_CAP, Math.max(MIN_CAP, boostCap));
  expandMax = Math.min(MAX_EXPAND, Math.max(MIN_EXPAND, Math.round(expandMax)));

  return { boostPerWeight, boostCap, expandMax };
}
