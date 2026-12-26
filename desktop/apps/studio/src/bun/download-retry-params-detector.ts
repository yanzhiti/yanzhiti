/**
 * 模型56：下载重试参数自适应（规则模型，纯函数）。
 *
 * 替代 downloader.ts 固定 DEFAULT_PART_ATTEMPTS=3 / DEFAULT_ROUNDS=2。
 *
 * 特征：totalBytes（文件总字节大小，null 表示未知）。
 *
 * 规则：
 * - 大文件(>1GB)→分片重试5+整体轮数3（更多机会完成）
 * - 中文件(100MB-1GB)→默认3+2
 * - 小文件(10-100MB)→默认3+2
 * - 极小文件(<10MB)→分片重试2+整体轮数1（快速失败）
 * - 未知大小(null)→默认3+2
 */

export type DownloadRetryParams = {
  /** 分片重试次数。 */
  partAttempts: number;
  /** 整体重试轮数。 */
  rounds: number;
};

/**
 * 根据文件总大小返回自适应重试参数。
 *
 * @param totalBytes 文件总字节大小，null 表示未知
 * @returns 自适应重试参数
 */
export function getDownloadRetryParams(totalBytes: number | null): DownloadRetryParams {
  if (totalBytes == null) return { partAttempts: 3, rounds: 2 };
  if (totalBytes > 1024 * 1024 * 1024) return { partAttempts: 5, rounds: 3 };
  if (totalBytes < 10 * 1024 * 1024) return { partAttempts: 2, rounds: 1 };
  return { partAttempts: 3, rounds: 2 };
}
