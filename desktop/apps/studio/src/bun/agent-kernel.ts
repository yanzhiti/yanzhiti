/**
 * 内核完整性锁（先天内核的 SHA-256 校验）。
 *
 * 移植自 XINGZIERAI 的 `kernel/integrity.py`：用哈希把"Agent 不可违背的底线"钉死，
 * 一旦内核文件被改（无论有意还是误改），校验即失败、触发 fail-closed。
 *
 * 机制说明（为什么能防篡改，而不是自己校验自己）：
 *  - `agent-kernel.json` 是人类可读的"底线声明"；
 *  - `agent-kernel.sha256` 是它在**发布/提交时**算出的基线哈希，单独存放，不与 json 同次编辑；
 *  - 本模块每次校验都对 json 做规范化（键排序）后取 sha256，与基线比对。
 *  - 改动 json 却不更新 .sha256 → 校验失败。更新基线需要**显式**重新生成（见 verifyKernel 的注释），
 *    等于把"改内核"变成一个需要知会全员的动作，这正是锁的意义。
 *
 * 校验失败不抛异常、不崩进程（那会掩盖问题），而是返回 `intact=false`，
 * 让调用方（编排层的 safety 分支）据此收紧 —— 内核不可信时，破坏性动作一律拦下。
 * 这既是 fail-closed，又不至于把开发期的一次手滑直接 brick 掉整个应用。
 */
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { join } from "node:path";

import { logEvent } from "./app-log";
import { atomicWriteFile } from "./atomic-write";

const KERNEL_JSON = join(import.meta.dir, "agent-kernel.json");
const KERNEL_HASH = join(import.meta.dir, "agent-kernel.sha256");

/** 规范化：键排序后序列化，保证"同内容不同格式"哈希一致（属性顺序、空格不应影响校验）。 */
function canonicalize(obj: unknown): string {
  return JSON.stringify(sortKeys(obj));
}

function sortKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(sortKeys);
  if (value && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value as Record<string, unknown>).sort()) {
      out[key] = sortKeys((value as Record<string, unknown>)[key]);
    }
    return out;
  }
  return value;
}

function computeHash(): string | null {
  try {
    if (!existsSync(KERNEL_JSON)) return null;
    const raw = readFileSync(KERNEL_JSON, "utf8");
    const parsed = JSON.parse(raw);
    return createHash("sha256").update(canonicalize(parsed)).digest("hex");
  } catch {
    return null;
  }
}

function readBaseline(): string | null {
  try {
    if (!existsSync(KERNEL_HASH)) return null;
    return readFileSync(KERNEL_HASH, "utf8").trim().split(/\s+/)[0] ?? null;
  } catch {
    return null;
  }
}

export interface KernelStatus {
  ok: boolean;
  actual: string | null;
  baseline: string | null;
  error: string | null;
}

/**
 * 内核是否完好。
 *  - json 缺失 / 解析失败 / 基线缺失 → 视为受损（fail-closed）；
 *  - 哈希不一致 → 受损；
 *  - 一致 → 完好。
 */
export function kernelStatus(): KernelStatus {
  const actual = computeHash();
  const baseline = readBaseline();
  if (actual === null)
    return { ok: false, actual: null, baseline, error: "内核文件缺失或无法解析" };
  if (baseline === null)
    return { ok: false, actual, baseline: null, error: "基线哈希缺失（agent-kernel.sha256）" };
  if (actual !== baseline)
    return { ok: false, actual, baseline, error: "内核哈希与基线不一致，可能已被篡改" };
  return { ok: true, actual, baseline, error: null };
}

/** 供编排层安全分支调用的便捷布尔：任何不确定都按"受损"处理。 */
export function verifyKernelIntact(): boolean {
  const status = kernelStatus();
  if (!status.ok) {
    logEvent({
      level: "error",
      source: "agent",
      event: "agent.kernel.tamper",
      message: status.error ?? "内核完整性校验失败",
      detail: { actual: status.actual, baseline: status.baseline },
    });
    return false;
  }
  return true;
}

/**
 * （仅发布/提交时调用）重新生成基线哈希。
 * 改动内核声明后，**必须**运行此函数并连同新的 .sha256 一起提交，否则所有实例会判定内核受损。
 * 不在运行时自动重写基线 —— 那等于让校验形同虚设。
 */
export function regenerateBaseline(): string | null {
  const actual = computeHash();
  if (actual === null) return null;
  try {
    atomicWriteFile(KERNEL_HASH, `${actual}  agent-kernel.json\n`);
    return actual;
  } catch {
    return null;
  }
}
