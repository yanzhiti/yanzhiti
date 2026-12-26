/**
 * model-context-limit 的单元测试 + 测试辅助导出。
 *
 * agent-context.test.ts 等文件会 import 本文件的 buildGguf / kvU32 来伪造
 * GGUF 文件（带 context_length 元数据），验证窗口钳制行为。
 */
import { describe, expect, test } from "bun:test";
import { rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import {
  clearContextLimitCache,
  clampContextWindow,
  clampCtxToModel,
  detectModelContextLimit,
} from "./model-context-limit";

// ---------------- 测试辅助：伪造 GGUF ----------------

export type GgufKv = {
  key: string;
  type: number;
  value: number | string | boolean | { elemType: number; values: (number | string)[] };
};

/** 造一个 u32 类型的 GGUF 元数据项（context_length 标准类型）。 */
export function kvU32(key: string, value: number): GgufKv {
  return { key, type: 4, value };
}

/** 造一个 u32 数组项（模拟 tokenizer.ggml.tokens 这类数组元数据）。 */
export function kvU32Array(key: string, values: number[]): GgufKv {
  return { key, type: 9, value: { elemType: 4, values } };
}

function writeU32(parts: Buffer[], v: number): void {
  const b = Buffer.alloc(4);
  b.writeUInt32LE(v >>> 0, 0);
  parts.push(b);
}
function writeU64(parts: Buffer[], v: number): void {
  const b = Buffer.alloc(8);
  b.writeUInt32LE(v >>> 0, 0);
  b.writeUInt32LE(0, 4);
  parts.push(b);
}
function writeString(parts: Buffer[], s: string): void {
  const bytes = Buffer.from(s, "utf8");
  writeU64(parts, bytes.length);
  parts.push(bytes);
}

/** 按 GGUF v3 头部格式拼出一个最小的合法 GGUF 文件（只有元数据，无张量）。 */
export function buildGguf(kvs: GgufKv[]): Buffer {
  const parts: Buffer[] = [Buffer.from("GGUF", "utf8")];
  writeU32(parts, 3); // version
  writeU64(parts, 0); // tensor_count
  writeU64(parts, kvs.length); // kv_count
  for (const kv of kvs) {
    writeString(parts, kv.key);
    writeU32(parts, kv.type);
    if (kv.type === 4) {
      writeU32(parts, Number(kv.value));
    } else if (kv.type === 10) {
      writeU64(parts, Number(kv.value));
    } else if (kv.type === 8) {
      writeString(parts, String(kv.value));
    } else if (kv.type === 9) {
      const arr = kv.value as { elemType: number; values: (number | string)[] };
      writeU32(parts, arr.elemType);
      writeU64(parts, arr.values.length);
      for (const v of arr.values) {
        if (arr.elemType === 8) writeString(parts, String(v));
        else writeU32(parts, Number(v));
      }
    } else {
      // 其它类型本测试不用；按需扩展。
      writeU32(parts, Number(kv.value));
    }
  }
  return Buffer.concat(parts);
}

// ---------------- 测试 ----------------

describe("detectModelContextLimit", () => {
  test("从 GGUF 头读 <arch>.context_length", () => {
    const file = join(tmpdir(), `yanzhiti-ctx-limit-${Date.now()}.gguf`);
    writeFileSync(file, buildGguf([kvU32("llama.context_length", 16384)]));
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(16384);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });

  test("非标准前缀的 context_length 也认（fallback）", () => {
    const file = join(tmpdir(), `yanzhiti-ctx-fb-${Date.now()}.gguf`);
    writeFileSync(file, buildGguf([kvU32("somearch.context_length", 8192)]));
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(8192);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });

  test("空路径 / 不存在路径探测不到，返回 null", () => {
    expect(detectModelContextLimit(null)).toBeNull();
    expect(detectModelContextLimit("")).toBeNull();
    expect(detectModelContextLimit(join(tmpdir(), "no-such-model.gguf"))).toBeNull();
  });
});

describe("clampContextWindow", () => {
  test("超过原生上限时钳下来", () => {
    expect(clampContextWindow(32768, 16384).value).toBe(16384);
    expect(clampContextWindow(32768, 16384).clamped).toBe(true);
  });

  test("低于原生上限时不往上抬", () => {
    expect(clampContextWindow(8192, 16384).value).toBe(8192);
    expect(clampContextWindow(8192, 16384).clamped).toBe(false);
  });

  test("探测不到（null）时放行", () => {
    expect(clampContextWindow(32768, null).value).toBe(32768);
    expect(clampContextWindow(32768, null).clamped).toBe(false);
  });
});

describe("clampCtxToModel", () => {
  test("探测到上限才钳，探测不到不动原值", () => {
    const file = join(tmpdir(), `yanzhiti-ctx-clamp-${Date.now()}.gguf`);
    writeFileSync(file, buildGguf([kvU32("llama.context_length", 16384)]));
    try {
      clearContextLimitCache();
      expect(clampCtxToModel(32768, file, "SERVER_CTX_SIZE")).toBe("16384");
      expect(clampCtxToModel(8192, file, "SERVER_CTX_SIZE")).toBe("8192");
      expect(clampCtxToModel(32768, null, "SERVER_CTX_SIZE")).toBe("32768");
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });
});

describe("detectModelContextLimit：视觉子编码器不污染主窗口", () => {
  const writeTmp = (kvs: ReturnType<typeof kvU32>[]) => {
    const file = join(tmpdir(), `yanzhiti-ctx-vl-${Date.now()}-${Math.random().toString(36).slice(2)}.gguf`);
    writeFileSync(file, buildGguf(kvs));
    return file;
  };

  test("clip.context_length=1024 在前、主模型 32768 在后 → 取主模型 32768", () => {
    const file = writeTmp([
      kvU32("clip.context_length", 1024),
      kvU32("lfm3.context_length", 32768),
    ]);
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(32768);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });

  test("只有视觉子编码器时仍返回它（兜底）", () => {
    const file = writeTmp([kvU32("vision.context_length", 2048)]);
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(2048);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });
});

describe("clampContextWindow：低于可信下限的探测值不采信", () => {
  test("误读成 1024 时不把用户设置的 32K 钳下去", () => {
    const r = clampContextWindow(32768, 1024);
    expect(r.value).toBe(32768);
    expect(r.clamped).toBe(false);
  });

  test("可信的原生上限仍照常钳制", () => {
    expect(clampContextWindow(32768, 8192).value).toBe(8192);
    expect(clampContextWindow(32768, 8192).clamped).toBe(true);
  });
});

describe("detectModelContextLimit：按 general.architecture 拼键（不硬编码架构名）", () => {
  test("任意架构：general.architecture=whatever + whatever.context_length 生效", () => {
    const file = join(tmpdir(), `yanzhiti-ctx-arch-${Date.now()}.gguf`);
    writeFileSync(
      file,
      buildGguf([
        { key: "general.architecture", type: 8, value: "future-arch-xyz" },
        kvU32("clip.context_length", 1024),
        kvU32("future-arch-xyz.context_length", 65536),
      ]),
    );
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(65536);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });

  test("没有 general.architecture 时取所有 context_length 的最大值", () => {
    const file = join(tmpdir(), `yanzhiti-ctx-max-${Date.now()}.gguf`);
    writeFileSync(
      file,
      buildGguf([kvU32("clip.context_length", 1024), kvU32("unknown.context_length", 16384)]),
    );
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(16384);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });
});

describe("detectModelContextLimit：数组元数据在前也继续扫描", () => {
  test("tokenizer 数组在 context_length 之前 → 仍能读到真实窗口", () => {
    const file = join(tmpdir(), `yanzhiti-ctx-arr-${Date.now()}.gguf`);
    writeFileSync(
      file,
      buildGguf([
        kvU32Array("tokenizer.ggml.tokens", [1, 2, 3, 4, 5]),
        { key: "general.architecture", type: 8, value: "lfm3" },
        kvU32("lfm3.context_length", 128000),
      ]),
    );
    try {
      clearContextLimitCache();
      expect(detectModelContextLimit(file)).toBe(128000);
    } finally {
      rmSync(file, { force: true });
      clearContextLimitCache();
    }
  });
});
