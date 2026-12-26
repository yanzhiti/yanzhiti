/**
 * 长任务目标锚定（对齐 Claude Code 的 plan-then-execute + Codex 的 task tracking）。
 *
 * 问题：长任务中途（步数 > 阈值后），模型容易偏离原始目标——做了但不是用户要的。
 * 当前系统有 `goalPromptSection` 但只在 Goal 模式注入，且不检查偏离。
 *
 * 本模块补的是：
 * 1. **目标锚定**：步数超过阈值后，在 transformContext 里注入原始目标提醒
 * 2. **偏离检测**：最近 N 步的工具调用是否与原始目标相关（简单关键词匹配）
 *
 * 逃生路径（门自己卡住了怎么办）：
 * - 目标缺失时不注入（无锚定 = 不干预）
 * - 目标过长时**压缩成摘要并复用**（B1：2026-11-16）——见 setGoal
 * - shadow 模式只记录不注入
 *
 * 目标过长的处理（2026-11-16 修复）：
 * 旧实现把 >500 字符的目标"中段截断（保留头尾各 250）"，注入时却标称"原始目标"，
 * 模型以为看到的是全文，实际中间的约束/验收条件已被删除——长任务里直接导致偏离。
 * 新做法：超限**第一次**调模型把目标压成 <=MAX_GOAL_CHARS 的摘要并缓存，同一目标
 * 后续轮次/续跑复用缓存（不重复烧 token）；目标变了才重压。摘要失败（空摘要/服务
 * 不可用）退回旧的头尾截断兜底——宁可截断也不阻断回合。注入文案改为"目标摘要"，
 * 不再冒充"原始目标"。
 *
 * 模型摘要通过构造函数注入 `GoalCompressor`（依赖反转）：本模块保持纯逻辑、可单测；
 * 真正的模型调用在实现方（agent.ts 的 createStreamFn bundle）里完成。
 *
 * 开关：AGENT_GOAL_ANCHOR_MODE（off / shadow / on），默认 on。
 */
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import {
  PENDING_GOAL_ANCHOR_STEP_THRESHOLD,
  PENDING_GOAL_ANCHOR_MAX_CHARS,
  PENDING_GOAL_ANCHOR_REINJECT_INTERVAL,
} from "./agent-scaffold-params";

import { resolveAutoMode } from "./agent-model-tier";

export type GoalAnchorMode = "off" | "shadow" | "on";

export function goalAnchorMode(): GoalAnchorMode {
  const raw = resolveAutoMode(getSetting("AGENT_GOAL_ANCHOR_MODE"), "on");
  return raw === "shadow" || raw === "on" ? raw : "off";
}

/**
 * 长目标压缩器：把超长目标压到 maxChars 以内。
 * 返回 null / 抛错都视为失败，调用方退回头尾截断兜底。
 */
export type GoalCompressor = (goal: string, maxChars: number) => Promise<string | null>;

/** 注入目标提醒的步数阈值（从 pending 常量读取，冻结状态）。 */
const ANCHOR_STEP_THRESHOLD = PENDING_GOAL_ANCHOR_STEP_THRESHOLD;

/** 目标文本最大长度（从 pending 常量读取，冻结状态）。 */
const MAX_GOAL_CHARS = PENDING_GOAL_ANCHOR_MAX_CHARS;

/**
 * 剥掉被注入到 content 前面的画像 / 历史片段，只留用户真实输入。
 *
 * 事故实证：conv25 真实输入仅「学习源码」，落库的 originalGoal 却是 713 字符
 *（seq45「目标文本 713 字符超过上限 500」）——画像被注入两遍 + buildFocusSection
 * 的历史片段都 through enrichedContent 流进了 setGoal。orchestrator 以
 * `${profile}\n\n---\n\n${真实输入}` 拼接，故取最后一个分隔符之后的正文。
 * 只在分隔符前缀确实含画像标记时才剥，避免误伤用户正文里的 `---`。
 */
export function stripInjectedContext(goal: string): string {
  const marker = "\n\n---\n\n";
  const idx = goal.lastIndexOf(marker);
  if (idx < 0) return goal;
  const prefix = goal.slice(0, idx);
  if (prefix.includes("# 用户画像") || prefix.includes("## 最近关注")) {
    return goal.slice(idx + marker.length);
  }
  return goal;
}

/** 会话级目标锚定状态。 */
export class GoalAnchorState {
  private originalGoal: string | null = null;
  private stepCount = 0;
  private anchorInjectedCount = 0;
  private lastInjectStep = 0;
  private readonly convId: number | undefined;
  /** 压缩器：由调用方注入（agent.ts），本模块不直接依赖模型。 */
  private readonly compressor: GoalCompressor | undefined;
  /** 压缩缓存：同一目标只压一次，避免每轮烧 token。key 是压缩前的原始目标全文。 */
  private compressedFor: string | null = null;
  private compressedGoal: string | null = null;
  /** 本轮目标是压缩摘要还是原文（注入文案据此措辞）。 */
  private goalIsSummary = false;

  constructor(conversationId?: number, compressor?: GoalCompressor) {
    this.convId = conversationId;
    this.compressor = compressor;
  }

