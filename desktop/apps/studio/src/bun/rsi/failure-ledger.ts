/**
 * 进化失败账本 + 失败签名 + 失败分类 —— 移植自 YANZHITI07
 * `failure_ledger.py` / `failure_signature.py` / `failure_classifier.py`。
 *
 * 要解决的真实事故：同一个目标被同一种手法反复拒绝（07 里是 104 次掏空
 * json_parser），但系统里查不到「这条路走过 N 次」的证据，下一轮照原样再提。
 * 本模块把记账粒度升级为**动作指纹**：`策略类别 | 目标 | 关键符号 | 拒绝类别`，
 * 并额外提供 `intent | target | gate` 三元失败签名（达阈值 → blocked，注入 prompt）。
 *
 * 设计约束：append-only、永不抛异常（no_raise）、无外部副作用。
 */
import { JsonlStore } from "./store";

export const LEDGER_FILENAME = "evolution-failure-ledger.jsonl";

/** 动作类型 → 策略类别（"换招"的粒度：同一策略类别下的重试无意义）。 */
export const ACTION_STRATEGIES: Record<string, string> = {
  improve_own_code: "agent_code_edit",
  code_edit: "agent_code_edit",
  modify_source_diff: "surgical_code_edit",
  alter_source: "surgical_code_edit",
  change_source: "surgical_code_edit",
  modify_source: "surgical_code_edit",
  create_skill: "skill_authoring",
  update_prompt: "prompt_tuning",
  update_config: "config_tweak",
  add_retry_rule: "resilience",
  enhance_observation: "observation",
  architecture_change: "architecture",
};

/**
 * 拒绝理由 → 类别映射（小写子串匹配，顺序要紧：更具体的先判）。
 * 同时兼容 07 的中文门文案与本仓的 M-* / G*-* 档位名。
 */
export const REASON_CATEGORIES: Array<[string, string]> = [
  ["仍存在", "fake_deletion"],
  ["必须删除", "fake_deletion"],
  ["要求删除", "fake_deletion"],
  ["目标文件已成功修改", "mentor_deletion"],
  ["掏空", "hollowing"],
  ["m-hollowing", "hollowing"],
  ["假删除", "fake_deletion"],
  ["死代码", "dead_code"],
  ["消费者", "dead_code"],
  ["m-dead-field", "dead_code"],
  ["空心化", "capability_hollowing"],
  ["函数体完整性", "hollow_body"],
  ["结构退化", "structural_degradation"],
  ["导师删除", "mentor_deletion"],
  ["内容保全", "content_preservation"],
  ["未定义符号", "undefined_symbol"],
  ["g9b-dangling-symbol", "undefined_symbol"],
  ["m-claim-unfulfilled", "claim_unfulfilled"],
  ["m-signature-break", "signature_break"],
  ["m-no-op", "cosmetic_only"],
  ["g13-no-op", "cosmetic_only"],
  ["空补丁", "cosmetic_only"],
  ["无任何非注释", "cosmetic_only"],
  ["m-diff-size", "diff_size"],
  ["g6-diff-limit", "diff_size"],
  ["m-complexity", "complexity"],
  ["g7-complexity", "complexity"],
  ["圈复杂度", "complexity"],
  ["m-rate-limit", "rate_limit"],
  ["m-constitution", "constitution"],
  ["champion", "champion_gate"],
  ["anchor", "anchor_drift"],
  ["anchor_drift", "anchor_drift"],
  ["veto", "veto"],
  ["tests_readonly", "tests_readonly"],
  ["fitness_no_lift", "fitness"],
  ["fitness_regressed", "regression"],
  ["fitness", "fitness"],
  ["退化", "regression"],
  ["新测试失败", "regression"],
  ["不存在", "nonexistent_target"],
  ["超时", "timeout"],
  ["timeout", "timeout"],
  ["失败", "generic_failure"],
];

/** 失败类别（对齐 07 failure_classifier.FailureCategory）。 */
export type FailureCategory =
  | "hypothesis_invalid"
  | "method_mismatch"
  | "code_regression"
  | "infrastructure"
  | "validation_rejected"
  | "invariant_violation"
  | "timeout"
  | "cosmetic_only"
  | "overfitting"
  | "unknown";

