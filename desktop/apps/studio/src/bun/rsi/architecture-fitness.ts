/**
 * L3 架构适应度门：复用 ArchitectureVerifier 的层级/唯一性/连通性规则，
 * 追加总耦合度与单模块复杂度代理约束。no_raise：异常返回失败门与 0 分。
 */
import {
  ArchitectureEvaluator,
  ArchitectureVerifier,
  type ArchitectureCandidate,
} from "./architecture-search";

/** 对外公开的架构约束清单（供仪表盘/提示词复用）。 */
export const ARCHITECTURE_RULES: string[] = [
  "模块名唯一且非空，模块数 <= 40",
  "无自连接、无悬空连接",
  "依赖方向只能由外层指向内层：tool → interface → service → core（同层允许）",
  "架构总耦合度（连接总数）<= 15",
  "单模块复杂度代理（职责文本 + 关联连接数）<= 10",
];

const MAX_COUPLING = 15;
const MAX_MODULE_COMPLEXITY = 10;
const clamp01 = (n: number): number => Math.min(1, Math.max(0, Number.isFinite(n) ? n : 0));

export class ArchitectureFitnessChecker {
  check(candidate: ArchitectureCandidate): { ok: boolean; violations: string[]; score: number } {
    try {
      const violations: string[] = [];
      violations.push(...new ArchitectureVerifier().verify(candidate).violations);

      if (candidate.connections.length > MAX_COUPLING) {
        violations.push(`架构耦合度 ${candidate.connections.length} 超过上限 ${MAX_COUPLING}`);
      }

      const degree = new Map<string, number>();
      for (const conn of candidate.connections) {
        degree.set(conn.from, (degree.get(conn.from) ?? 0) + 1);
        degree.set(conn.to, (degree.get(conn.to) ?? 0) + 1);
      }
      for (const module of candidate.modules) {
        const proxy = Math.floor(module.responsibility.length / 20) + (degree.get(module.name) ?? 0);
        if (proxy > MAX_MODULE_COMPLEXITY) {
          violations.push(`模块 ${module.name} 复杂度代理 ${proxy} 超过上限 ${MAX_MODULE_COMPLEXITY}`);
        }
      }

      const base = new ArchitectureEvaluator().evaluate(candidate);
      const score = Math.round(clamp01(base - violations.length * 0.05) * 1000) / 1000;
      return { ok: violations.length === 0, violations, score };
    } catch (error) {
      return { ok: false, violations: [`架构适应度检查异常: ${String(error)}`], score: 0 };
    }
  }
}
