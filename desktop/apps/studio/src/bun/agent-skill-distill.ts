/**
 * 成功流程自动提炼（对齐 Lauren Ten #3：做对一次就保存为 Skill）。
 *
 * **核心理念**：Agent 做对一次就自动保存——不等人提醒。
 *
 * 触发条件（全部满足才提炼）：
 * 1. 这轮用了 ≥ 3 个工具调用（有复杂流程值得存）
 * 2. 没有失败重试（一次做对）
 * 3. 有实际产物（文件变更 / 命令执行结果）
 * 4. verify-gate 通过（如果有）
 *
 * 提炼流程：
 * 1. 从 agent_events 提取工具调用序列
 * 2. 生成 SKILL.md 草案（frontmatter + 步骤 + 约束）
 * 3. 落盘到 ~/.agents/skills/auto/<auto-id>/
 * 4. 通知用户"Agent 自动保存了一个技能"
 *
 * 安全约束：
 * - 标记 auto-generated: true，与人工创建的区分
 * - 不覆盖已有技能（safeName + 查重）
 * - 最多保留 20 个自动 Skill（超出按使用频率淘汰）
 * - 自动 Skill 不自动启用——用户确认后才进入系统提示
 *
 * 设计约束：
 * - no_raise：提炼失败不影响回合结果
 * - 异步执行：不阻塞 runAgentTurn 的返回
 */
import { and, asc, eq } from "drizzle-orm";

import { db } from "./db";
import { agentEvents, conversations, messages } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { createSkill } from "./skills/evolution";

// ---------------------------------------------------------------------------
// 配置
// ---------------------------------------------------------------------------

export function skillDistillEnabled(): boolean {
  try {
    return getSetting("AGENT_SKILL_DISTILL") !== "0";
  } catch {
    return true; // 默认开启
  }
}

export function skillDistillMinTools(): number {
  try {
    const n = Number(getSetting("AGENT_SKILL_DISTILL_MIN_TOOLS"));
    return Number.isFinite(n) && n >= 2 ? n : 3;
  } catch {
    return 3;
  }
}

export function maxAutoSkills(): number {
  return 20;
}

// ---------------------------------------------------------------------------
// 条件评估
// ---------------------------------------------------------------------------

interface DistillCheckResult {
  shouldDistill: boolean;
  reason?: string;
  toolCallCount: number;
  hadRetry: boolean;
  hadArtifact: boolean;
}

/**
 * 评估一个回合是否值得提炼为 Skill。
 *
 * 只读 DB，不修改任何状态。no_raise。
 */
export function shouldDistillConversation(
  conversationId: number,
  messageId: number | null,
): DistillCheckResult {
  try {
    if (!skillDistillEnabled()) {
      return {
        shouldDistill: false,
        reason: "disabled",
        toolCallCount: 0,
        hadRetry: false,
        hadArtifact: false,
      };
    }

    // 获取这条助手消息相关的所有事件
    const events = messageId
      ? db
          .select()
          .from(agentEvents)
          .where(eq(agentEvents.messageId, messageId))
          .orderBy(asc(agentEvents.id))
          .all()
      : db
          .select()
          .from(agentEvents)
          .where(eq(agentEvents.conversationId, conversationId))
          .orderBy(asc(agentEvents.id))
          .all();

    // 统计工具调用
    const toolStarts = events.filter((e) => e.kind === "tool_start");
    const toolEnds = events.filter((e) => e.kind === "tool_end");
    const toolCallCount = toolStarts.length;

    if (toolCallCount < skillDistillMinTools()) {
      return {
        shouldDistill: false,
        reason: `工具调用数 ${toolCallCount} < ${skillDistillMinTools()}`,
        toolCallCount,
        hadRetry: false,
        hadArtifact: false,
      };
    }

    // 检查重试（retry 事件表示失败重发）
    const hadRetry = events.some((e) => e.kind === "status" && (e.output ?? "").includes("重试"));

    // 检查产物（tool_end 有 write_file / bash 等修改类工具的结果）
    const artifactTools = new Set([
      "write_file",
      "bash",
      "write_plan",
      "create_skill",
      "write_skill",
    ]);
    const hadArtifact = toolEnds.some((e) => e.toolName && artifactTools.has(e.toolName));

    if (hadRetry) {
      return {
        shouldDistill: false,
        reason: "有失败重试（不是一次做对）",
        toolCallCount,
        hadRetry,
        hadArtifact,
      };
    }

    if (!hadArtifact) {
      return {
        shouldDistill: false,
        reason: "无实际产物（只有只读操作）",
        toolCallCount,
        hadRetry,
        hadArtifact,
      };
    }

    return { shouldDistill: true, toolCallCount, hadRetry, hadArtifact };
  } catch (e) {
    return {
      shouldDistill: false,
      reason: `评估异常：${e instanceof Error ? e.message : String(e)}`,
      toolCallCount: 0,
      hadRetry: false,
      hadArtifact: false,
    };
  }
}

