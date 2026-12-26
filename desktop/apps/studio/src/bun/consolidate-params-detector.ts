/**
 * 模型71：记忆整合参数自适应检测器
 *
 * 记忆去重整合是 O(n²) 但有倒排索引优化。固定 scan=2000 导致大记忆库
 * （>2000条）永不整合，近似重复无限积累。随记忆数放宽扫描上限。
 *
 * 特征：memoryCount = 当前活跃记忆条数
 * 规则模型（纯函数专家规则，零依赖）：
 *   scanLimit:
 *     memoryCount < 2000 → 2000（默认）
 *     memoryCount ≥ 2000 → 4000
 *     memoryCount ≥ 4000 → 8000
 *     memoryCount ≥ 8000 → 10000（硬上限）
 *   candidateLimit:
 *     memoryCount < 2000 → 200（默认）
 *     memoryCount ≥ 2000 → 300
 *     memoryCount ≥ 5000 → 400
 *     memoryCount ≥ 8000 → 500（硬上限）
 */
export function detectConsolidateParams(memoryCount: number): {
  scanLimit: number;
  candidateLimit: number;
} {
  const scanLimit =
    memoryCount >= 8000 ? 10000 : memoryCount >= 4000 ? 8000 : memoryCount >= 2000 ? 4000 : 2000;
  const candidateLimit =
    memoryCount >= 8000 ? 500 : memoryCount >= 5000 ? 400 : memoryCount >= 2000 ? 300 : 200;
  return { scanLimit, candidateLimit };
}
