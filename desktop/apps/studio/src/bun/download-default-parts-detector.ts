/**
 * 模型64：下载分片并发数自适应检测器
 *
 * 单文件并发连接数。大文件受益于更多并行连接（带宽利用率高），
 * 但 ModelScope 在 8 路以上偶发 500，因此上限保守 8。
 * 小文件不需要多连接（开销大于收益）。
 *
 * 特征：total = 文件总字节数
 * 规则模型（纯函数专家规则，零依赖）：
 *   total < 50MB  → 4（默认）
 *   total ≥ 50MB  → 5
 *   total ≥ 200MB → 6
 *   total ≥ 1GB   → 8（上限）
 */
export function detectDefaultParts(total: number): number {
  if (total >= 1024 ** 3) return 8;
  if (total >= 200 * 1024 ** 2) return 6;
  if (total >= 50 * 1024 ** 2) return 5;
  return 4;
}
