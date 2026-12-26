/**
 * 用户画像注入（对齐 Lauren Ten #6：把 AI 当刚入职的实习生）。
 *
 * **核心理念**：先介绍身份和痛点，再问怎么帮忙。
 * Agent 知道自己是谁（IDENTITY_SYSTEM_PROMPT），但不知道用户是谁、在做什么项目、
 * 工作习惯是什么。本模块自动生成用户画像，注入到系统提示。
 *
 * 数据源（全部只读，不修改状态）：
 * 1. workspace 的 AGENTS.md / README.md（项目背景）
 * 2. 最近 5 条会话的标题 + 最后一条用户消息（当前关注点）
 * 3. skill_usage 表最近 10 次技能使用（工作习惯）
 * 4. agent_events 中最近的 tool_start 事件（偏好工具）
 * 5. agent-event-bus 的 pendingSignals（当前痛点）
 *
 * 设计约束：
 * - 不跨 workspace 聚合（切项目 = 切画像）
 * - 缓存 5 分钟（不每轮重算）
 * - no_raise：任何数据源查询失败不影响 Agent 回合
 * - 隐私：只读 DB，不发送任何数据到外部
 */
import { and, desc, eq } from "drizzle-orm";
import { existsSync, readFileSync } from "fs";
import { join } from "path";

import { db } from "./db";
import { agentEvents, conversations, messages, skillUsage } from "./db/schema";
import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { pendingSignals } from "./agent-event-bus";
import { loadProjectInstructions } from "./agent-instructions";
import { stripInjectedProfilePrefix } from "../shared/profile-prefix";

export { stripInjectedProfilePrefix };

// ---------------------------------------------------------------------------
// 配置
// ---------------------------------------------------------------------------

export function userProfileEnabled(): boolean {
  try {
    return getSetting("AGENT_USER_PROFILE") !== "0";
  } catch {
    return true;
  }
}

export function userProfileCacheMs(): number {
  try {
    const n = Number(getSetting("AGENT_USER_PROFILE_CACHE_MS"));
    return Number.isFinite(n) && n >= 0 ? n : 300_000; // 5 分钟
  } catch {
    return 300_000;
  }
}

// ---------------------------------------------------------------------------
// 缓存
// ---------------------------------------------------------------------------

interface CachedProfile {
  workspace: string;
  text: string;
  builtAt: number;
}

let cached: CachedProfile | null = null;

/** 清除缓存（测试用 / workspace 切换时）。 */
export function clearUserProfileCache(): void {
  cached = null;
}

/**
 * 剥离编排层注入的画像前缀（实现在 ../shared/profile-prefix，零依赖纯函数）。
 *
 * 下游凡是"只该看用户说了什么"的场景（首条消息自动命名、任务锚定、压缩守卫等）
 * 必须先过这里——否则标题永远落在画像固定的第一行「# 用户画像 ## 当前…」上，
 * 所有会话同名；更严重的是弱模型会把「最近关注」里的旧任务当成当前指令。
 * 没有画像前缀（或结构不完整）时原样返回。
 */

/**
 * 从一条历史消息原文提取「最近关注」用的干净摘要。
 *
 * 事故实证（conv39，2026-12-09）：过去 buildFocusSection 直接对历史消息 content
 * 取 slice(0,100) 拼进画像，而落库 content 本身是编排层注入过画像的原文
 * （profile + `---` + 真实输入）——于是上一轮的画像块、「学习源码写入
 * docs/架构学习笔记-第N次.md」「只回复两个字：收到」等历史指令被整段复制进新
 * 一轮画像，形成污染自我复制：弱模型把历史任务当成当前指令，真实任务
 * 「更新 README.MD」被埋在画像底部，最终 40 次空转被闸门中止。
 *
 * 修法：先剥画像前缀只取真实输入，再压成单行并截断，杜绝多行指令块进入画像。
 */
export function focusSnippet(rawContent: string | undefined, maxChars = 100): string {
  const real = stripInjectedProfilePrefix(rawContent ?? "").trim();
  if (!real) return "";
  // 多行输入压成单行，避免历史里的换行指令块整段带进来
  const singleLine = real
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean)
    .join(" ");
  return singleLine.slice(0, maxChars);
}

// ---------------------------------------------------------------------------
// 画像构建
// ---------------------------------------------------------------------------

/**
 * 构建用户画像文本，注入到系统提示。
 *
 * no_raise：任何异常返回空字符串（不阻断 Agent 回合）。
 */
export function buildUserProfile(workspace: string): string {
  try {
    if (!userProfileEnabled()) return "";

    // 缓存命中
    if (
      cached &&
      cached.workspace === workspace &&
      Date.now() - cached.builtAt < userProfileCacheMs()
    ) {
      return cached.text;
    }

    const parts: string[] = [];

    // 1. 项目背景
    const projectSection = buildProjectSection(workspace);
    if (projectSection) parts.push(projectSection);

    // 2. 当前关注
    const focusSection = buildFocusSection();
    if (focusSection) parts.push(focusSection);

    // 3. 工作习惯
    const habitSection = buildHabitSection();
    if (habitSection) parts.push(habitSection);

    // 4. 当前痛点
    const painSection = buildPainSection();
    if (painSection) parts.push(painSection);

    const text = parts.length > 0 ? `\n# 用户画像\n${parts.join("\n\n")}\n` : "";

    cached = { workspace, text, builtAt: Date.now() };
    return text;
  } catch (e) {
    logEvent({
      level: "debug",
      source: "agent",
      event: "agent.user_profile.error",
      message: `用户画像构建失败：${e instanceof Error ? e.message : String(e)}`,
    });
    return "";
  }
}

