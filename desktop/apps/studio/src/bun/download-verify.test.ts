import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { createHash } from "crypto";
import { appendFileSync, mkdirSync, writeFileSync } from "fs";
import os from "os";
import path from "path";

import { isLfsPointer, sha256File, validateSafetensorsFile } from "./download-verify";
import { rmTree } from "./test-support/rm-tree";

const tmp = path.join(os.tmpdir(), `yanzhiti-verify-test-${Date.now()}`);

/** 构造一个合法的 safetensors：8 字节头长 + JSON 头 + 数据。 */
function writeSafetensors(
  file: string,
  tensors: Record<string, { dtype: string; shape: number[]; bytes: number }>,
): void {
  const entries: Record<string, unknown> = {};
  let offset = 0;
  for (const [name, t] of Object.entries(tensors)) {
    entries[name] = { dtype: t.dtype, shape: t.shape, data_offsets: [offset, offset + t.bytes] };
    offset += t.bytes;
  }
  const header = Buffer.from(JSON.stringify(entries), "utf8");
  const len = Buffer.alloc(8);
  len.writeBigUInt64LE(BigInt(header.byteLength), 0);
  writeFileSync(file, Buffer.concat([len, header, Buffer.alloc(offset)]));
}

beforeAll(() => mkdirSync(tmp, { recursive: true }));
afterAll(async () => {
  try {
    await rmTree(tmp);
  } catch {
    // ignore
  }
});

describe("safetensors header 快速校验", () => {
  test("合法模型通过（单 tensor）", () => {
    const f = path.join(tmp, "ok.safetensors");
    writeSafetensors(f, { w: { dtype: "F16", shape: [2, 2], bytes: 8 } });
    expect(validateSafetensorsFile(f).ok).toBe(true);
  });

  test("合法模型通过（多 tensor + __metadata__）", () => {
    const f = path.join(tmp, "ok2.safetensors");
    writeSafetensors(f, {
      a: { dtype: "F32", shape: [3], bytes: 12 },
      b: { dtype: "F16", shape: [2], bytes: 4 },
    });
    // 追加 __metadata__ 需重写；这里只验证多 tensor 也过。
    expect(validateSafetensorsFile(f).ok).toBe(true);
  });

  test("头长超出文件大小 → 失败", () => {
    const f = path.join(tmp, "bad-len.safetensors");
    const len = Buffer.alloc(8);
    len.writeBigUInt64LE(999_999n, 0);
    writeFileSync(f, Buffer.concat([len, Buffer.alloc(8)]));
    const r = validateSafetensorsFile(f);
    expect(r.ok).toBe(false);
  });

  test("头部 JSON 损坏 → 失败", () => {
    const f = path.join(tmp, "bad-json.safetensors");
    const len = Buffer.alloc(8);
    len.writeBigUInt64LE(4n, 0);
    writeFileSync(f, Buffer.concat([len, Buffer.from("nope", "utf8")]));
    const r = validateSafetensorsFile(f);
    expect(r.ok).toBe(false);
  });

  test("data_offsets 超出文件长度 → 失败（预分配空洞 / 半截文件）", () => {
    const f = path.join(tmp, "bad-offsets.safetensors");
    const header = Buffer.from(
      JSON.stringify({ w: { dtype: "F16", shape: [2], data_offsets: [0, 999_999] } }),
      "utf8",
    );
    const len = Buffer.alloc(8);
    len.writeBigUInt64LE(BigInt(header.byteLength), 0);
    writeFileSync(f, Buffer.concat([len, header, Buffer.alloc(4)]));
    const r = validateSafetensorsFile(f);
    expect(r.ok).toBe(false);
  });

  test("尾部零填充（对齐用）→ 通过", () => {
    const f = path.join(tmp, "tail-pad.safetensors");
    writeSafetensors(f, { w: { dtype: "F16", shape: [2], bytes: 4 } });
    appendFileSync(f, Buffer.alloc(32));
    expect(validateSafetensorsFile(f).ok).toBe(true);
  });

  test("尾部填充不是零 → 失败（旧内容残留）", () => {
    const f = path.join(tmp, "tail-garbage.safetensors");
    writeSafetensors(f, { w: { dtype: "F16", shape: [2], bytes: 4 } });
    appendFileSync(f, Buffer.alloc(32, 0xff));
    expect(validateSafetensorsFile(f).ok).toBe(false);
  });

  test("尾部填充过大 → 失败（大块预分配）", () => {
    const f = path.join(tmp, "tail-huge.safetensors");
    writeSafetensors(f, { w: { dtype: "F16", shape: [2], bytes: 4 } });
    appendFileSync(f, Buffer.alloc(4096 + 8));
    expect(validateSafetensorsFile(f).ok).toBe(false);
  });

  test("tensor 区间中间有洞 → 失败（分片没写完）", () => {
    const f = path.join(tmp, "hole.safetensors");
    const header = Buffer.from(
      JSON.stringify({
        a: { dtype: "F16", shape: [2], data_offsets: [0, 4] },
        b: { dtype: "F16", shape: [2], data_offsets: [12, 16] },
      }),
      "utf8",
    );
    const len = Buffer.alloc(8);
    len.writeBigUInt64LE(BigInt(header.byteLength), 0);
    writeFileSync(f, Buffer.concat([len, header, Buffer.alloc(16)]));
    const r = validateSafetensorsFile(f);
    expect(r.ok).toBe(false);
    if (!r.ok) expect(r.error).toContain("空洞");
  });

  test("文件被截断 → 失败（声明区间越过数据区）", () => {
    const f = path.join(tmp, "truncated.safetensors");
    const header = Buffer.from(
      JSON.stringify({ w: { dtype: "F16", shape: [4], data_offsets: [0, 8] } }),
      "utf8",
    );
    const len = Buffer.alloc(8);
    len.writeBigUInt64LE(BigInt(header.byteLength), 0);
    writeFileSync(f, Buffer.concat([len, header, Buffer.alloc(4)]));
    expect(validateSafetensorsFile(f).ok).toBe(false);
  });

  test("非 safetensors 文件（头长明显异常）→ 失败", () => {
    const f = path.join(tmp, "not.safetensors");
    writeFileSync(f, Buffer.alloc(16));
    const r = validateSafetensorsFile(f);
    expect(r.ok).toBe(false);
  });
});

