/**
 * 反事实回放审计（Replay Audit）—— 本仓原创新增能力（YANZHITI07 没有对应模块）。
 *
 * 要回答的问题：07 日志里那句「是不是门限太死了？」—— 靠人工猜或逐个调参试错太慢。
 * 本模块对归档里的**历史拒绝**做反事实回放：
 *   逐条解析被拒时各门给出的结构化数字（diff 行数 / 圈复杂度 before→after），
 *   再问一句「如果当时把某个可调阈值放宽到多少，这条本来能不能过？」
 *   汇总出「最值得放宽的参数 / 能多放行几条 / 建议放到多少」。
 *
 * 定位：**只读诊断，绝不自动改阈值**——真正调参仍归 GateGovernor（证据驱动、有界可逆）。
 * 输出供 CLI `yanzhiti rsi audit` 与人工决策参考。
 */
import { BOUNDS, type GovernorParams } from "./gate-governor";
import type { ArchiveEntry } from "./types";

export interface RejectionMetrics {
  diffLines?: number;
  ccBefore?: number;
  ccAfter?: number;
  ccAllowed?: number;
  rateLimited?: boolean;
}

/** 从某条归档的失败门文案里解析结构化数字（与 gates/meta 门文案同源）。 */
export function parseRejectionMetrics(entry: ArchiveEntry): RejectionMetrics {
  const out: RejectionMetrics = {};
  for (const gate of entry.gates ?? []) {
    if (gate.ok) continue;
    const reason = gate.reason ?? "";
    if (gate.name === "G6-diff-limit" || gate.name === "M-DIFF-SIZE") {
      const m = /(?:变动|diff 行数)\s*(\d+)/.exec(reason);
      if (m) out.diffLines = Number(m[1]);
    }
    if (gate.name === "G7-complexity" || gate.name === "M-COMPLEXITY") {
      const m = /(?:圈复杂度|复杂度)\s*(\d+)→(\d+)/.exec(reason);
      if (m) {
        out.ccBefore = Number(m[1]);
        out.ccAfter = Number(m[2]);
      }
      const a = /有界增加上限\s*(\d+)/.exec(reason);
      if (a) out.ccAllowed = Number(a[1]);
    }
    if (gate.name === "M-RATE-LIMIT") out.rateLimited = true;
  }
  return out;
}

export interface Counterfactual {
  param: "max_diff_lines" | "cc_tolerance";
  current: number;
  /** 至少放宽到多少才够（可被超过）。 */
  needed: number;
  /** 窗口内可因此转为「不再被这道门拦」的拒绝条数（不是保证最终采纳）。 */
  unlockable: number;
  targets: string[];
}

export interface AuditReport {
  window: number;
  considered: number;
  rejected: number;
  byGate: Record<string, number>;
  counterfactuals: Counterfactual[];
  rateLimited: number;
  notes: string[];
}

/**
 * 对归档做反事实回放（纯函数）。`window` 只看最近 N 条归档。
 */
