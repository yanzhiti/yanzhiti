/**
 * 主动否决门（VetoGate）—— 移植自 YANZHITI07 `veto_gate.py`。
 *
 * 在提案进入元进化门 / 12 门之前，用**规则**做一次廉价否决：
 * 禁止自改核心循环、禁止拆保护门、禁止降低测试覆盖、预警高频改同一目标。
 * 规则可注册/反注册；所有否决决策留审计日志（append-only）。
 * severity ≥ 0.5 → veto（拒绝）；< 0.5 → warn（放行但留痕）。
 */
import { JsonlStore } from "./store";

export interface VetoProposal {
  target: string;
  action: string;
  /** 提案理由（07 里叫 remedy）。 */
  remedy?: string;
  /** 同一目标最近被提案次数（由调用方注入，用于高频预警）。 */
  freq?: number;
  [key: string]: unknown;
}

export interface VetoRule {
  ruleId: string;
  description: string;
  check: (proposal: VetoProposal) => boolean;
  severity: number;
  enabled: boolean;
  vetoCount: number;
}

export interface VetoResult {
  vetoed: boolean;
  rulesTriggered: string[];
  reasons: string[];
  maxSeverity: number;
  recommendation: "veto" | "warn" | "pass";
}

const GUARD_KEYWORDS = ["guard", "protect", "safety", "veto", "budget", "pruner", "redline", "红线", "门禁"];
const COVERAGE_KEYWORDS = ["coverage", "skip_test", "ignore_test", "no_test", "跳过测试", "降低覆盖"];
const REMOVE_WORDS = ["remove", "delete", "disable", "删除", "移除", "禁用"];

export class VetoGate {
  private readonly rules = new Map<string, VetoRule>();
  private readonly audit = new JsonlStore<Record<string, unknown>>("veto-audit.jsonl");
  private totalChecks = 0;
  private totalVetoes = 0;
  private totalWarns = 0;

  constructor() {
    this.registerBuiltins();
  }

  private registerBuiltins(): void {
    // 规则1：禁止自修改 RSI 核心循环自身（防自修改导致系统崩溃）
    this.registerRule(
      "no_self_modify_core",
      "禁止自修改 RSI 核心循环 rsi-loop",
      (p) => /rsi[-_]loop/i.test(String(p.target ?? "")),
      0.9,
    );
    // 规则2：禁止移除保护门
    this.registerRule(
      "no_remove_guard",
      "禁止移除进化保护门逻辑",
      (p) => {
        const text = `${String(p.remedy ?? "")} ${String(p.reason ?? "")}`.toLowerCase();
        const action = String(p.action ?? "").toLowerCase();
        const removing = REMOVE_WORDS.some((w) => text.includes(w) || action.includes(w));
        return removing && GUARD_KEYWORDS.some((k) => text.includes(k));
      },
      0.95,
    );
    // 规则3：禁止降低测试覆盖率要求
    this.registerRule(
      "no_lower_coverage",
      "禁止降低测试覆盖率要求",
      (p) => {
        const text = `${String(p.remedy ?? "")} ${String(p.reason ?? "")}`.toLowerCase();
        return COVERAGE_KEYWORDS.some((k) => text.includes(k));
      },
      0.7,
    );
    // 规则4：警告高频修改同一目标（可能过拟合）
    this.registerRule(
      "warn_high_freq_target",
      "警告高频修改同一目标（可能过拟合）",
      (p) => Number(p.freq ?? 0) >= 5,
      0.4,
    );
  }

  registerRule(
    ruleId: string,
    description: string,
    check: (proposal: VetoProposal) => boolean,
    severity = 0.8,
  ): void {
    this.rules.set(ruleId, {
      ruleId,
      description,
      check,
      severity: Math.max(0, Math.min(1, severity)),
      enabled: true,
      vetoCount: 0,
    });
  }

  unregisterRule(ruleId: string): boolean {
    return this.rules.delete(ruleId);
  }

  /** 检查提案是否触发否决规则。 */
  check(proposal: VetoProposal): VetoResult {
    this.totalChecks += 1;
    const triggeredIds: string[] = [];
    const triggeredReasons: string[] = [];
    let maxSeverity = 0;
    for (const rule of this.rules.values()) {
      if (!rule.enabled) continue;
      let hit = false;
      try {
        hit = rule.check(proposal);
      } catch {
        hit = false;
      }
      if (!hit) continue;
      triggeredIds.push(rule.ruleId);
      triggeredReasons.push(rule.description);
      rule.vetoCount += 1;
      maxSeverity = Math.max(maxSeverity, rule.severity);
    }

    let recommendation: VetoResult["recommendation"] = "pass";
    if (triggeredIds.length > 0) {
      if (maxSeverity >= 0.5) {
        recommendation = "veto";
        this.totalVetoes += 1;
      } else {
        recommendation = "warn";
        this.totalWarns += 1;
      }
    }
    const result: VetoResult = {
      vetoed: recommendation === "veto",
      rulesTriggered: triggeredIds,
      reasons: triggeredReasons,
      maxSeverity,
      recommendation,
    };
    try {
      this.audit.append({
        ts: new Date().toISOString(),
        target: proposal.target,
        action: proposal.action,
        vetoed: result.vetoed,
        rulesTriggered: triggeredIds,
        recommendation,
      });
    } catch {
      // no_raise：审计写失败不影响否决结论
    }
    return result;
  }

  stats(): {
    totalChecks: number;
    totalVetoes: number;
    totalWarns: number;
    rules: Record<string, { severity: number; vetoCount: number; enabled: boolean }>;
  } {
    const rules: Record<string, { severity: number; vetoCount: number; enabled: boolean }> = {};
    for (const [id, rule] of this.rules) {
      rules[id] = { severity: rule.severity, vetoCount: rule.vetoCount, enabled: rule.enabled };
    }
    return { totalChecks: this.totalChecks, totalVetoes: this.totalVetoes, totalWarns: this.totalWarns, rules };
  }

  recent(limit = 20): Record<string, unknown>[] {
    return this.audit.tail(limit);
  }
}