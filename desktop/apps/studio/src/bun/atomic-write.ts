/**
 * 原子写（tmp + fsync + replace）。
 *
 * 移植自 XINGZIERAI 的 `infra/io.py`：落盘分三步 —— 先写同目录临时文件、刷盘（fsync）、
 * 再 `rename` 到目标。rename 在同一文件系统上是原子操作，所以**要么旧文件完整、要么新文件完整**，
 * 绝不会出现"写一半崩了、目标文件变成半截"的中间态（普通 `writeFileSync` 没有这个保证）。
 *
 * 为什么同目录临时文件：跨文件系统 rename 会退化成 copy+delete，不再是原子的；
 * 同目录保证 rename 走的是元数据操作。这也是内核基线、技能文件这类"坏了比没有更糟"的写操作该走的路径。
 */
import { closeSync, fsyncSync, openSync, renameSync, unlinkSync, writeFileSync } from "node:fs";

/**
 * 原子写入文本到 `path`。任意一步失败都会抛错（调用方按"没写成功"处理），
 * 且失败时绝不留下半成品目标文件（临时文件在异常路径下尽量清理）。
 */
export function atomicWriteFile(
  path: string,
  content: string,
  encoding: BufferEncoding = "utf8",
): void {
  const tmp = `${path}.tmp-${process.pid}-${Date.now()}`;
  let fd = -1;
  try {
    writeFileSync(tmp, content, encoding);
    // 刷盘：把内核页缓存里的字节真正落盘，否则机器掉电时 rename 过去的可能是脏页。
    // 尽力而为 —— 某些环境（Windows 下临时目录被安全软件拦截 fsync）会返回 EPERM，
    // 此时退化为"仅原子 rename"：rename 本身仍保证目标文件要么旧要么新、不会半截，
    // 只是少了掉电后的持久性保证，正确性不受影响。
    fd = openSync(tmp, "r");
    try {
      fsyncSync(fd);
    } catch {
      // 忽略 fsync 失败（见上）
    }
  } finally {
    if (fd !== -1) closeSync(fd);
  }
  try {
    renameSync(tmp, path);
  } catch {
    // Windows 下目标文件存在且被占用时 rename 可能失败：先删目标再 rename 兜底。
    try {
      unlinkSync(path);
      renameSync(tmp, path);
    } catch (e) {
      try {
        // 兜底失败：清理临时文件，避免留下 .tmp 垃圾，至少没损坏目标文件。
        unlinkSync(tmp);
      } catch {
        // 清理也失败就随它去
      }
      throw e;
    }
  }
}