// ---------------------------------------------------------------------------
// 提炼
// ---------------------------------------------------------------------------

/**
 * 从会话事件提取工具调用序列，生成 SKILL.md 草案。
 */
export function distillFromConversation(
  conversationId: number,
  messageId: number | null,
): { ok: boolean; skillId?: string; reason?: string } {
  try {
    const check = shouldDistillConversation(conversationId, messageId);
    if (!check.shouldDistill) {
      return { ok: false, reason: check.reason };
    }

    // 获取用户消息（任务描述）
    const conv = db.select().from(conversations).where(eq(conversations.id, conversationId)).get();
    if (!conv) return { ok: false, reason: "会话不存在" };

    // 获取事件序列
    const events = messageId
      ? db
          .select()
          .from(agentEvents)
          .where(eq(agentEvents.messageId, messageId))
          .orderBy(asc(agentEvents.id))
          .all()
      : db
          .select()
          .from(agentEvents)
          .where(eq(agentEvents.conversationId, conversationId))
          .orderBy(asc(agentEvents.id))
          .all();

    // 提取工具调用步骤
    const steps: { tool: string; summary: string }[] = [];
    for (const ev of events) {
      if (ev.kind === "tool_end" && ev.toolName) {
        const output = (ev.output ?? "").slice(0, 200);
        steps.push({ tool: ev.toolName, summary: output });
      }
    }

    if (steps.length < 2) return { ok: false, reason: "有效步骤不足" };

    // 获取最后一条用户消息作为任务描述
    const userMsgs = db
      .select()
      .from(messages)
      .where(and(eq(messages.conversationId, conversationId), eq(messages.role, "user")))
      .all();
    const lastUserMsg = userMsgs[userMsgs.length - 1];
    const taskDescription = lastUserMsg?.content?.slice(0, 200) ?? "自动提炼的技能";

    // 生成 Skill ID
    const skillId = `auto-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;

    // 生成 SKILL.md 内容
    const content = generateSkillMd(taskDescription, steps, conversationId);

    // 写入中央库
    const result = createSkill(skillId, content, {
      description: `自动提炼：${taskDescription.slice(0, 100)}`,
      reason: `从会话 ${conversationId} 自动提炼（${steps.length} 步）`,
    });

    if (!result.ok) {
      return { ok: false, reason: result.reason ?? "写入失败" };
    }

    logEvent({
      level: "info",
      source: "agent",
      event: "agent.distill.created",
      message: `自动提炼技能：${skillId}（从会话 ${conversationId}，${steps.length} 步）`,
      detail: {
        skillId,
        conversationId,
        stepCount: steps.length,
        taskDescription: taskDescription.slice(0, 100),
      },
    });

    return { ok: true, skillId };
  } catch (e) {
    logEvent({
      level: "warn",
      source: "agent",
      event: "agent.distill.error",
      message: `技能提炼失败：${e instanceof Error ? e.message : String(e)}`,
    });
    return { ok: false, reason: String(e) };
  }
}

// ---------------------------------------------------------------------------
// SKILL.md 生成
// ---------------------------------------------------------------------------

/**
 * 从工具调用步骤生成 SKILL.md 草案。
 */
export function generateSkillMd(
  taskDescription: string,
  steps: { tool: string; summary: string }[],
  conversationId: number,
): string {
  const lines: string[] = [];

  lines.push("---");
  lines.push(`name: auto-distilled-skill`);
  lines.push(`description: 自动提炼的工作流程（来自会话 ${conversationId}）`);
  lines.push(`auto-generated: true`);
  lines.push(`source-conversation-id: ${conversationId}`);
  lines.push(`created-at: ${new Date().toISOString()}`);
  lines.push("---");
  lines.push("");
  lines.push(`# 自动提炼技能`);
  lines.push("");
  lines.push(`> 本技能由 Agent 自动提炼自会话 ${conversationId}，尚未经人工审核。`);
  lines.push(`> 请审阅后决定是否启用。如不需要可直接删除。`);
  lines.push("");
  lines.push("## 任务描述");
  lines.push("");
  lines.push(taskDescription);
  lines.push("");
  lines.push("## 执行步骤");
  lines.push("");

  for (let i = 0; i < steps.length; i++) {
    const step = steps[i];
    if (!step) continue;
    lines.push(`${i + 1}. **${step.tool}**：${step.summary.slice(0, 150)}`);
  }

  lines.push("");
  lines.push("## 约束");
  lines.push("");
  lines.push("- 本技能为自动生成，步骤可能不完整或有冗余");
  lines.push("- 使用前请人工审核步骤是否正确");
  lines.push("- 如步骤涉及危险操作（删除/覆盖），请额外确认");
  lines.push("");

  return lines.join("\n");
}
