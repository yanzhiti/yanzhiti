/**
 * 模型51：下载器刷新缓冲大小自适应（规则模型，纯函数）。
 *
 * 替代 downloader.ts 固定 FLUSH_CHUNK_BYTES=4MB。
 *
 * 特征：partSize（当前分片字节大小）。
 *
 * 规则：
 * - 分片>100MB→8MB缓冲（减少 syscall 次数）
 * - 分片10-100MB→4MB缓冲（默认）
 * - 分片1-10MB→1MB缓冲（不浪费内存）
 * - 分片<1MB→256KB缓冲
 */

/**
 * 根据分片大小返回自适应刷新缓冲大小。
 *
 * @param partSize 当前分片字节大小
 * @returns 刷新缓冲字节大小
 */
export function getFlushChunkBytes(partSize: number): number {
  if (partSize > 100 * 1024 * 1024) {
    return 8 * 1024 * 1024;
  }
  if (partSize > 10 * 1024 * 1024) {
    return 4 * 1024 * 1024;
  }
  if (partSize >= 1024 * 1024) {
    return 1 * 1024 * 1024;
  }
  return 256 * 1024;
}
