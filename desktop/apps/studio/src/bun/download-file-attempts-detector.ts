/**
 * 模型62：文件级下载重试次数自适应检测器
 *
 * 下载失败后自动重试，FILE_ATTEMPTS 是文件级重试上限。大文件下载耗时长、
 * 投入多（已有部分数据），且断点续传使重试成本低，值得更多重试机会。
 *
 * 特征：fileSize = 任务已知字节数（未知时传 0）
 * 规则模型（纯函数专家规则，零依赖）：
 *   fileSize = 0 或 < 100MB → 2（默认）
 *   fileSize ≥ 100MB → 3
 *   fileSize ≥ 1GB → 4
 *   fileSize ≥ 5GB → 5（硬上限）
 */
export function detectFileAttempts(fileSize: number | null | undefined): number {
  const size = fileSize ?? 0;
  if (size >= 5 * 1024 ** 3) return 5;
  if (size >= 1024 ** 3) return 4;
  if (size >= 100 * 1024 ** 2) return 3;
  return 2;
}
