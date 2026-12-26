/**
 * Agent 编排层（对齐 DeepSeek Super-agent 双层架构）。
 *
 * **核心理念**：各模块分散，需要编排层把它们连起来——
 * 用户画像注入、事件总线检查、模式选择、runAgentTurn、成功提炼、质量更新。
 *
 * 编排流程：
 * 1. 用户画像注入（agent-user-profile）→ 拼到系统提示
 * 2. 事件总线检查（agent-event-bus）→ 高优先级信号先处理
 * 3. 调 runAgentTurn（不变，编排层是外部包装）
 * 4. 成功 → 技能提炼（agent-skill-distill）+ 质量更新（agent-quality）
 * 5. 失败 → publishSignal + notify
 *
 * 与现有代码的关系：
 * - rpc/index.ts 中调 runAgentTurn 的 handler 改调 orchestrateTurn
 * - agent.ts 的 runAgentTurn 不变——编排层是外部包装
 * - automations / triggers / patrol 仍调 runAgentTurn（它们不需要画像/提炼）
 */
import { desc, eq } from "drizzle-orm";

import { db } from "./db";
import { agentEvents, conversations } from "./db/schema";
import { logEvent } from "./app-log";
import { runAgentTurn, isAgentRunning } from "./agent";
import { buildUserProfile, clearUserProfileCache } from "./agent-user-profile";
import { pendingSignals, publishSignal } from "./agent-event-bus";
import { distillFromConversation, shouldDistillConversation } from "./agent-skill-distill";
import { recordRun, getQualityState } from "./agent-quality";
import { normalizeAgentType } from "./agent-team-registry";
import { notify } from "./notifications";
import { getActiveAccount } from "./account-lifecycle";
import { collectTurnUsage, type CollectTurnUsageRequest } from "./observability-collector";

// ---------------------------------------------------------------------------
// 编排入口
// ---------------------------------------------------------------------------

/**
 * 编排一次 Agent 回合（替代直接调 runAgentTurn 的入口）。
 *
 * 步骤：
 * 1. 构建用户画像 → 作为独立上下文注入系统提示（不拼进用户消息）
 * 2. 检查事件总线高优先级信号 → 如有，先处理
 * 3. 调 runAgentTurn（核心不变）
 * 4. 回合结束 → 成功提炼 + 质量更新
 *
 * no_raise：编排失败回退到直接调 runAgentTurn。
 */
