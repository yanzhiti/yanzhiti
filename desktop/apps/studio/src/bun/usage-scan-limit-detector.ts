/**
 * 模型100：快照仓库扫描文件数上限检测器（规则模型）
 *
 * 替代 agent-snapshots.ts 的固定 USAGE_SCAN_LIMIT=20_000。
 *
 * 扫描影子 git 仓库目录计算占用时，文件数上限取决于快照轮数：
 * 更多轮数 → 更多 git 对象 → 需要更高上限才能不截断。
 */

const BASE = 20_000;
const CAP = 50_000;
const PER_TURN = 1_000;

export function detectUsageScanLimit(turns: number): number {
  return Math.min(BASE + turns * PER_TURN, CAP);
}
