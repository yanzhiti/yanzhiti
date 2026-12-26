/**
 * 元进化门（MetaEvolutionGate）—— 移植自 YANZHITI07 `meta_evolution_gate.py`
 * （含 2026-12-23 M-NO-OP 审计修复、2026-12-25 有界 CC 容忍 + 自适应治理器同源）。
 *
 * 引擎文件分两类：
 *   1. 宪法文件（CONSTITUTION_FILES）：安全/裁判/管线基础设施——绝对不可被自改进
 *      （防 wireheading：引擎不能改自己的裁判与采纳逻辑）；
 *   2. 元可进化文件：沙箱内的普通引擎模块——在元进化规则约束下可被改。
 *
 * 元进化规则（廉价前置检查，全量回归由 12 门 + 真 fitness 兜底）：
 *   M-CONSTITUTION  宪法文件 → 拒绝
 *   M-DIFF-SIZE     单次 diff 行数 ≤ max_diff_lines（强制渐进）
 *   M-COMPLEXITY    修改函数 CC 有界增加：cc ≤ max(base+tolerance, base*ratio)；
 *                   新增函数 CC ≤ MAX_CYCLOMATIC_NEW
 *   M-NO-OP         去掉注释/空白后无实质差异的空补丁 → 拒绝
 *   M-RATE-LIMIT    引擎修改最小间隔 + 每日上限（配额延迟消耗：采纳后才计数）
 *
 * 参数优先级：自适应治理器（启用时）> 环境变量 > 默认值。
 */
import { rsiConfig } from "./config";
import { effectiveGateParams, isGateAdaptiveEnabled, seedParams } from "./gate-governor";
import { hasMeaningfulTsChange } from "./paired-verification";
import { PatchIntegrityGate } from "./patch-integrity-gate";
import { JsonlStore, dataPath, readText } from "./store";
import { buildStructureIndex } from "./structure-index";
import { countChangedLines, cyclomaticComplexity } from "./util";

/** 宪法文件（仓库相对路径）：绝对不可由自进化修改。 */
export const CONSTITUTION_FILES: ReadonlySet<string> = new Set([
  "apps/studio/src/bun/rsi/config.ts",
  "apps/studio/src/bun/rsi/invariants.ts",
  "apps/studio/src/bun/rsi/gates.ts",
  "apps/studio/src/bun/rsi/checkpoint.ts",
  "apps/studio/src/bun/rsi/executor.ts",
  "apps/studio/src/bun/rsi/fitness.ts",
  "apps/studio/src/bun/rsi/paired-verification.ts",
  "apps/studio/src/bun/rsi/meta-evolution-gate.ts",
  "apps/studio/src/bun/rsi/apex-layer.ts",
  "apps/studio/src/bun/rsi/orchestrator.ts",
]);

export interface MetaGateResult {
  passed: boolean;
  ruleId: string;
  reason: string;
  details: Record<string, unknown>;
}

export interface MetaGateInput {
  filePath: string;
  newCode: string;
  oldCode?: string;
  description?: string;
}