export async function orchestrateTurn(opts: {
  conversationId: number;
  content: string;
  mode?: import("./agent").AgentMode;
  workspace?: string;
  onDelta?: (delta: string, kind: "content", messageId: number) => void;
  onTurnEnd?: (messageId: number) => void;
  insertUserMessage?: boolean;
  files?: { name: string; content: string }[];
  imagePaths?: string[];
  headless?: boolean;
  turnUsage?: Pick<
    CollectTurnUsageRequest,
    "tokenBreakdown" | "modelIds" | "taskType" | "durationMs"
  >;
}): Promise<{ ok: boolean; error?: string }> {
  const { conversationId, content } = opts;

  // 1. 构建用户画像 —— 只作为系统提示里的「历史背景」传给 runAgentTurn。
  //    绝不能再拼进 user content：那会落库成用户消息，导致任务锚定 / 压缩守卫 /
  //    语义预筛把「最近关注」里的旧任务当成当前指令（实测弱模型因此转去搜
  //    3 分钟前的 AI 新闻，并反问「请重新描述最初的任务」）。
  let enrichedContent = content;
  let profileContext = "";
  try {
    const workspace = opts.workspace ?? getConversationWorkspace(conversationId);
    if (workspace) {
      profileContext = buildUserProfile(workspace);
    }
  } catch (e) {
    logEvent({
      level: "debug",
      source: "agent",
      event: "orchestrate.profile_failed",
      message: `用户画像注入失败，回退到无画像：${e instanceof Error ? e.message : String(e)}`,
    });
  }

  // 2. 检查事件总线高优先级信号
  try {
    const highPrioritySignals = pendingSignals().filter((s) => s.priority === "high");
    if (highPrioritySignals.length > 0 && !isAgentRunning(conversationId)) {
      // 有高优先级信号但不在本会话中——不抢占，只标记
      // （信号由 patrol 循环处理，这里只确保 Agent 知道有信号）
      for (const sig of highPrioritySignals.slice(0, 3)) {
        if (!enrichedContent.includes(sig.summary.slice(0, 50))) {
          enrichedContent += `\n\n[环境信号] ${sig.summary}`;
        }
      }
    }
  } catch {
    // 事件总线检查失败不影响回合
  }

  // 3. 调 runAgentTurn（核心不变）。titleSource / profileContext 分开传：
  //    content 保持用户原始输入，画像只进系统提示。
  const result = await runAgentTurn({
    conversationId,
    content: enrichedContent,
    titleSource: content,
    profileContext,
    mode: opts.mode,
    workspace: opts.workspace,
    onDelta: opts.onDelta,
    onTurnEnd: opts.onTurnEnd,
    insertUserMessage: opts.insertUserMessage,
    files: opts.files,
    imagePaths: opts.imagePaths,
    headless: opts.headless,
  });

  // 3.5 可观测采集（no_raise，采集失败不阻塞回合）
  if (opts.turnUsage) {
    try {
      const acct = getActiveAccount();
      const turnId = `turn-${conversationId}-${acct.accountId}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
      void collectTurnUsage({
        conversationId,
        turnId,
        accountId: acct.accountId,
        tokenBreakdown: opts.turnUsage.tokenBreakdown,
        modelIds: opts.turnUsage.modelIds,
        taskType: opts.turnUsage.taskType,
        durationMs: opts.turnUsage.durationMs,
        success: result.ok,
      }).catch(() => undefined);
    } catch {
      // no_raise
    }
  }

  // 4. 回合结束 → 后处理（异步，不阻塞返回）
  if (result.ok) {
    void postTurnProcessing(conversationId, opts.workspace).catch(() => undefined);
  } else {
    // 失败 → 发信号到总线
    try {
      publishSignal({
        source: "app_log_error",
        priority: "low",
        summary: `Agent 回合失败（会话 ${conversationId}）：${result.error?.slice(0, 200) ?? "未知错误"}`,
        detail: { conversationId, error: result.error },
        conversationId,
      });
    } catch {
      // no_raise
    }
  }

  return result;
}

// ---------------------------------------------------------------------------
// 后处理：技能提炼 + 质量更新
// ---------------------------------------------------------------------------

async function postTurnProcessing(conversationId: number, _workspace?: string): Promise<void> {
  try {
    // 获取最后一条助手消息
    const lastAssistant = db
      .select()
      .from(conversations)
      .where(eq(conversations.id, conversationId))
      .get();

    if (!lastAssistant) return;

    // 技能提炼
    try {
      const distillResult = distillFromConversation(conversationId, null);
      if (distillResult.ok && distillResult.skillId) {
        notify({
          kind: "info",
          title: "Agent 自动保存了技能",
          body: `技能 ID：${distillResult.skillId}（请审阅后决定是否启用）`,
          conversationId,
        });
      }
    } catch (e) {
      logEvent({
        level: "debug",
        source: "agent",
        event: "orchestrate.distill_failed",
        message: `技能提炼失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }

    // 质量更新（如果有子 Agent 运行）
    try {
      updateQualityFromEvents(conversationId);
    } catch (e) {
      logEvent({
        level: "debug",
        source: "agent",
        event: "orchestrate.quality_failed",
        message: `质量更新失败：${e instanceof Error ? e.message : String(e)}`,
      });
    }
  } catch {
    // no_raise
  }
}

/**
 * 从会话事件中提取子 Agent 运行结果，更新质量评分。
 */
function updateQualityFromEvents(conversationId: number): void {
  const events = db
    .select()
    .from(agentEvents)
    .where(eq(agentEvents.conversationId, conversationId))
    .orderBy(desc(agentEvents.id))
    .limit(100)
    .all();

  // 找到 subagent_start / subagent_end 对
  const subagentStarts = events.filter((e) => e.kind === "subagent_start");
  const subagentEnds = events.filter((e) => e.kind === "subagent_end");

  for (const start of subagentStarts) {
    const subagentId = start.subagentId;
    if (!subagentId) continue;

    const end = subagentEnds.find((e) => e.subagentId === subagentId);
    if (!end) continue;

    // 判断成功：end.output 以 "完成：" 开头
    const success = (end.output ?? "").startsWith("完成：") || (end.output ?? "").length > 10;

    // 提取类型
    const args = start.args as { subagent_type?: string; description?: string } | null;
    const agentType = normalizeAgentType(args?.subagent_type);

    // 统计工具调用
    const toolStarts = events.filter((e) => e.kind === "tool_start" && e.subagentId === subagentId);
    const stepCount = toolStarts.length;

    // 耗时
    const durationMs = (end.createdAt ?? Date.now()) - (start.createdAt ?? Date.now());

    recordRun(agentType, {
      success,
      steps: stepCount,
      durationMs,
      toolCalls: stepCount,
      verified: success,
    });
  }
}

// ---------------------------------------------------------------------------
// 辅助
// ---------------------------------------------------------------------------

function getConversationWorkspace(conversationId: number): string | undefined {
  try {
    const conv = db.select().from(conversations).where(eq(conversations.id, conversationId)).get();
    return conv?.workspace ?? undefined;
  } catch {
    return undefined;
  }
}

// ---------------------------------------------------------------------------
// 导出（供 RPC / 测试使用）
// ---------------------------------------------------------------------------

export { buildUserProfile, clearUserProfileCache, shouldDistillConversation, getQualityState };