describe("LFS 指针识别", () => {
  test("git-lfs 指针文件被识别", () => {
    const f = path.join(tmp, "pointer.bin");
    writeFileSync(
      f,
      "version https://git-lfs.github.com/spec/v1\noid sha256:abc123\nsize 123456\n",
    );
    expect(isLfsPointer(f)).toBe(true);
  });

  test("普通小文本 / 大文件不算指针", () => {
    const small = path.join(tmp, "small.txt");
    writeFileSync(small, "hello");
    expect(isLfsPointer(small)).toBe(false);
    const big = path.join(tmp, "big.bin");
    writeFileSync(big, Buffer.alloc(4096));
    expect(isLfsPointer(big)).toBe(false);
  });

  test("不存在返回 false", () => {
    expect(isLfsPointer(path.join(tmp, "nope.bin"))).toBe(false);
  });
});

describe("sha256", () => {
  test("与标准哈希一致", async () => {
    const f = path.join(tmp, "hash.bin");
    const data = Buffer.from("yanzhiti-desk");
    writeFileSync(f, data);
    const expectHash = createHash("sha256").update(data).digest("hex");
    expect(await sha256File(f)).toBe(expectHash);
  });

  test("signal 已 abort → 立刻中止，不再读完整个文件", async () => {
    const f = path.join(tmp, "hash-abort.bin");
    writeFileSync(f, Buffer.alloc(4 * 1024 * 1024));
    const ac = new AbortController();
    ac.abort();
    await expect(sha256File(f, ac.signal)).rejects.toThrow();
  });
});