// ---------------------------------------------------------------------------
// 数据源构建（每个独立 try/catch）
// ---------------------------------------------------------------------------

function buildProjectSection(workspace: string): string {
  try {
    const lines: string[] = ["## 当前项目"];

    // AGENTS.md
    const instructions = loadProjectInstructions(workspace);
    if (instructions.section) {
      // 取 AGENTS.md 的第一段描述（截断到 200 字符）
      const firstPara = instructions.section.split("\n").slice(0, 3).join(" ").slice(0, 200);
      lines.push(firstPara);
    } else {
      // 回退：README.md 第一行
      const readme = join(workspace, "README.md");
      if (existsSync(readme)) {
        const content = readFileSync(readme, "utf8");
        const titleLine = content.split("\n").find((l) => l.trim().startsWith("#"));
        if (titleLine) lines.push(titleLine.replace(/^#+\s*/, "").slice(0, 200));
        else lines.push(`工作区：${workspace}`);
      } else {
        lines.push(`工作区：${workspace}`);
      }
    }

    return lines.length > 1 ? lines.join("\n") : "";
  } catch {
    return "";
  }
}

function buildFocusSection(): string {
  try {
    // 最近 5 条会话
    const recentConvs = db
      .select()
      .from(conversations)
      .orderBy(desc(conversations.updatedAt))
      .limit(5)
      .all();

    if (recentConvs.length === 0) return "";

    const lines: string[] = ["## 最近关注"];

    for (const conv of recentConvs) {
      // 获取最后一条用户消息
      const lastUserMsg = db
        .select()
        .from(messages)
        .where(and(eq(messages.conversationId, conv.id), eq(messages.role, "user")))
        .orderBy(desc(messages.id))
        .limit(1)
        .all();

      const title = conv.title || "(无标题)";
      // 剥掉历史消息自带的画像前缀再取摘要，杜绝画像块 + 历史指令自我复制进新一轮画像
      const lastMsg = focusSnippet(lastUserMsg[0]?.content);
      const age = Date.now() - (conv.updatedAt ?? 0);
      const ageStr =
        age < 3600_000
          ? `${Math.round(age / 60_000)} 分钟前`
          : age < 86400_000
            ? `${Math.round(age / 3600_000)} 小时前`
            : `${Math.round(age / 86400_000)} 天前`;

      lines.push(`- ${title}（${ageStr}）：${lastMsg}`);
    }

    return lines.join("\n");
  } catch {
    return "";
  }
}

function buildHabitSection(): string {
  try {
    // 最近 10 次技能使用
    const recentSkills = db.select().from(skillUsage).orderBy(desc(skillUsage.id)).limit(10).all();

    // 最近 20 次 tool_start 事件
    const recentTools = db
      .select()
      .from(agentEvents)
      .where(eq(agentEvents.kind, "tool_start"))
      .orderBy(desc(agentEvents.id))
      .limit(20)
      .all();

    if (recentSkills.length === 0 && recentTools.length === 0) return "";

    const lines: string[] = ["## 工作习惯"];

    // 工具偏好
    if (recentTools.length > 0) {
      const toolCounts = new Map<string, number>();
      for (const ev of recentTools) {
        if (ev.toolName) {
          toolCounts.set(ev.toolName, (toolCounts.get(ev.toolName) ?? 0) + 1);
        }
      }
      const sortedTools = [...toolCounts.entries()].sort((a, b) => b[1] - a[1]).slice(0, 5);
      if (sortedTools.length > 0) {
        lines.push(
          `- 常用工具：${sortedTools.map(([name, count]) => `${name}(${count})`).join("、")}`,
        );
      }
    }

    // 技能偏好
    if (recentSkills.length > 0) {
      const skillIds = [...new Set(recentSkills.map((s) => s.skillId))];
      lines.push(`- 近期使用技能：${skillIds.slice(0, 5).join("、")}`);
    }

    // 工作风格判断
    if (recentTools.length > 0) {
      const toolNames = recentTools.map((t) => t.toolName).filter(Boolean) as string[];
      // desc(id) 排序：索引越小 = 事件越近期。
      // read 索引 > write 索引 → read 更早发生 → 先读再改（谨慎型）；
      // read 索引 < write 索引 → write 更早发生 → 直接动手（果决型）。
      const hasReadFirst = toolNames.indexOf("read_file") > toolNames.indexOf("write_file");
      if (toolNames.includes("read_file") && toolNames.includes("write_file")) {
        lines.push(hasReadFirst ? "- 偏好先读再改（谨慎型）" : "- 偏好直接动手（果决型）");
      }
      if (toolNames.includes("bash") && toolNames.filter((t) => t === "bash").length > 5) {
        lines.push("- 重度依赖命令行");
      }
    }

    return lines.length > 1 ? lines.join("\n") : "";
  } catch {
    return "";
  }
}

function buildPainSection(): string {
  try {
    const pending = pendingSignals();
    if (pending.length === 0) return "";

    const lines: string[] = ["## 当前痛点"];
    const high = pending.filter((s) => s.priority === "high");
    const topHigh = high[0];
    if (topHigh) {
      lines.push(`- ${topHigh.summary}`);
    } else if (pending.length > 2) {
      lines.push(`- 有 ${pending.length} 个待处理信号`);
    } else {
      return ""; // 少量低优先级信号不展示
    }

    return lines.join("\n");
  } catch {
    return "";
  }
}
