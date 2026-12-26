import { createHash } from "crypto";
import { closeSync, openSync, readSync, statSync } from "fs";

/**
 * 下载完成后的本地内容校验工具。
 *
 * 设计原则：只做「便宜且能证明结构完整」的检查，不做无条件全量 hash。
 * - safetensors：读 8 字节头长 + JSON 头，校验偏移不越过文件末尾（几十 KB，毫秒级）；
 * - git-lfs 指针：几百字节，直接看文件头；
 * - sha256：只有远端真的提供了期望值（LFS oid / catalog 元数据）时才全量读，
 *   否则调用方应记录「未提供校验源」而不是白白花几分钟算一遍。
 */

export type VerifyResult = { ok: true } | { ok: false; error: string };

/** safetensors 头部允许的最大长度，防止坏文件/恶意文件让主进程读进几百 MB。 */
const MAX_HEADER_BYTES = 10 * 1024 * 1024;

/** 尾部 padding 的允许上限与对齐粒度（有些写出器会补到 8/4096 字节边界）。 */
const MAX_TAIL_PADDING = 4096;
const PADDING_ALIGN = 8;

/** 判断文件是不是未 smudge 的 git-lfs 指针（百字节级、以 version 行开头）。 */
export function isLfsPointer(file: string): boolean {
  try {
    const size = statSync(file).size;
    if (size <= 0 || size > 1024) return false;
    const fd = openSync(file, "r");
    try {
      const buf = Buffer.alloc(64);
      const n = readSync(fd, buf, 0, buf.byteLength, 0);
      return buf.subarray(0, n).toString("utf8").startsWith("version https://git-lfs");
    } finally {
      closeSync(fd);
    }
  } catch {
    return false;
  }
}

/**
 * 快速校验 safetensors：8 字节小端头长 + JSON 头 + 数据区。
 * 不读数据区本身，只确认结构自洽、偏移不越界、tensor 区间连续覆盖（无中间空洞），
 * 尾部允许小段零填充（≤4096 且 8 字节对齐），拒绝截断与预分配残留。
 */
export function validateSafetensorsFile(file: string): VerifyResult {
  let fd: number | null = null;
  try {
    const size = statSync(file).size;
    if (size < 8) return { ok: false, error: `文件过小（${size} 字节）` };
    fd = openSync(file, "r");
    const lenBuf = Buffer.alloc(8);
    readSync(fd, lenBuf, 0, 8, 0);
    const headerLen = Number(lenBuf.readBigUInt64LE(0));
    if (!Number.isSafeInteger(headerLen) || headerLen <= 0) {
      return { ok: false, error: `头长度非法（${headerLen}）` };
    }
    if (headerLen > MAX_HEADER_BYTES) {
      return { ok: false, error: `头长度过大（${headerLen}）` };
    }
    if (8 + headerLen > size) {
      return { ok: false, error: `头长度 ${headerLen} 超出文件长度 ${size}` };
    }
    const headerBuf = Buffer.alloc(headerLen);
    const read = readSync(fd, headerBuf, 0, headerLen, 8);
    if (read !== headerLen) {
      return { ok: false, error: "头部读取不完整" };
    }
    let parsed: unknown;
    try {
      parsed = JSON.parse(headerBuf.toString("utf8"));
    } catch {
      return { ok: false, error: "头部不是合法 JSON" };
    }
    if (parsed == null || typeof parsed !== "object" || Array.isArray(parsed)) {
      return { ok: false, error: "头部不是对象" };
    }
    const dataLen = size - 8 - headerLen;
    const intervals: Array<{ name: string; start: number; end: number }> = [];
    for (const [name, value] of Object.entries(parsed as Record<string, unknown>)) {
      if (name === "__metadata__") continue;
      if (value == null || typeof value !== "object") {
        return { ok: false, error: `tensor ${name} 不是对象` };
      }
      const t = value as { dtype?: unknown; shape?: unknown; data_offsets?: unknown };
      if (typeof t.dtype !== "string" || !Array.isArray(t.shape)) {
        return { ok: false, error: `tensor ${name} 缺少 dtype/shape` };
      }
      if (
        !Array.isArray(t.data_offsets) ||
        t.data_offsets.length !== 2 ||
        typeof t.data_offsets[0] !== "number" ||
        typeof t.data_offsets[1] !== "number"
      ) {
        return { ok: false, error: `tensor ${name} 的 data_offsets 非法` };
      }
      const [start, end] = t.data_offsets as [number, number];
      if (start < 0 || end < start || end > dataLen) {
        return { ok: false, error: `tensor ${name} 偏移越界（${start}-${end}/${dataLen}）` };
      }
      intervals.push({ name, start, end });
    }
    // tensor 区间必须首尾相接：中间有洞 = 预分配未写完，重叠 = 头部损坏。
    intervals.sort((a, b) => a.start - b.start || a.end - b.end);
    let cursor = 0;
    for (const t of intervals) {
      if (t.start > cursor) {
        return { ok: false, error: `tensor ${t.name} 前存在数据空洞（${cursor}-${t.start}）` };
      }
      if (t.start < cursor) {
        return { ok: false, error: `tensor ${t.name} 与前一个 tensor 区间重叠` };
      }
      cursor = t.end;
    }
    // 尾部允许少量零填充（对齐用），但拒绝大块预分配 / 旧内容残留 / 截断。
    const padding = dataLen - cursor;
    if (padding > 0) {
      if (padding > MAX_TAIL_PADDING || padding % PADDING_ALIGN !== 0) {
        return {
          ok: false,
          error: `尾部填充非法（${padding} 字节，需 8 字节对齐且 ≤ ${MAX_TAIL_PADDING}）`,
        };
      }
      const pad = Buffer.alloc(padding);
      const n = readSync(fd, pad, 0, padding, 8 + headerLen + cursor);
      if (n !== padding) return { ok: false, error: "尾部填充读取不完整" };
      if (pad.some((b) => b !== 0)) return { ok: false, error: "尾部填充不是零" };
    }
    return { ok: true };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  } finally {
    if (fd != null) {
      try {
        closeSync(fd);
      } catch {
        // ignore
      }
    }
  }
}

/** 流式 sha256（只在拿到远端期望值时调用）。signal 取消时立刻抛出，不等整文件读完。 */
export async function sha256File(file: string, signal?: AbortSignal): Promise<string> {
  const hasher = createHash("sha256");
  const reader = Bun.file(file).stream().getReader();
  const aborted = () => new DOMException("Aborted", "AbortError");
  try {
    for (;;) {
      // 每块检查一次：几 GB 的权重取消时不必等当前文件算完。
      if (signal?.aborted) throw aborted();
      const { done, value } = await reader.read();
      if (done) break;
      if (value) hasher.update(value);
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // ignore
    }
  }
  return hasher.digest("hex");
}
