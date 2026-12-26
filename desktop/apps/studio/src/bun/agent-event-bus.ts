/**
 * Super-agent 事件总线（对齐 DeepSeek Super-agent 双层架构 + 异步多信道）。
 *
 * 核心理念：Agent 不是等人来派活，而是**自己监听环境信号**，自己判断"这是不是需要我做的事"。
 *
 * 信号源（已有的子系统 → 汇入总线）：
 * - webhook（agent-triggers.ts）：外部系统推送事件
 * - file_watch（agent-triggers.ts）：文件变更触发
 * - mail_idle（agent-triggers.ts）：新邮件到达
 * - automation（automations.ts）：定时任务到点
 * - permission_pending（agent-interactions.ts）：有权限请求等待处理
 * - app_log_error（app-log.ts）：子系统出错
 * - automation_failed（automations.ts）：自动化跑失败
 *
 * 分发策略：
 * - 高优先级（permission_pending / automation_failed）→ 立即通知 Agent
 * - 中优先级（webhook / mail_idle）→ 排队，等 Agent 空闲时处理
 * - 低优先级（file_watch / app_log_error）→ 批量聚合，定期汇报
 *
 * 与现有子系统的关系：
 * - 不替代 agent-triggers.ts 的执行路径（webhook 触发 → runAgentTurn 不变）
 * - 在触发**之前**加一层感知：让 Agent 知道"有什么事在等着它"
 * - 信号可供上层自动化消费（当前无接线，按需接入）
 */
import { logEvent } from "./app-log";

// ---------------------------------------------------------------------------
// 类型
// ---------------------------------------------------------------------------

/** 信号优先级。 */
export type SignalPriority = "high" | "medium" | "low";

/** 信号来源。 */
export type SignalSource =
  | "webhook"
  | "file_watch"
  | "mail_idle"
  | "automation"
  | "automation_failed"
  | "permission_pending"
  | "app_log_error"
  | "patrol"
  | "account"
  | "judgment"
  | "wechat";

/** 总线上的一个信号。 */
export interface AgentSignal {
  /** 唯一 ID（用于去重和确认）。 */
  id: string;
  /** 来源。 */
  source: SignalSource;
  /** 优先级。 */
  priority: SignalPriority;
  /** 人类可读的摘要（Agent 看到的就是这个）。 */
  summary: string;
  /** 结构化详情（可选，给 Agent 更多上下文）。 */
  detail?: Record<string, unknown>;
  /** 产生时间。 */
  createdAt: number;
  /** 关联的会话 ID（如果已创建）。 */
  conversationId?: number;
  /** 是否已被处理（Agent 看过并决定行动 / 不行动）。 */
  consumed: boolean;
}

// ---------------------------------------------------------------------------
// 事件总线（进程内 pub/sub）
// ---------------------------------------------------------------------------

const signals: AgentSignal[] = [];
const MAX_SIGNALS = 200;

type SignalListener = (signal: AgentSignal) => void;
const listeners = new Set<SignalListener>();

/** 订阅新信号（patrol 循环用它接收实时通知）。 */
export function onSignal(cb: SignalListener): () => void {
  listeners.add(cb);
  return () => listeners.delete(cb);
}