  /**
   * 设置原始目标（从用户第一条消息提取）。异步：超长时调一次模型压缩。
   *
   * 压缩命中缓存（同一目标已压过）时直接复用；目标变了才重压。
   * 压缩失败/无压缩器时退回头尾截断，并记 logEvent（不阻断回合）。
   */
  async setGoal(goal: string): Promise<void> {
    goal = stripInjectedContext(goal);
    if (goal.length <= MAX_GOAL_CHARS) {
      this.originalGoal = goal;
      this.goalIsSummary = false;
      return;
    }

    // 缓存命中：同一个超长目标之前压过，直接复用（续跑轮不再烧 token）。
    if (this.compressedFor === goal && this.compressedGoal) {
      this.originalGoal = this.compressedGoal;
      this.goalIsSummary = true;
      return;
    }

    let compressed: string | null = null;
    if (this.compressor) {
      try {
        compressed = await this.compressor(goal, MAX_GOAL_CHARS);
      } catch (e) {
        logEvent({
          level: "warn",
          source: "agent",
          event: "agent.goal_anchor.compress_failed",
          message: `目标压缩调用失败，退回头尾截断：${e instanceof Error ? e.message : String(e)}`,
          detail: { conversationId: this.convId, chars: goal.length },
        });
      }
    }

    if (compressed && compressed.trim() && compressed.length <= MAX_GOAL_CHARS) {
      this.originalGoal = compressed.trim();
      this.goalIsSummary = true;
      // 只有压缩成功才写缓存；失败（空摘要/超长/无压缩器）不缓存，
      // 下次同一目标进来会重新尝试压缩，而不是永远卡在截断兜底上。
      this.compressedFor = goal;
      this.compressedGoal = this.originalGoal;
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.goal_anchor.compressed",
        message: `目标文本 ${goal.length} 字符超过上限 ${MAX_GOAL_CHARS}，已压缩为摘要（${this.originalGoal.length} 字符），后续轮次复用`,
        detail: {
          conversationId: this.convId,
          fromChars: goal.length,
          toChars: this.originalGoal.length,
        },
      });
    } else {
      // 兜底：压缩失败 / 摘要仍超长 / 无压缩器 → 旧的中段截断（保留头尾）。
      const half = Math.floor(MAX_GOAL_CHARS / 2);
      const head = goal.slice(0, half);
      const tail = goal.slice(goal.length - half);
      this.originalGoal = `${head}\n…[中段已省略]…\n${tail}`;
      this.goalIsSummary = true;
      logEvent({
        level: "info",
        source: "agent",
        event: "agent.goal_anchor.truncated",
        message: `目标文本 ${goal.length} 字符超过上限 ${MAX_GOAL_CHARS}，压缩不可用，退回中段截断（保留头尾各 ${half} 字符），下次将重试压缩`,
        detail: { conversationId: this.convId, chars: goal.length },
      });
    }
  }

  /** 记录一步（在 afterToolCall 中调用）。 */
  incrementStep(): void {
    this.stepCount++;
  }

  /**
   * 检查是否需要注入目标锚定。
   *
   * 返回 null = 不需要；返回 string = 要注入的锚定文本。
   */
  check(): string | null {
    if (!this.originalGoal) return null;
    if (this.stepCount < ANCHOR_STEP_THRESHOLD) return null;
    // 已注入过且距上次注入未满 interval 步 → 不重复注入
    if (
      this.anchorInjectedCount > 0 &&
      this.stepCount - this.lastInjectStep < PENDING_GOAL_ANCHOR_REINJECT_INTERVAL
    )
      return null;

    this.anchorInjectedCount++;
    this.lastInjectStep = this.stepCount;
    const label = this.goalIsSummary
      ? "任务目标摘要（由长目标压缩而来，中段约束可能已省略）"
      : "任务原始目标";
    const anchor = [
      "",
      "── 目标锚定（长任务提醒）──",
      `你正在执行的${label}：${this.originalGoal}`,
      `当前已执行 ${this.stepCount} 步。请确认你的操作仍在朝着这个目标推进。`,
      "如果偏离了，请调整方向；如果已完成，请验证并报告。",
      "────────────────────",
      "",
    ].join("\n");

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.goal_anchor.inject",
      message: `目标锚定注入（第 ${this.anchorInjectedCount} 次，步数 ${this.stepCount}）`,
      detail: { conversationId: this.convId },
    });

    return anchor;
  }

  /** 重置（用户发新消息时）。 */
  reset(): void {
    this.stepCount = 0;
    this.anchorInjectedCount = 0;
    this.lastInjectStep = 0;
    // originalGoal 不重置——同一会话的后续消息仍是同一任务
  }

  /** 状态快照。 */
  snapshot(): {
    goal: string | null;
    stepCount: number;
    anchorInjectedCount: number;
    lastInjectStep: number;
    isSummary: boolean;
  } {
    return {
      goal: this.originalGoal,
      stepCount: this.stepCount,
      anchorInjectedCount: this.anchorInjectedCount,
      lastInjectStep: this.lastInjectStep,
      isSummary: this.goalIsSummary,
    };
  }
}
