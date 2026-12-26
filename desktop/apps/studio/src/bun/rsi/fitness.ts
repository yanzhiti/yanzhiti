/**
 * 真 fitness 裁判：三条铁律 + held-out 基线比较。
 * 1) 所有门通过；2) 不丢能力（导出符号）；3) 有真实行为改动（非伪改进）。
 */
import { effectiveLines, failureSummary } from "./util";
import type { GateResult } from "./types";

interface Baseline {
  failures: Set<string>;
  capturedAt: string;
}

export type FitnessVerdictKind = "ACCEPT" | "IMPROVED" | "NEUTRAL" | "REJECT";

export interface FitnessVerdict {
  ok: boolean;
  score: number;
  reason: string;
  newFailures: string[];
  /** 机器裁决分级（机器四件套关 4 消费）：ACCEPT/IMPROVED 才算有机器实证收益。 */
  verdict: FitnessVerdictKind;
}

export class FitnessJudge {
  private baseline: Baseline | undefined;

  /** 在落地前记录基线测试输出（失败集合）。 */
  setBaseline(outputs: string[]): void {
    const failures = new Set<string>();
    for (const output of outputs) {
      for (const line of failureSummary(output, 200)) failures.add(line);
    }
    this.baseline = { failures, capturedAt: new Date().toISOString() };
  }

  baselineFailures(): string[] {
    return this.baseline ? [...this.baseline.failures] : [];
  }

  evaluate(input: {
    before: string;
    after: string;
    gates: GateResult[];
    commandOutputs?: string[];
  }): FitnessVerdict {
    // 软门（lint）失败不参与裁决，只保留客观硬门
    const failed = input.gates.filter((g) => !g.ok && !g.name.startsWith("G12-"));
    if (failed.length > 0) {
      return {
        ok: false,
        score: 0,
        reason: `验证门失败: ${failed.map((g) => g.name).join(", ")}`,
        newFailures: [],
        verdict: "REJECT",
      };
    }

    // held-out（YANZHITI07 fitness_judge.py:397-426 的铁律）：
    // 差分只能限定在本次**实际跑到**的集合 seen 内，否则"没测到"会被当成"修好了"。
    const current = new Set<string>();
    const seen = new Set<string>();
    for (const output of input.commandOutputs ?? []) {
      for (const line of failureSummary(output, 200)) {
        seen.add(line);
        current.add(line);
      }
    }
    const baselineInScope = new Set(
      [...(this.baseline?.failures ?? [])].filter((line) => seen.has(line)),
    );
    const newFailures = [...current].filter((line) => !baselineInScope.has(line));
    // 零覆盖不可用于决策（fail-closed）
    if (seen.size === 0) {
      return {
        ok: false,
        score: 0,
        reason: "验证零覆盖（本次未跑到任何可断言用例），拒绝裁决",
        newFailures: [],
        verdict: "REJECT",
      };
    }
    if (newFailures.length > 0) {
      return {
        ok: false,
        score: 0,
        reason: `引入 ${newFailures.length} 条新测试失败`,
        newFailures: newFailures.slice(0, 10),
        verdict: "REJECT",
      };
    }

    const exportGate = input.gates.find((g) => g.name === "G3-export-preservation");
    if (exportGate && !exportGate.ok) {
      return { ok: false, score: 0, reason: "能力回退：导出符号丢失", newFailures: [], verdict: "REJECT" };
    }

    // 伪改进：有效行完全不变且内容一致 → 零价值
    if (input.before === input.after) {
      return { ok: false, score: 0, reason: "内容未发生任何变化（伪改进）", newFailures: [], verdict: "REJECT" };
    }
    const beforeLines = effectiveLines(input.before);
    const afterLines = effectiveLines(input.after);
    if (beforeLines === afterLines && input.before.trim() === input.after.trim()) {
      return { ok: false, score: 0, reason: "仅空白差异（伪改进）", newFailures: [], verdict: "REJECT" };
    }

    // 机器实证分级（移植 07 fitness_judge 的 ACCEPT/IMPROVED/NEUTRAL）：
    //   IMPROVED 基线里本轮范围内的失败被修掉；ACCEPT 全部通过（无基线失败且 0 新失败）；
    //   NEUTRAL 0 新失败但基线失败原封不动（无收益，需受控渐进配额才放行）。
    const remainingBaseline = [...current].filter((line) => baselineInScope.has(line)).length;
    const fixed = baselineInScope.size - remainingBaseline;
    const verdict: FitnessVerdictKind =
      fixed > 0 ? "IMPROVED" : baselineInScope.size === 0 ? "ACCEPT" : "NEUTRAL";

    const passed = input.gates.filter((g) => g.ok).length;
    const total = Math.max(1, input.gates.length);
    const score = Math.min(1, (passed / total) * 0.7 + 0.3);
    const notCovered = this.baseline ? this.baseline.failures.size - baselineInScope.size : 0;
    return {
      ok: true,
      score,
      reason: `${passed}/${total} 门通过，无新失败（覆盖 ${seen.size} 项${notCovered > 0 ? `，未覆盖基线 ${notCovered} 项` : ""}，裁决 ${verdict}）`,
      newFailures: [],
      verdict,
    };
  }
}
