/**
 * 自愈：同一目标连续失败 N 次后生成修复候选（no_raise）。
 * 可选接入 FeedbackLoop 聚合外部负面事件；clear 用于成功后复位。
 */
import type { FeedbackLoop } from "./feedback";

/** 连续失败阈值（改这里即可调整触发难度）。 */
const FAILURE_THRESHOLD = 3;

interface FailureInfo {
  count: number;
  detail: string;
}

export class SelfHeal {
  private readonly feedback?: FeedbackLoop;
  private readonly failures = new Map<string, FailureInfo>();

  constructor(feedback?: FeedbackLoop) {
    this.feedback = feedback;
  }

  /** 记录一次失败；目标为空则忽略。 */
  recordFailure(target: string, error: string): void {
    const key = typeof target === "string" ? target.trim() : "";
    if (!key) return;
    const detail = typeof error === "string" ? error.slice(0, 500) : "";
    const prev = this.failures.get(key);
    this.failures.set(key, {
      count: (prev?.count ?? 0) + 1,
      detail: detail || (prev?.detail ?? ""),
    });
  }

  /** 修复候选：内部失败计数与外部反馈取较大值，达到阈值即入选。 */
  candidates(): Array<{ id: string; target: string; reason: string; confidence: number }> {
    const counts = new Map<string, FailureInfo>();
    for (const [target, info] of this.failures) counts.set(target, { ...info });
    if (this.feedback) {
      const external = new Map<string, FailureInfo>();
      for (const event of this.feedback.negatives()) {
        const target = typeof event.target === "string" ? event.target.trim() : "";
        if (!target) continue;
        const cur = external.get(target) ?? { count: 0, detail: "" };
        cur.count += 1;
        if (!cur.detail && typeof event.detail === "string") cur.detail = event.detail;
        external.set(target, cur);
      }
      for (const [target, info] of external) {
        const local = counts.get(target);
        counts.set(target, {
          count: Math.max(local?.count ?? 0, info.count),
          detail: local?.detail || info.detail,
        });
      }
    }
    const out: Array<{ id: string; target: string; reason: string; confidence: number }> = [];
    for (const [target, info] of counts) {
      if (info.count < FAILURE_THRESHOLD) continue;
      out.push({
        id: `heal-${target.replace(/[^\w-]+/g, "_").slice(0, 60)}`,
        target,
        reason: `连续 ${info.count} 次失败：${info.detail || "无错误信息"}`,
        confidence: Math.min(0.95, 0.5 + info.count * 0.1),
      });
    }
    return out;
  }

  /** 复位：指定 target 或全部；外部账本由 FeedbackLoop 自行管理。 */
  clear(target?: string): void {
    if (typeof target === "string" && target) this.failures.delete(target.trim());
    else this.failures.clear();
  }
}
