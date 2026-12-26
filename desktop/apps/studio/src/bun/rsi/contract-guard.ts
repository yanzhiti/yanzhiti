/**
 * 契约漂移守卫（ContractGuard，门 3.11）—— 移植自 YANZHITI07 `contract_guard.py`。
 *
 * 事故原型：`json_parser._layer1_strict_parse` 拆成单参 → 调用方传 4 参 →
 * 反思通道 100% TypeError 哑火 19 天；`import` 通过 ≠ 调用契约正确。
 *
 * 设计原则（与 07 一致）：
 *   1. 差分感知：只检查本次 diff 中签名变化的函数（存量问题不卡门）；
 *   2. 同文件硬拦：同文件内调用点参数个数 > 新签名可接纳数 → 必炸，拒绝；
 *   3. 跨文件只告警：同名方法可能是无关类，无类型信息时不硬拦；
 *   4. 设施故障放行：守卫自身异常不阻断进化（no_raise）。
 */
import { readdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { rsiConfig } from "./config";
import { extractFunctions } from "./patch-integrity-gate";
import { readText } from "./store";

export interface ContractGuardResult {
  ok: boolean;
  /** 同文件硬拦问题（issue → 拒绝）。 */
  issues: string[];
  /** 跨文件告警（只留证，不拦）。 */
  warnings: string[];
}

function callArities(code: string, name: string): number[] {
  const out: number[] = [];
  const re = new RegExp(`(?<![\\w$.])${name.replace(/\$/g, "\\$")}\\s*\\(([^()]*)\\)`, "g");
  for (const m of code.matchAll(re)) {
    const idx = m.index ?? 0;
    const lineStart = code.lastIndexOf("\n", idx) + 1;
    const line = code.slice(lineStart, idx);
    if (/\bfunction\s*$/.test(line) || /\b(?:const|let|var)\s+$/.test(line)) continue;
    const rest = code.slice(idx + m[0].length);
    if (/^\s*(?::[^={;]+)?\{/.test(rest) && !/^\s*[.,+\-)]/.test(rest)) continue;
    const raw = (m[1] ?? "").trim();
    if (!raw) out.push(0);
    else out.push(raw.split(",").filter((s) => s.trim()).length);
  }
  return out;
}

/** 在兄弟文件（同目录下其它沙箱源码）里找是否有对 `name(` 的调用（告警用）。 */
function crossFileCallers(filePath: string, name: string): string[] {
  const out: string[] = [];
  try {
    const cfg = rsiConfig();
    const dir = dirname(resolve(cfg.repoRoot, filePath));
    const selfBase = filePath.split("/").pop() ?? "";
    const re = new RegExp(`(?<![\\w$.])${name.replace(/\$/g, "\\$")}\\s*\\(`);
    for (const entry of readdirSync(dir)) {
      if (!/\.(?:ts|tsx)$/.test(entry) || entry === selfBase || /\.test\.tsx?$/.test(entry)) continue;
      const text = readText(resolve(dir, entry));
      if (text && re.test(text)) out.push(entry);
    }
  } catch {
    // no_raise
  }
  return out;
}

/**
 * 检查签名契约：只针对本次 diff 中参数形状变窄的函数。
 * `filePath` 为仓库相对路径（用于跨文件告警扫描）；缺省跳过跨文件扫描。
 */
export function checkSignatureContract(
  before: string,
  after: string,
  filePath?: string,
): ContractGuardResult {
  const issues: string[] = [];
  const warnings: string[] = [];
  try {
    const oldFns = extractFunctions(before);
    const newFns = extractFunctions(after);
    for (const [name, cur] of newFns) {
      const old = oldFns.get(name);
      if (!old) continue;
      if (old.params.join(",") === cur.params.join(",")) continue;
      const narrowed = old.params.some((p) => !cur.params.includes(p));
      if (!narrowed) continue;
      if (cur.params.some((p) => p.startsWith("..."))) continue;
      const arities = callArities(after, name);
      const bad = arities.filter((n) => n > cur.params.length);
      if (bad.length > 0) {
        issues.push(
          `${name}: 旧签名 (${old.params.join(", ")}) → 新签名 (${cur.params.join(", ")})，同文件仍有传 ${Math.max(...bad)} 个实参的调用点`,
        );
      }
      if (filePath) {
        const callers = crossFileCallers(filePath, name);
        if (callers.length > 0 && arities.length === 0) {
          warnings.push(`${name}: 签名变窄，兄弟文件出现同名调用（仅告警）: ${callers.slice(0, 4).join(", ")}`);
        }
      }
    }
  } catch {
    // 设施故障放行（no_raise）
  }
  return { ok: issues.length === 0, issues, warnings };
}