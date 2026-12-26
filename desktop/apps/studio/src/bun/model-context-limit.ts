/**
 * 模型原生上下文上限探测与钳制。
 *
 * 为什么需要：本地推理服务在加载模型时，会按模型**训练时的原生窗口**限制
 * max-model-len / n_ctx（llama.cpp 读 GGUF 头 `<arch>.context_length`，
 * vLLM / SGLang 读 HF config.json 的 max_position_embeddings 等）。
 * 如果 Agent 这边用更大的窗口算 maxTokens 预算，pi-ai 的
 * `clampMaxTokensToContext`（window − prompt − 4096）会算出一个服务端根本装不下的
 * 输出预算，请求发出去必被拒 —— 用户看到的就是"上下文没满却一直失败"。
 * 所以配置窗口超过模型原生上限时，要按原生值钳下来，保持两边同口径。
 *
 * 探测是纯文件读取（GGUF 头 / config.json），失败一律返回 null = 放行，
 * 绝不抛错阻断启动。结果按路径 + mtime 缓存，避免每次算预算都读一遍几十 MB 的 GGUF 头。
 */
import { openSync, readSync, closeSync, statSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { logEvent } from "./app-log";

/**
 * GGUF 的通用上下文键：`<general.architecture>.context_length`。
 * 不维护架构白名单——GGUF 头部自带 `general.architecture`，按它拼键即可，
 * 任何新架构（lfm3 / gemma4 / 未来的模型）都无需改代码。
 */
const GGUF_ARCH_KEY = "general.architecture";
const GGUF_CONTEXT_SUFFIX = ".context_length";

/** HF config.json 里表示上下文长度的字段（按优先级）。 */
const CONFIG_CONTEXT_KEYS = [
  "max_position_embeddings",
  "n_positions",
  "max_sequence_length",
  "seq_len",
  "max_seq_len",
] as const;

type CacheEntry = { mtimeMs: number; size: number; value: number | null };
const detectCache = new Map<string, CacheEntry>();

/**
 * 探测模型原生上下文上限。
 *
 * @param path GGUF 文件路径，或 HF 仓库目录（含 config.json）；空 / null / 不存在返回 null。
 * @returns 原生上下文 token 数；探测不到返回 null（不代表模型不支持，只是没读到）。
 */
export function detectModelContextLimit(path: string | null | undefined): number | null {
  if (!path) return null;
  let st: ReturnType<typeof statSync>;
  try {
    st = statSync(path);
  } catch {
    return null;
  }

  const cached = detectCache.get(path);
  if (cached && cached.mtimeMs === st.mtimeMs && cached.size === st.size) return cached.value;

  let value: number | null = null;
  try {
    if (st.isDirectory()) {
      value = detectFromConfigDir(path);
    } else {
      value = detectFromGguf(path);
    }
  } catch {
    value = null;
  }
  detectCache.set(path, { mtimeMs: st.mtimeMs, size: st.size, value });
  return value;
}

/** 清空探测缓存（测试用 / 模型文件更新后）。 */
export function clearContextLimitCache(): void {
  detectCache.clear();
}

function detectFromConfigDir(dir: string): number | null {
  for (const name of ["config.json", "config.jsonc"]) {
    const file = join(dir, name);
    let text: string;
    try {
      text = readFileSync(file, "utf8");
    } catch {
      continue;
    }
    let obj: Record<string, unknown>;
    try {
      obj = JSON.parse(text.replace(/\/\/.*$/gm, "")) as Record<string, unknown>;
    } catch {
      continue;
    }
    for (const key of CONFIG_CONTEXT_KEYS) {
      const v = obj[key];
      if (typeof v === "number" && Number.isFinite(v) && v > 0) return Math.floor(v);
      if (typeof v === "string" && /^\d+$/.test(v) && Number(v) > 0) return Number(v);
    }
  }
  return null;
}

/** 从 GGUF 头部元数据读上下文长度：优先 `<general.architecture>.context_length`，
 *  没有再取所有 `*.context_length` 的最大值（不猜架构名、不排除任何前缀）。 */
function detectFromGguf(file: string): number | null {
  let fd = -1;
  try {
    fd = openSync(file, "r");
    const magic = Buffer.alloc(4);
    if (readSync(fd, magic, 0, 4, 0) !== 4 || magic.toString("utf8") !== "GGUF") return null;

    const cursor = { pos: 4 };
    const version = readU32(fd, cursor);
    if (version === null) return null;
    // GGUF v1/v2: tensor_count(u64) + kv_count(u64); v3 同样是 u64。
    const tensorCount = readU64(fd, cursor);
    const kvCount = readU64(fd, cursor);
    if (tensorCount === null || kvCount === null) return null;

    let arch: string | null = null;
    let archContext: number | null = null;
    let maxContext = 0;
    for (let i = 0; i < kvCount; i++) {
      const key = readString(fd, cursor);
      if (key === null) return null;
      const type = readU32(fd, cursor);
      if (type === null) return null;
      // 数组（tokenizer.ggml.tokens 等）常出现在 context 键之前。旧实现遇到数组直接
      // 返回 null → 整个探测失效。这里跳过数组继续扫描，不因为「不认识」就放弃。
      if (type === 9) {
        if (!skipGgufArray(fd, cursor)) return null;
        continue;
      }
      const val = readGgufValue(fd, cursor, type);
      if (val === undefined) return null;
      if (key === GGUF_ARCH_KEY && typeof val === "string" && val.trim()) {
        arch = val.trim();
        continue;
      }
      if (key.toLowerCase().endsWith(GGUF_CONTEXT_SUFFIX)) {
        if (typeof val === "number" && Number.isFinite(val) && val > 0) {
          const n = Math.floor(val);
          if (n > maxContext) maxContext = n;
          // 架构键可能在 context 键之后出现，所以先记下，循环结束再比对。
          if (arch && key === `${arch}${GGUF_CONTEXT_SUFFIX}`) archContext = n;
        }
      }
    }
    if (archContext !== null) return archContext;
    return maxContext > 0 ? maxContext : null;
  } finally {
    if (fd >= 0) closeSync(fd);
  }
}

type Cursor = { pos: number };

function readU32(fd: number, c: Cursor): number | null {
  const b = Buffer.alloc(4);
  if (readSync(fd, b, 0, 4, c.pos) !== 4) return null;
  c.pos += 4;
  return b.readUInt32LE(0);
}

function readU64(fd: number, c: Cursor): number | null {
  const b = Buffer.alloc(8);
  if (readSync(fd, b, 0, 8, c.pos) !== 8) return null;
  c.pos += 8;
  const lo = b.readUInt32LE(0);
  const hi = b.readUInt32LE(4);
  // 上下文计数不会超过 2^32，超过视为异常数据。
  if (hi !== 0) return null;
  return lo;
}

function readString(fd: number, c: Cursor): string | null {
  const len = readU64(fd, c);
  if (len === null || len > 1024 * 1024) return null;
  const b = Buffer.alloc(len);
  if (readSync(fd, b, 0, len, c.pos) !== len) return null;
  c.pos += len;
  return b.toString("utf8");
}

/** GGUF 元数据 value_type → 标量值。只关心数值型；string/bool 跳过。 */
function readGgufValue(fd: number, c: Cursor, type: number): number | string | boolean | null | undefined {
  switch (type) {
    case 0: { // u8
      const b = Buffer.alloc(1);
      if (readSync(fd, b, 0, 1, c.pos) !== 1) return undefined;
      c.pos += 1;
      return b.readUInt8(0);
    }
    case 1: { // i8
      const b = Buffer.alloc(1);
      if (readSync(fd, b, 0, 1, c.pos) !== 1) return undefined;
      c.pos += 1;
      return b.readInt8(0);
    }
    case 2: { // u16
      const b = Buffer.alloc(2);
      if (readSync(fd, b, 0, 2, c.pos) !== 2) return undefined;
      c.pos += 2;
      return b.readUInt16LE(0);
    }
    case 3: { // i16
      const b = Buffer.alloc(2);
      if (readSync(fd, b, 0, 2, c.pos) !== 2) return undefined;
      c.pos += 2;
      return b.readInt16LE(0);
    }
    case 4: return readU32(fd, c) ?? undefined; // u32
    case 5: { // i32
      const b = Buffer.alloc(4);
      if (readSync(fd, b, 0, 4, c.pos) !== 4) return undefined;
      c.pos += 4;
      return b.readInt32LE(0);
    }
    case 6: { // f32
      const b = Buffer.alloc(4);
      if (readSync(fd, b, 0, 4, c.pos) !== 4) return undefined;
      c.pos += 4;
      return b.readFloatLE(0);
    }
    case 7: { // bool
      const b = Buffer.alloc(1);
      if (readSync(fd, b, 0, 1, c.pos) !== 1) return undefined;
      c.pos += 1;
      return b.readUInt8(0) !== 0;
    }
    case 8: return readString(fd, c) ?? undefined; // string
    case 9: { // array —— 上下文长度不会是数组，跳过（无长度信息可安全跳过，直接终止解析）
      return undefined;
    }
    case 10: { // u64
      const b = Buffer.alloc(8);
      if (readSync(fd, b, 0, 8, c.pos) !== 8) return undefined;
      c.pos += 8;
      const lo = b.readUInt32LE(0);
      return lo;
    }
    case 11: { // i64
      const b = Buffer.alloc(8);
      if (readSync(fd, b, 0, 8, c.pos) !== 8) return undefined;
      c.pos += 8;
      return b.readInt32LE(0);
    }
    case 12: { // f64
      const b = Buffer.alloc(8);
      if (readSync(fd, b, 0, 8, c.pos) !== 8) return undefined;
      c.pos += 8;
      return b.readDoubleLE(0);
    }
    default:
      return undefined;
  }
}

/** 跳过 GGUF 数组：读元素类型 + 长度，再按元素类型逐个跳过（不分配字符串）。 */
function skipGgufArray(fd: number, c: Cursor): boolean {
  const elemType = readU32(fd, c);
  if (elemType === null) return false;
  const len = readU64(fd, c);
  if (len === null || len > 10_000_000) return false;
  for (let i = 0; i < len; i++) {
    if (!skipGgufScalar(fd, c, elemType)) return false;
  }
  return true;
}

/** 按 GGUF value_type 跳过单个值（只移动游标，不读内容）。 */
function skipGgufScalar(fd: number, c: Cursor, type: number): boolean {
  switch (type) {
    case 0: // u8
    case 1: // i8
    case 7: // bool
      c.pos += 1;
      return true;
    case 2: // u16
    case 3: // i16
      c.pos += 2;
      return true;
    case 4: // u32
    case 5: // i32
    case 6: // f32
      c.pos += 4;
      return true;
    case 10: // u64
    case 11: // i64
    case 12: // f64
      c.pos += 8;
      return true;
    case 8: {
      const len = readU64(fd, c);
      if (len === null || len > 100_000_000) return false;
      c.pos += len;
      return true;
    }
    case 9:
      return skipGgufArray(fd, c);
    default:
      return false;
  }
}

/** 钳制结果：value 是生效值，clamped 表示是否真的被钳过。 */
export type ClampedContext = { value: number; limit: number | null; clamped: boolean };

/**
 * 低于这个值的「原生上限」一律不采信。
 *
 * 实测坑：VL 模型的 GGUF 里，视觉子编码器会带 `clip.context_length = 1024`；
 * 一旦解析拿错键，就会把用户明确设置的 32K 窗口钳成 1024，报「超出上下文 6368 > 1024」。
 * 主语言模型的原生窗口几乎不可能 < 2048，所以低于它的探测值只当误读，按用户设置放行。
 */
export const MIN_TRUSTED_NATIVE_LIMIT = 2048;

/**
 * 把手动设置的窗口钳到模型原生上限：只降不升。
 *
 * @param base 手动设置值（非法时会由调用方回落到默认，这里只管正数）
 * @param limit detectModelContextLimit 的结果；null = 探测不到 → 原样放行
 */
export function clampContextWindow(base: number, limit: number | null): ClampedContext {
  if (limit === null || !Number.isFinite(limit) || limit <= 0) {
    return { value: base, limit: null, clamped: false };
  }
  if (limit < MIN_TRUSTED_NATIVE_LIMIT) {
    // 低于可信下限：视为误读（视觉/音频子编码器），不钳制用户显式设置的窗口。
    return { value: base, limit, clamped: false };
  }
  if (base > limit) return { value: limit, limit, clamped: true };
  return { value: base, limit, clamped: false };
}

/**
 * 推理服务启动参数版钳制：探测到原生上限且请求值超过它时钳下来并记日志。
 *
 * @param requested 配置里的窗口值（llama n_ctx / vLLM max-model-len / SGLang context-length）
 * @param path 运行时加载的模型路径（GGUF 文件或 HF 目录）；null = 不探测
 * @param keyName 设置项名，仅用于日志定位（如 "VLLM_MAX_MODEL_LEN"）
 */
export function clampCtxToModel(requested: number, path: string | null, keyName: string): string {
  const limit = detectModelContextLimit(path);
  const result = clampContextWindow(requested, limit);
  if (result.clamped) {
    logEvent({
      level: "info",
      source: "app",
      event: "model.context.clamped",
      message: `${keyName} ${requested} 超过模型原生上限 ${limit}，已钳制为 ${limit}`,
      detail: { keyName, requested, limit, effective: result.value, path },
    });
  }
  return String(result.value);
}