function emit(signal: AgentSignal): void {
  for (const cb of listeners) {
    try {
      cb(signal);
    } catch (e) {
      logEvent({
        level: "warn",
        source: "agent",
        event: "agent.event_bus.listener_error",
        message: `信号监听器异常：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  }
}

/**
 * 发布一个信号到总线。
 *
 * 自动去重：同一 source + summary 在 60s 内只保留第一条。
 * 自动清理：超过 MAX_SIGNALS 条时丢弃最旧的低优先级信号。
 */
export function publishSignal(input: {
  source: SignalSource;
  priority: SignalPriority;
  summary: string;
  detail?: Record<string, unknown>;
  conversationId?: number;
}): AgentSignal {
  const now = Date.now();

  // 去重：60s 内同 source + summary 的信号不重复入队。
  const dedupKey = `${input.source}::${input.summary.slice(0, 100)}`;
  const existing = signals.find(
    (s) =>
      !s.consumed &&
      `${s.source}::${s.summary.slice(0, 100)}` === dedupKey &&
      now - s.createdAt < 60_000,
  );
  if (existing) return existing;

  const signal: AgentSignal = {
    id: `${input.source}-${now}-${Math.random().toString(36).slice(2, 8)}`,
    source: input.source,
    priority: input.priority,
    summary: input.summary.slice(0, 500),
    detail: input.detail,
    createdAt: now,
    conversationId: input.conversationId,
    consumed: false,
  };

  signals.push(signal);

  // 淘汰：超过上限时丢弃最旧的已消费 / 低优先级信号。
  if (signals.length > MAX_SIGNALS) {
    signals.sort((a, b) => {
      // 已消费的先丢
      if (a.consumed !== b.consumed) return a.consumed ? -1 : 1;
      // 低优先级先丢
      const prio = { low: 0, medium: 1, high: 2 };
      if (prio[a.priority] !== prio[b.priority]) return prio[a.priority] - prio[b.priority];
      // 最旧的先丢
      return a.createdAt - b.createdAt;
    });
    while (signals.length > MAX_SIGNALS) {
      signals.shift();
    }
  }

  emit(signal);
  return signal;
}

/** 标记信号已处理。 */
export function consumeSignal(id: string): void {
  const signal = signals.find((s) => s.id === id);
  if (signal) signal.consumed = true;
}

/** 获取所有未处理的信号（按优先级降序、时间升序）。 */
export function pendingSignals(): AgentSignal[] {
  const prio = { high: 0, medium: 1, low: 2 };
  return signals
    .filter((s) => !s.consumed)
    .sort((a, b) => {
      if (prio[a.priority] !== prio[b.priority]) return prio[a.priority] - prio[b.priority];
      return a.createdAt - b.createdAt;
    });
}

/** 清空所有信号（巡视完毕批量消费后用）。 */
export function clearSignals(): void {
  signals.length = 0;
}

/** 获取总线状态（RPC/UI 展示用）。 */
export function getBusStatus(): {
  total: number;
  pending: number;
  pendingHigh: number;
  pendingMedium: number;
  pendingLow: number;
} {
  const pending = signals.filter((s) => !s.consumed);
  return {
    total: signals.length,
    pending: pending.length,
    pendingHigh: pending.filter((s) => s.priority === "high").length,
    pendingMedium: pending.filter((s) => s.priority === "medium").length,
    pendingLow: pending.filter((s) => s.priority === "low").length,
  };
}

// ---------------------------------------------------------------------------
// 便捷发布函数（各子系统 import 后直接调）
// ---------------------------------------------------------------------------

/** 自动化失败 → 高优先级信号。 */
export function signalAutomationFailed(name: string, error: string, conversationId?: number): void {
  publishSignal({
    source: "automation_failed",
    priority: "high",
    summary: `自动化「${name}」失败：${error.slice(0, 200)}`,
    detail: { name, error },
    conversationId,
  });
}

/** 权限请求等待 → 高优先级信号。 */
export function signalPermissionPending(conversationId: number, toolName: string): void {
  publishSignal({
    source: "permission_pending",
    priority: "high",
    summary: `会话 ${conversationId} 有权限请求等待处理：${toolName}`,
    detail: { conversationId, toolName },
    conversationId,
  });
}

/** Webhook 收到 → 中优先级信号。 */
export function signalWebhookReceived(name: string, bodyPreview: string): void {
  publishSignal({
    source: "webhook",
    priority: "medium",
    summary: `Webhook「${name}」收到事件：${bodyPreview.slice(0, 200)}`,
    detail: { name, bodyPreview },
  });
}

/** 新邮件 → 中优先级信号。 */
export function signalMailReceived(subject: string, from: string): void {
  publishSignal({
    source: "mail_idle",
    priority: "medium",
    summary: `新邮件来自 ${from}：${subject.slice(0, 200)}`,
    detail: { subject, from },
  });
}

/** 文件变更 → 低优先级信号。 */
export function signalFileChanged(path: string, triggerName: string): void {
  publishSignal({
    source: "file_watch",
    priority: "low",
    summary: `文件变更（${triggerName}）：${path}`,
    detail: { path, triggerName },
  });
}

/** 应用日志错误 → 低优先级信号。 */
export function signalAppLogError(source: string, message: string): void {
  publishSignal({
    source: "app_log_error",
    priority: "low",
    summary: `[${source}] ${message.slice(0, 200)}`,
    detail: { source, message },
  });
}
/** 账号切换事件 → 中/高优先级信号（切换中=高，切换完成/失败=中）。 */
export function signalAccountEvent(
  type: "account:switching" | "account:changed" | "account:open.failed" | "account:switch.forced",
  summary: string,
  detail?: Record<string, unknown>,
): void {
  publishSignal({
    source: "account",
    priority: type === "account:switching" ? "high" : "medium",
    summary,
    detail: { type, ...detail },
  });
}