export function auditRejections(
  entries: ArchiveEntry[],
  params: GovernorParams,
  options: { window?: number } = {},
): AuditReport {
  const window = options.window ?? 100;
  const tail = entries.slice(-window);
  const rejected = tail.filter((e) => !e.adopted);
  const byGate: Record<string, number> = {};
  let rateLimited = 0;

  interface Bucket {
    needed: number;
    targets: string[];
    unlockable: number;
  }
  const diffBucket: Bucket = { needed: params.max_diff_lines, targets: [], unlockable: 0 };
  const ccBucket: Bucket = { needed: params.cc_tolerance, targets: [], unlockable: 0 };

  for (const entry of rejected) {
    const failed = (entry.gates ?? []).filter((g) => !g.ok);
    if (failed.length === 0) continue;
    const primary = failed[0]?.name ?? "unknown";
    byGate[primary] = (byGate[primary] ?? 0) + 1;

    const metrics = parseRejectionMetrics(entry);
    if (metrics.rateLimited || failed.some((g) => g.name === "M-RATE-LIMIT")) rateLimited += 1;

    if (
      metrics.diffLines !== undefined &&
      metrics.diffLines > params.max_diff_lines &&
      metrics.diffLines <= BOUNDS.max_diff_lines[1]
    ) {
      diffBucket.unlockable += 1;
      diffBucket.needed = Math.max(diffBucket.needed, metrics.diffLines);
      if (diffBucket.targets.length < 3) diffBucket.targets.push(entry.file);
    }

    if (metrics.ccBefore !== undefined && metrics.ccAfter !== undefined) {
      const allowedNow = Math.max(
        metrics.ccBefore + params.cc_tolerance,
        Math.floor(metrics.ccBefore * params.cc_ratio),
      );
      if (metrics.ccAfter > allowedNow) {
        const neededTol = metrics.ccAfter - metrics.ccBefore;
        if (neededTol > 0 && neededTol <= BOUNDS.cc_tolerance[1]) {
          ccBucket.unlockable += 1;
          ccBucket.needed = Math.max(ccBucket.needed, neededTol);
          if (ccBucket.targets.length < 3) ccBucket.targets.push(entry.file);
        }
      }
    }
  }

  const counterfactuals: Counterfactual[] = [];
  if (diffBucket.unlockable > 0) {
    counterfactuals.push({
      param: "max_diff_lines",
      current: params.max_diff_lines,
      needed: diffBucket.needed,
      unlockable: diffBucket.unlockable,
      targets: diffBucket.targets,
    });
  }
  if (ccBucket.unlockable > 0) {
    counterfactuals.push({
      param: "cc_tolerance",
      current: params.cc_tolerance,
      needed: ccBucket.needed,
      unlockable: ccBucket.unlockable,
      targets: ccBucket.targets,
    });
  }
  counterfactuals.sort((a, b) => b.unlockable - a.unlockable);

  const notes: string[] = [];
  notes.push(`窗口 ${tail.length} 条归档：采纳 ${tail.length - rejected.length}，拒绝 ${rejected.length}`);
  const top = Object.entries(byGate).sort((a, b) => b[1] - a[1]).slice(0, 5);
  if (top.length > 0) {
    notes.push(`主拦路门 Top${top.length}：${top.map(([g, n]) => `${g}×${n}`).join("，")}`);
  }
  for (const cf of counterfactuals) {
    const bound = cf.param === "max_diff_lines" ? BOUNDS.max_diff_lines[1] : BOUNDS.cc_tolerance[1];
    notes.push(
      `反事实：${cf.param} 从 ${cf.current} 放宽到 ${cf.needed}（硬边界 ${bound}）可让 ${cf.unlockable} 条拒绝不再撞这道门（如 ${cf.targets.join(", ")}）`,
    );
  }
  if (counterfactuals.length === 0) {
    notes.push("可调阈值不是主瓶颈：窗口内没有能靠放宽 diff 限幅 / CC 容忍带翻盘的拒绝（拒因在语义门或机器收益门）。");
  }
  if (rateLimited > 0) {
    notes.push(`${rateLimited} 条被 M-RATE-LIMIT 拦下（节流门，不是质量判据；可调 YZT_RSI_META_MIN_INTERVAL_SEC / MAX_PER_DAY）。`);
  }
  notes.push("以上仅为只读诊断；实际调参由 GateGovernor 证据驱动完成（也可设环境变量种子）。");

  return {
    window,
    considered: tail.length,
    rejected: rejected.length,
    byGate,
    counterfactuals,
    rateLimited,
    notes,
  };
}

/** 渲染成人类可读的体检报告（CLI `rsi audit` 用）。 */
export function formatAuditReport(report: AuditReport): string {
  const lines = ["=== RSI 门控反事实回放体检 ==="];
  for (const note of report.notes) lines.push(`- ${note}`);
  return lines.join("\n");
}