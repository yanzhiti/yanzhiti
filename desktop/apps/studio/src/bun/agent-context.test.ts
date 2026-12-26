import { beforeEach, describe, expect, test } from "bun:test";
import { rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import {
  SMALL_WINDOW_ACTIVE_BUDGET,
  contextBudgetTokens,
  clearContextOverflow,
  contextOverflowCountOf,
  contextUsage,
  contextWindowTokens,
  describeContextUsage,
  forgetPromptTokens,
  planWindowCorrection,
  rememberContextOverflow,
  rememberLiveContextUsage,
  rememberPromptTokens,
  resetContextUsageCache,
} from "./agent-context";
import { buildGguf, kvU32 } from "./model-context-limit.test";
import * as Chat from "./chat";
import { db } from "./db";
import { messages } from "./db/schema";
import { updateSettings } from "./db/settings";
import { buildReadOnlyTools } from "./agent-tools";

/**
 * 上下文占用（对齐 Codex 的 get_context_remaining / 状态行）。
 *
 * 两个来源：会话内有实测用量时用实测（服务端 usage.prompt_tokens），
 * 否则按消息估算 —— 估算用的必须是**压缩那套** token 估算，
 * 否则"占用条"和"什么时候开始裁历史"会对不上。
 */
beforeEach(() => {
  resetContextUsageCache();
  updateSettings({ SERVER_CTX_SIZE: "8192" });
});

describe("预算与窗口", () => {
  test("预算：大窗口按 60%，小窗口收紧到活跃上限（与压缩算法一致）", () => {
    expect(contextWindowTokens()).toBe(8192);
    expect(contextBudgetTokens(8192)).toBe(Math.floor(8192 * 0.6));
    expect(contextBudgetTokens(1000)).toBe(600);
    // 窗口极小时仍有下限，与 transformContext 的 max(256, …) 对齐。
    expect(contextBudgetTokens(100)).toBe(256);
    // 标称 32K / 64K 的本地小模型：活跃区收到 16K，别撑满窗口再压。
    expect(contextBudgetTokens(32768)).toBe(SMALL_WINDOW_ACTIVE_BUDGET);
    expect(contextBudgetTokens(65536)).toBe(SMALL_WINDOW_ACTIVE_BUDGET);
    // 128K 以上的强模型不收紧，按 60% 走。
    expect(contextBudgetTokens(131072)).toBe(Math.floor(131072 * 0.6));
  });

  test("窗口设置非法时回落 32768", () => {
    updateSettings({ SERVER_CTX_SIZE: "0" });
    expect(contextWindowTokens()).toBe(32768);
    updateSettings({ SERVER_CTX_SIZE: "65536" });
    expect(contextWindowTokens()).toBe(65536);
  });

  test("手动窗口超过当前模型原生上限：钳到原生值（与服务端同口径）", () => {
    // 假 GGUF：原生 16384。手动设 32768 → 生效窗口必须是 16384，
    // 否则 pi-ai 按 32768 算输出预算，服务端实际只有 16384，请求必被拒。
    const gguf = join(tmpdir(), `yanzhiti-agent-ctx-${Date.now()}.gguf`);
    writeFileSync(gguf, buildGguf([kvU32("llama.context_length", 16384)]));
    try {
      updateSettings({ LOCAL_MODEL_PATH: gguf, SERVER_CTX_SIZE: "32768" });
      expect(contextWindowTokens()).toBe(16384);
      // 手动值低于原生上限：不往上抬
      updateSettings({ SERVER_CTX_SIZE: "8192" });
      expect(contextWindowTokens()).toBe(8192);
      // 模型路径清空（MLX / 远端）：探测不到就放行
      updateSettings({ LOCAL_MODEL_PATH: "" });
      updateSettings({ SERVER_CTX_SIZE: "32768" });
      expect(contextWindowTokens()).toBe(32768);
    } finally {
      updateSettings({ LOCAL_MODEL_PATH: "", SERVER_CTX_SIZE: "8192" });
      rmSync(gguf, { force: true });
    }
  });
});

describe("占用计算", () => {
  test("没有实测时按消息估算，系统提示也算进去", () => {
    const conversation = Chat.createConversation("上下文估算", "agent");
    db.insert(messages)
      .values({
        conversationId: conversation.id,
        role: "user",
        content: "这是一段用来占用上下文的中文内容。",
      })
      .run();

    const usage = contextUsage(conversation.id, { systemPromptTokens: 500 });
    expect(usage.source).toBe("estimate");
    expect(usage.usedTokens).toBeGreaterThan(500);
    expect(usage.remainingTokens).toBe(usage.budgetTokens - usage.usedTokens);
  });

  test("有实测用量时用实测值（服务端说的才算数）", () => {
    const conversation = Chat.createConversation("上下文实测", "agent");
    rememberPromptTokens(conversation.id, 6000);
    const usage = contextUsage(conversation.id);
    expect(usage.source).toBe("usage");
    expect(usage.usedTokens).toBe(6000);
    expect(usage.percent).toBe(Math.min(100, Math.round((6000 / (8192 * 0.6)) * 100)));
    expect(usage.percent).toBe(100); // 6000 > 4915，已经到压缩线

    forgetPromptTokens(conversation.id);
    expect(contextUsage(conversation.id).source).toBe("estimate");
  });
});

describe("超窗压力记账", () => {
  test("连续溢出累加；拿到实测 usage（请求真的放进窗口了）就清零", () => {
    const conversation = Chat.createConversation("超窗压力", "agent");
    expect(contextOverflowCountOf(conversation.id)).toBe(0);

    expect(rememberContextOverflow(conversation.id)).toBe(1);
    expect(contextOverflowCountOf(conversation.id)).toBe(1);
    expect(rememberContextOverflow(conversation.id)).toBe(2);
    expect(contextOverflowCountOf(conversation.id)).toBe(2);

    // 压力只认这个会话：别的会话不受牵连。
    const other = Chat.createConversation("超窗压力-旁观者", "agent");
    expect(contextOverflowCountOf(other.id)).toBe(0);

    // 超窗错误响应没有 usage；一旦拿到实测值，说明请求发进去了 —— 压力解除。
    rememberPromptTokens(conversation.id, 3000);
    expect(contextOverflowCountOf(conversation.id)).toBe(0);

    // 解除后再次溢出从 1 重新数（锯齿自愈：放宽 → 溢出 → 收紧，而不是永远勒紧）。
    expect(rememberContextOverflow(conversation.id)).toBe(1);
  });

  test("失败步骤写实测但不清压力（传 false）——重试循环里 overflowCount 持续累加", () => {
    const conversation = Chat.createConversation("超窗失败步骤", "agent");
    expect(rememberContextOverflow(conversation.id)).toBe(1);
    // 失败的 400 响应也带了一笔 usage：记实测供 scale 校准，但不清溢出压力。
    rememberPromptTokens(conversation.id, 33822, false);
    expect(contextOverflowCountOf(conversation.id)).toBe(1);
    expect(rememberContextOverflow(conversation.id)).toBe(2);
    // 再记一笔失败实测，压力仍是 2，不塌回 1。
    rememberPromptTokens(conversation.id, 30000, false);
    expect(contextOverflowCountOf(conversation.id)).toBe(2);
    expect(rememberContextOverflow(conversation.id)).toBe(3);

    // 只有成功请求（默认 clearOverflow=true）才解除压力。
    rememberPromptTokens(conversation.id, 12000);
    expect(contextOverflowCountOf(conversation.id)).toBe(0);
  });

  test("forgetPromptTokens 连压力一起清（换模型 / 重建会话不背旧账）", () => {
    const conversation = Chat.createConversation("超窗压力清理", "agent");
    rememberContextOverflow(conversation.id);
    forgetPromptTokens(conversation.id);
    expect(contextOverflowCountOf(conversation.id)).toBe(0);
  });
});

describe("给模型看的状态文案", () => {
  test("接近压缩线时提示先记录进度", () => {
    const text = describeContextUsage({
      windowTokens: 8192,
      budgetTokens: 4915,
      usedTokens: 4600,
      remainingTokens: 315,
      percent: 94,
      source: "usage",
    });
    expect(text).toContain("压缩线");
    expect(text).toContain("todo_write");
  });

  test("占用过半时提示少读一点", () => {
    const text = describeContextUsage({
      windowTokens: 8192,
      budgetTokens: 4915,
      usedTokens: 3000,
      remainingTokens: 1915,
      percent: 61,
      source: "estimate",
    });
    expect(text).toContain("一半以上");
  });

  test("空闲时不啰嗦", () => {
    const text = describeContextUsage({
      windowTokens: 8192,
      budgetTokens: 4915,
      usedTokens: 100,
      remainingTokens: 4815,
      percent: 2,
      source: "estimate",
    });
    expect(text).not.toContain("压缩线");
    expect(text).not.toContain("一半以上");
  });
});

describe("工具面", () => {
  test("get_context_remaining 是只读工具，且需要会话上下文", async () => {
    const conversation = Chat.createConversation("上下文工具", "agent");
    const tools = buildReadOnlyTools({
      workspace: "/tmp/ws",
      allowShell: false,
      conversationId: conversation.id,
      systemPromptTokens: 700,
    });
    const tool = tools.find((item) => item.name === "get_context_remaining");
    expect(tool).toBeDefined();
    const result = (await tool!.execute("ctx", {})) as { content: { text?: string }[] };
    expect(result.content[0]?.text ?? "").toContain("上下文窗口");

    // 没有会话（子智能体 / 一次性调用）时明确报错，而不是给一个假数字。
    const bare = buildReadOnlyTools({ workspace: "/tmp/ws", allowShell: false });
    const bareResult = (await bare
      .find((item) => item.name === "get_context_remaining")!
      .execute("ctx", {})) as {
      content: { text?: string }[];
    };
    expect(bareResult.content[0]?.text ?? "").toContain("only available inside a conversation");
  });
});

describe("planWindowCorrection（报错真实窗口的自动校正判定）", () => {
  beforeEach(() => {
    updateSettings({ SERVER_MODE: "remote", REMOTE_CTX_SIZE: "262144", SERVER_CTX_SIZE: "32768" });
  });

  test("网关真实窗口明显更小时 → 校正远端窗口", () => {
    expect(planWindowCorrection(49152, 262144)).toEqual({
      key: "REMOTE_CTX_SIZE",
      value: 49152,
    });
  });

  test("本地模式写 SERVER_CTX_SIZE", () => {
    updateSettings({ SERVER_MODE: "local" });
    expect(planWindowCorrection(8192, 32768)).toEqual({
      key: "SERVER_CTX_SIZE",
      value: 8192,
    });
  });

  test("没解析出 / 不比当前小 / 差异在 5% 内 → 不校正", () => {
    expect(planWindowCorrection(null, 262144)).toBeNull();
    expect(planWindowCorrection(300000, 262144)).toBeNull();
    expect(planWindowCorrection(260000, 262144)).toBeNull();
    expect(planWindowCorrection(0, 262144)).toBeNull();
  });

  test("下限保护：解析值 < 1024 视为不可信，不校正", () => {
    expect(planWindowCorrection(512, 262144)).toBeNull();
  });
});

describe("clearContextOverflow（整轮成功才解除压力）", () => {
  test("显式清理由成功收尾触发；中途 usage 不清", () => {
    const conversation = Chat.createConversation("整轮成功清压力", "agent");
    rememberContextOverflow(conversation.id);
    rememberContextOverflow(conversation.id);
    expect(contextOverflowCountOf(conversation.id)).toBe(2);
    // 中途成功工具的 usage（传 false）不清压力
    rememberPromptTokens(conversation.id, 12000, false);
    expect(contextOverflowCountOf(conversation.id)).toBe(2);
    // 整轮成功显式清
    clearContextOverflow(conversation.id);
    expect(contextOverflowCountOf(conversation.id)).toBe(0);
  });
});

describe("rememberLiveContextUsage（回合进行中的实时占用）", () => {
  test("TTL 内优先返回实时值，forget 后回落到估算", () => {
    const id = 987654;
    resetContextUsageCache();
    rememberPromptTokens(id, 5000);
    rememberLiveContextUsage(id, {
      windowTokens: 32768,
      budgetTokens: 16384,
      usedTokens: 8192,
      source: "estimate",
    });
    const live = contextUsage(id);
    expect(live.usedTokens).toBe(8192);
    expect(live.percent).toBe(50);
    expect(live.remainingTokens).toBe(8192);

    forgetPromptTokens(id);
    const after = contextUsage(id);
    // 没有实测、DB 也没有历史 → 估算为 0（但不再返回刚才的实时值）。
    expect(after.usedTokens).toBe(0);
  });

  test("percent 超过预算时封顶 100", () => {
    const id = 987655;
    resetContextUsageCache();
    rememberLiveContextUsage(id, {
      windowTokens: 32768,
      budgetTokens: 1000,
      usedTokens: 5000,
      source: "usage",
    });
    const usage = contextUsage(id);
    expect(usage.percent).toBe(100);
    expect(usage.remainingTokens).toBe(0);
  });
});