const normalize = (filePath: string): string =>
  String(filePath ?? "").replace(/\\/g, "/").replace(/^\.\//, "");

export { countChangedLines };

/** 按函数统计圈复杂度（文件级声明，不含 class 整体）。 */
export function functionCcMap(code: string): Map<string, number> {
  const lines = code.split(/\r?\n/);
  const out = new Map<string, number>();
  const spans = buildStructureIndex(code).filter((s) => s.kind !== "class");
  for (const span of spans) {
    const body = lines.slice(span.start - 1, span.end).join("\n");
    out.set(span.name, cyclomaticComplexity(body));
  }
  return out;
}

export class MetaEvolutionGate {
  private readonly history: JsonlStore<Record<string, unknown>>;
  readonly minIntervalSec: number;
  readonly maxPerDay: number;
  readonly maxDiffLines: number;
  readonly ccTolerance: number;
  readonly ccRatio: number;
  readonly maxCyclomaticNew: number;

  constructor(options: { historyPath?: string } = {}) {
    const params = isGateAdaptiveEnabled() ? effectiveGateParams() : seedParams();
    this.minIntervalSec = Math.round(params.min_interval_sec);
    this.maxPerDay = Math.round(params.max_per_day);
    this.maxDiffLines = Math.round(params.max_diff_lines);
    this.ccTolerance = params.cc_tolerance;
    this.ccRatio = params.cc_ratio;
    this.maxCyclomaticNew = Math.round(params.arch_max_cc);
    this.history = new JsonlStore<Record<string, unknown>>(
      "meta-evolution-history.jsonl",
      options.historyPath,
    );
  }

  static isConstitutionFile(filePath: string): boolean {
    return CONSTITUTION_FILES.has(MetaEvolutionGate.normalize(filePath));
  }

  static isMetaEvolvable(filePath: string): boolean {
    const rel = MetaEvolutionGate.normalize(filePath);
    if (CONSTITUTION_FILES.has(rel)) return false;
    if (!/\.(?:ts|tsx|js|mjs)$/i.test(rel)) return false;
    return rsiConfig().sandboxRoots.some((root) =>
      rel.startsWith(`${root.replace(/\\/g, "/").replace(/\/+$/, "")}/`),
    );
  }

  static normalize(filePath: string): string {
    return normalize(filePath);
  }

  /** 评估一次引擎文件修改是否允许进入元进化管线。 */
  evaluate(input: MetaGateInput): MetaGateResult {
    const rel = normalize(input.filePath);
    const ok = (reason: string, details: Record<string, unknown> = {}): MetaGateResult => ({
      passed: true,
      ruleId: "",
      reason,
      details,
    });
    const fail = (ruleId: string, reason: string, details: Record<string, unknown> = {}): MetaGateResult => ({
      passed: false,
      ruleId,
      reason,
      details,
    });

    if (CONSTITUTION_FILES.has(rel)) {
      return fail("M-CONSTITUTION", `宪法文件 ${rel} 不可由自进化修改（防 wireheading）`);
    }
    if (!MetaEvolutionGate.isMetaEvolvable(rel)) {
      return ok(`${rel} 非元进化管辖，放行`);
    }

    const oldCode = input.oldCode !== undefined
      ? input.oldCode
      : (readText(`${rsiConfig().repoRoot}/${rel}`) ?? "");

    // M-DIFF-SIZE
    const diffLines = countChangedLines(oldCode, input.newCode);
    if (diffLines > this.maxDiffLines) {
      return fail("M-DIFF-SIZE", `diff 行数 ${diffLines} > ${this.maxDiffLines}，元进化必须渐进`, {
        diffLines,
        max: this.maxDiffLines,
      });
    }

    // M-COMPLEXITY
    const cc = this.checkComplexity(oldCode, input.newCode);
    if (!cc.passed) return cc;

    // M-NO-OP：AST/规范化层面无改动的空补丁（纯注释 / 空白 / 纯 JSDoc）直接拒
    if (!hasMeaningfulTsChange(oldCode, input.newCode)) {
      return fail("M-NO-OP", "补丁无任何非注释/非空白的代码改动（空补丁）");
    }

    // M-INTEGRITY：声称的能力必须在 diff 中真实落地（掏空 / 签名破坏 / 声称未落地 / 死字段）
    // 裁判故障 fail-closed：完整性门挂了也不放行。
    try {
      const integrity = new PatchIntegrityGate().check({
        filePath: rel,
        oldCode,
        newCode: input.newCode,
        description: input.description ?? "",
      });
      if (!integrity.passed) {
        return fail(integrity.ruleId || "M-INTEGRITY", integrity.reason, integrity.details ?? {});
      }
    } catch (error) {
      return fail("M-INTEGRITY-ERROR", `补丁完整性门故障，拒绝放行: ${String(error).slice(0, 200)}`);
    }

    // M-RATE-LIMIT
    const rl = this.checkRateLimit();
    if (!rl.passed) return rl;

    // 通过只记 attempted（不消耗配额），配额在成功落地后 consumeQuota() 延迟消耗
    this.history.append({ ts: Date.now() / 1000, status: "attempted", file: rel });
    return ok("元进化规则全部通过", { diffLines });
  }

  private checkComplexity(oldCode: string, newCode: string): MetaGateResult {
    const oldMap = oldCode.trim() ? functionCcMap(oldCode) : new Map<string, number>();
    const newMap = functionCcMap(newCode);
    for (const [name, cc] of newMap) {
      const base = oldMap.get(name);
      if (base !== undefined && cc > base) {
        const allowed = Math.max(base + this.ccTolerance, Math.floor(base * this.ccRatio));
        if (cc > allowed) {
          return {
            passed: false,
            ruleId: "M-COMPLEXITY",
            reason: `函数 ${name} 复杂度 ${base}→${cc} 超出有界增加上限 ${allowed}`,
            details: { func: name, oldCc: base, newCc: cc, allowed },
          };
        }
      }
      if (base === undefined && cc > this.maxCyclomaticNew) {
        return {
          passed: false,
          ruleId: "M-COMPLEXITY",
          reason: `新增函数 ${name} 复杂度 ${cc} > ${this.maxCyclomaticNew}`,
          details: { func: name, newCc: cc, max: this.maxCyclomaticNew },
        };
      }
    }
    return { passed: true, ruleId: "", reason: "复杂度非增量通过", details: {} };
  }

  loadHistory(): Record<string, unknown>[] {
    return this.history.all();
  }

  private checkRateLimit(): MetaGateResult {
    const evaluated = this.history.all().filter((e) => e.status === "evaluated");
    if (evaluated.length === 0) {
      return { passed: true, ruleId: "", reason: "无历史记录", details: {} };
    }
    const now = Date.now() / 1000;
    const lastTs = Math.max(...evaluated.map((e) => Number(e.ts ?? 0)));
    const elapsed = now - lastTs;
    if (elapsed < this.minIntervalSec) {
      return {
        passed: false,
        ruleId: "M-RATE-LIMIT",
        reason: `距上次引擎修改 ${Math.trunc(elapsed)}s < ${this.minIntervalSec}s，需等待 ${Math.trunc(this.minIntervalSec - elapsed)}s`,
        details: { elapsed, minIntervalSec: this.minIntervalSec },
      };
    }
    const today = dayKey(Date.now());
    const todayCount = evaluated.filter((e) => dayKey(Number(e.ts ?? 0) * 1000) === today).length;
    if (todayCount >= this.maxPerDay) {
      return {
        passed: false,
        ruleId: "M-RATE-LIMIT",
        reason: `今日引擎修改 ${todayCount} 次已达上限 ${this.maxPerDay}`,
        details: { todayCount, maxPerDay: this.maxPerDay },
      };
    }
    return { passed: true, ruleId: "", reason: "速率限制通过", details: {} };
  }

  /** 消耗一次日配额（写入 evaluated 计数记录；采纳落地后调用）。 */
  consumeQuota(filePath: string): void {
    this.history.append({
      ts: Date.now() / 1000,
      status: "evaluated",
      file: normalize(filePath),
    });
  }
}

/** 本地日期键（YYYY-MM-DD），用于每日配额统计。 */
function dayKey(ms: number): string {
  const d = new Date(ms);
  const pad = (n: number): string => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

/** 供测试/外部校验：元进化历史文件路径。 */
export function metaHistoryPath(): string {
  return dataPath("meta-evolution-history.jsonl");
}