/** 失败类别 → 建议的下一轮策略（根因映射）。 */
export const ROOT_CAUSE_STRATEGY: Record<FailureCategory, string> = {
  hypothesis_invalid: "切换弱点类型或降低置信度阈值",
  method_mismatch: "尝试不同 action 类型或更换 target",
  code_regression: "增加测试覆盖或缩小变更范围",
  infrastructure: "重试或降级为规则式提案",
  validation_rejected: "降低风险或增加验证步骤",
  invariant_violation: "回滚变更+检查不变量守卫",
  timeout: "拆分为更小的变更或增加超时",
  cosmetic_only: "跳过表面变更，聚焦功能改进",
  overfitting: "切换到未探索的弱点方向",
  unknown: "记录并等待更多信号",
};

export interface FailureRecord {
  ts: string;
  round?: number;
  target: string;
  action: string;
  strategy: string;
  category: string;
  reason: string;
  fingerprint: string;
  gate?: string;
  intent?: string;
}

export interface FailureLedgerSummary {
  total: number;
  byCategory: Record<string, number>;
  topTargets: Array<[string, number]>;
  path: string;
}

const SYMBOL_PATTERNS: RegExp[] = [
  /([A-Za-z0-9_./-]*[A-Za-z0-9_-]\.[A-Za-z0-9]+)\s*::\s*([A-Za-z_][A-Za-z0-9_]{2,})/g,
  /([A-Za-z_][A-Za-z0-9_]{2,})\s*::\s*([A-Za-z_][A-Za-z0-9_]{2,})/g,
  /function\s+([A-Za-z_$][\w$]{2,})/g,
  /([A-Za-z_$][\w$]{2,})\s*\(\s*this\b/g,
  /([A-Za-z0-9_./-]+\.(?:ts|tsx|js|py))/g,
];

/** 把拒绝理由归类（无匹配 → "other"）。 */
export function classifyReason(reason: string): string {
  if (!reason) return "other";
  const low = reason.toLowerCase();
  for (const [needle, category] of REASON_CATEGORIES) {
    if (low.includes(needle.toLowerCase())) return category;
  }
  return "other";
}

/** 动作指纹：`策略类别|目标|关键符号|拒绝类别`（抽不到符号时以目标兜底）。 */
export function actionFingerprint(action: string, target: string, reason = ""): string {
  if (!action && !target && !reason) return "";
  const strategy = ACTION_STRATEGIES[action] ?? (action || "unknown");
  const symbols: string[] = [];
  for (const pattern of SYMBOL_PATTERNS) {
    pattern.lastIndex = 0;
    for (const match of String(reason ?? "").matchAll(pattern)) {
      const joined = (match[0] ?? "").trim();
      if (joined) symbols.push(joined.replace(/\s*::\s*/, "::").replace(/\s+/g, ""));
    }
  }
  const unique = [...new Set(symbols)].slice(0, 3);
  const category = classifyReason(reason);
  return `${strategy}|${target}|${unique.join(",")}|${category}`;
}

/**
 * 规则化失败分类器（10 类，对齐 07 failure_classifier 的分类优先级）：
 * 不变量违反 > 超时 > 基础设施 > 过拟合 > 假设无效 > 代码回归 > 验证否决 >
 * 方法不匹配 > 表面变更 > 未知。
 */
export function classifyFailure(input: {
  reason?: string;
  actions?: Array<{ result?: string }>;
  confidence?: number;
  vetoed?: boolean;
  invariantViolation?: boolean;
  timeout?: boolean;
  repeatTargetFailures?: number;
}): { category: FailureCategory; severity: number; strategy: string } {
  const reason = String(input.reason ?? "");
  const low = reason.toLowerCase();
  const actions = input.actions ?? [];
  const executionErrors = actions.filter((a) =>
    /失败|被拒绝|error|traceback|未达成/i.test(String(a.result ?? "")),
  ).length;
  const signals = {
    invariant_violation: Boolean(input.invariantViolation) || /invariant|不变量/.test(low),
    timeout: Boolean(input.timeout) || /timeout|超时/.test(low),
    no_actions: actions.length === 0 && actions.length !== undefined && /no_executed_action/.test(low),
    overfitting: (input.repeatTargetFailures ?? 0) >= 5,
    low_confidence: typeof input.confidence === "number" && input.confidence < 0.2,
    execution_errors: executionErrors,
    rule_rejected: /静态门|验证门失败|gate|m-|g\d/.test(low),
    llm_rejected: Boolean(input.vetoed),
    cosmetic: /no-op|空补丁|cosmetic/.test(low),
    high_risk: /风险/.test(low),
  };
  let category: FailureCategory;
  if (signals.invariant_violation) category = "invariant_violation";
  else if (signals.timeout) category = "timeout";
  else if (signals.no_actions) category = "infrastructure";
  else if (signals.overfitting) category = "overfitting";
  else if (signals.low_confidence) category = "hypothesis_invalid";
  else if (signals.cosmetic) category = "cosmetic_only";
  else if (signals.execution_errors > 0) category = "code_regression";
  else if (signals.rule_rejected) category = "validation_rejected";
  else if (signals.llm_rejected) category = "method_mismatch";
  else if (signals.high_risk) category = "validation_rejected";
  else category = "unknown";

  const baseline: Record<FailureCategory, number> = {
    invariant_violation: 0.9,
    code_regression: 0.7,
    infrastructure: 0.5,
    hypothesis_invalid: 0.3,
    method_mismatch: 0.4,
    validation_rejected: 0.2,
    timeout: 0.5,
    cosmetic_only: 0.1,
    overfitting: 0.6,
    unknown: 0.3,
  };
  let severity = baseline[category];
  severity = Math.min(1, severity + signals.execution_errors * 0.1);
  severity = Math.min(1, severity + Math.max(0, input.repeatTargetFailures ?? 0) * 0.05);
  return {
    category,
    severity: Math.round(severity * 100) / 100,
    strategy: ROOT_CAUSE_STRATEGY[category],
  };
}

/** 签名账本阈值（07 failure_signature.DEFAULT_THRESHOLD / TARGET_FAILURE_THRESHOLD）。 */
export const DEFAULT_SIGNATURE_THRESHOLD = 3;
export const TARGET_FAILURE_THRESHOLD = 5;
/** 限流是瞬态故障，不算策略失败（不参与 blocked 判定）。 */
export const TRANSIENT_GATES = new Set(["M-RATE-LIMIT"]);

export class FailureLedger {
  private readonly store: JsonlStore<Record<string, unknown>>;
  readonly path: string;
  private cached: FailureRecord[] | undefined;

  constructor(fileName: string = LEDGER_FILENAME) {
    this.store = new JsonlStore<Record<string, unknown>>(fileName);
    this.path = this.store.file;
  }

  private rows(): FailureRecord[] {
    if (!this.cached) {
      this.cached = this.store.all().map((row) => ({
        ts: String(row.ts ?? ""),
        round: typeof row.round === "number" ? row.round : undefined,
        target: String(row.target ?? ""),
        action: String(row.action ?? ""),
        strategy: String(row.strategy ?? "unknown"),
        category: String(row.category ?? "other"),
        reason: String(row.reason ?? ""),
        fingerprint: String(row.fingerprint ?? ""),
        gate: typeof row.gate === "string" ? row.gate : undefined,
        intent: typeof row.intent === "string" ? row.intent : undefined,
      }));
    }
    return this.cached;
  }

  /** 记一次失败，返回动作指纹。永不抛异常。 */
  record(input: {
    target: string;
    action: string;
    reason: string;
    round?: number;
    gate?: string;
    intent?: string;
  }): string {
    try {
      const fp = actionFingerprint(input.action, input.target, input.reason);
      const rec: FailureRecord = {
        ts: new Date().toISOString(),
        round: input.round,
        target: input.target,
        action: input.action,
        strategy: ACTION_STRATEGIES[input.action] ?? (input.action || "unknown"),
        category: classifyReason(input.reason),
        reason: (input.reason || "").slice(0, 400),
        fingerprint: fp,
        gate: input.gate,
        intent: input.intent,
      };
      const written = this.store.append({ ...rec });
      if (written) {
        if (!this.cached) this.cached = [];
        this.cached.push(rec);
      }
      return fp;
    } catch {
      return "";
    }
  }

  count(fingerprint: string): number {
    if (!fingerprint) return 0;
    return this.rows().filter((r) => r.fingerprint === fingerprint).length;
  }

  targetCount(target: string): number {
    if (!target) return 0;
    return this.rows().filter((r) => r.target === target).length;
  }

  strategyCounts(target: string): Record<string, number> {
    const out: Record<string, number> = {};
    for (const r of this.rows()) {
      if (r.target !== target) continue;
      out[r.strategy] = (out[r.strategy] ?? 0) + 1;
    }
    return out;
  }

  categoryCounts(target: string): Record<string, number> {
    const out: Record<string, number> = {};
    for (const r of this.rows()) {
      if (r.target !== target) continue;
      out[r.category] = (out[r.category] ?? 0) + 1;
    }
    return out;
  }

  /** 同一目标 + 同一策略类别连续失败 ≥ maxAttempts → 必须换招。 */
  shouldEscalate(target: string, action: string, maxAttempts = 3): boolean {
    try {
      const strategy = ACTION_STRATEGIES[action] ?? (action || "unknown");
      return (this.strategyCounts(target)[strategy] ?? 0) >= maxAttempts;
    } catch {
      return false;
    }
  }

  knownStrategies(target: string): string[] {
    return Object.keys(this.strategyCounts(target)).sort();
  }

  /** 失败签名（intent | target | gate 三元组）达阈值 → blocked（排除瞬态限流门）。 */
  blockedSignatures(threshold = DEFAULT_SIGNATURE_THRESHOLD): Array<{
    intent: string;
    target: string;
    gate: string;
    count: number;
  }> {
    const counts = new Map<string, { intent: string; target: string; gate: string; count: number }>();
    for (const r of this.rows()) {
      const gate = r.gate ?? "";
      if (!gate || TRANSIENT_GATES.has(gate)) continue;
      const key = `${r.intent ?? ""}\u0000${r.target}\u0000${gate}`;
      const hit = counts.get(key);
      if (hit) hit.count += 1;
      else counts.set(key, { intent: r.intent ?? "", target: r.target, gate, count: 1 });
    }
    return [...counts.values()].filter((c) => c.count >= threshold).sort((a, b) => b.count - a.count);
  }

  /** 目标级聚合：同一文件被拒 ≥ threshold 次（换个说法死磕同一文件）。 */
  blockedTargets(threshold = TARGET_FAILURE_THRESHOLD): Array<{ target: string; count: number }> {
    const counts = new Map<string, number>();
    for (const r of this.rows()) {
      if (r.gate && TRANSIENT_GATES.has(r.gate)) continue;
      counts.set(r.target, (counts.get(r.target) ?? 0) + 1);
    }
    return [...counts.entries()]
      .filter(([, count]) => count >= threshold)
      .map(([target, count]) => ({ target, count }))
      .sort((a, b) => b.count - a.count);
  }

  recent(limit = 10): FailureRecord[] {
    return this.rows().slice(-limit);
  }

  summary(): FailureLedgerSummary {
    const byCategory: Record<string, number> = {};
    const byTarget = new Map<string, number>();
    for (const r of this.rows()) {
      byCategory[r.category] = (byCategory[r.category] ?? 0) + 1;
      byTarget.set(r.target, (byTarget.get(r.target) ?? 0) + 1);
    }
    return {
      total: this.rows().length,
      byCategory,
      topTargets: [...byTarget.entries()].sort((a, b) => b[1] - a[1]).slice(0, 10),
      path: this.path,
    };
  }

  /**
   * 渲染成 prompt 注入区块：被 blocked 的签名 / 目标级高频失败 / 换招提示。
   * 无数据返回空串（不占 prompt）。
   */
  formatForPrompt(limit = 6): string {
    try {
      const sigs = this.blockedSignatures().slice(0, limit);
      const targets = this.blockedTargets().slice(0, limit);
      if (sigs.length === 0 && targets.length === 0) return "";
      const lines: string[] = ["## 失败签名记忆（这些路子已被拒 N 次，禁止原样重提）"];
      for (const s of sigs) {
        lines.push(`- [${s.count}次被拒] gate=${s.gate} target=${s.target} 意图=${s.intent || "—"}`);
      }
      for (const t of targets) {
        const strategies = this.strategyCounts(t.target);
        const known = Object.keys(strategies).join(",");
        lines.push(`- [目标级 ${t.count} 次被拒] ${t.target}（已试过的策略类别: ${known || "—"}）→ 必须换策略类别或换目标`);
      }
      if (lines.length === 1) return "";
      return lines.join("\n");
    } catch {
      return "";
    }
  }
}