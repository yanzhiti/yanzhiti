/**
 * 阶段 1.5：abort 结构化交接卡 —— 强制落库 + UI 可见 + 持久化层可断言。
 *
 * 关键背景：terminate 会真的停止工具循环，没有下一次模型调用来读 doomLoopBreakPrompt，
 * 所以交接卡必须由代码直接落库(agent_events) + 并入 assistant 消息 content，
 * 不能依赖模型自觉。本测试钉住这条安全网。
 */
import { describe, expect, test } from "bun:test";
import {
  buildHandoffCard,
  renderHandoffCard,
  composeAssistantTextWithHandoff,
  isTerminalDoomSignal,
  type DoomLoopSignal,
} from "./agent-doom-loop";
import { listAgentEvents } from "./agent";
import * as Chat from "./chat";
import { db } from "./db";
import { agentEvents, messages } from "./db/schema";
import { readFileSync } from "node:fs";
import { eq } from "drizzle-orm";

const abortSignal: DoomLoopSignal = {
  type: "repeated_no_progress",
  reason: "同一操作连续成功 9 次但无进展（疑似弱模型死循环）",
  action: "stop",
  stage: "abort",
  streak: 9,
  loopKey: "todo_write:contents:948a0d55",
  signature: "todo_write:{...}",
  softGoal: "梳理核心模块与数据流",
};

describe("阶段1.5：结构化交接卡生成（纯函数）", () => {
  test("isTerminalDoomSignal：仅 stop 为真", () => {
    expect(isTerminalDoomSignal(abortSignal)).toBe(true);
    expect(isTerminalDoomSignal({ ...abortSignal, action: "warn" })).toBe(false);
    expect(isTerminalDoomSignal({ ...abortSignal, action: "interrupt" })).toBe(false);
  });

  test("buildHandoffCard 含全部必需字段：尝试动作/卡点/建议/streak/loopKey", () => {
    const card = buildHandoffCard(abortSignal, 1700000000000);
    expect(card.kind).toBe("doom_loop_handoff");
    expect(card.attempted).toContain("9 次");
    expect(card.attempted).toContain("948a0d55");
    expect(card.blocker).toContain("梳理核心模块与数据流");
    expect(card.suggestion).toContain("拆成");
    expect(card.streak).toBe(9);
    expect(card.loopKey).toBe("todo_write:contents:948a0d55");
    expect(card.stage).toBe("abort");
    expect(card.at).toBe(1700000000000);
  });

  test("renderHandoffCard 文本 UI 可见：含四段 + 标注非模型自述", () => {
    const text = renderHandoffCard(buildHandoffCard(abortSignal));
    expect(text).toContain("交接说明");
    expect(text).toContain("已尝试");
    expect(text).toContain("当前卡点");
    expect(text).toContain("建议下一步");
    expect(text).toContain("连续无进展 9 次");
    expect(text).toContain("948a0d55");
    expect(text).toContain("非模型自述");
  });
});

describe("阶段1.5：交接卡持久化层可断言", () => {
  test("交接卡写入 agent_events 后可读回，JSON 字段齐全", () => {
    const conv = Chat.createConversation("交接卡落库测试", "agent");
    const card = buildHandoffCard(abortSignal);
    db.insert(agentEvents)
      .values({
        conversationId: conv.id,
        kind: "status",
        toolName: "doom_loop_handoff",
        output: JSON.stringify(card),
      })
      .run();

    const events = listAgentEvents(conv.id);
    const handoff = events.find((e) => e.toolName === "doom_loop_handoff");
    expect(handoff).toBeDefined();
    const parsed = JSON.parse(handoff!.output!);
    expect(parsed.kind).toBe("doom_loop_handoff");
    expect(parsed.streak).toBe(9);
    expect(parsed.loopKey).toBe("todo_write:contents:948a0d55");
    expect(parsed.attempted).toContain("9 次");
    expect(parsed.blocker).toContain("梳理核心模块与数据流");
    expect(parsed.suggestion).toBeTruthy();
  });

  test("无软目标时交接卡卡点回落到 reason，不丢字段", () => {
    const card = buildHandoffCard({ ...abortSignal, softGoal: null });
    expect(card.blocker).toBe(abortSignal.reason);
    expect(card.softGoal).toBeNull();
  });
});

describe("阶段1.5：agent.ts 接线断言（交接卡真的会被落库 + 进消息流）", () => {
  const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

  test("abort 分支用 buildHandoffCard/isTerminalDoomSignal 构造交接卡", () => {
    expect(agentSrc).toContain("isTerminalDoomSignal(doomSignal)");
    expect(agentSrc).toContain("buildHandoffCard(doomSignal)");
    expect(agentSrc).toContain("session.forcedHandoffCard = card");
  });

  test("交接卡落库到 agent_events（toolName=doom_loop_handoff）", () => {
    expect(agentSrc).toContain('toolName: "doom_loop_handoff"');
    expect(agentSrc).toContain("output: JSON.stringify(card)");
  });

  test("收尾段把交接卡并入 fullText（落库 messages + emitDone UI 可见）", () => {
    expect(agentSrc).toContain("if (session.forcedHandoffCard)");
    expect(agentSrc).toContain("composeAssistantTextWithHandoff(fullText, session.forcedHandoffCard)");
    // 注入发生在 db.update(messages).set({content: fullText}) 之前
    const injectAt = agentSrc.indexOf("composeAssistantTextWithHandoff(fullText, session.forcedHandoffCard)");
    const persistAt = agentSrc.indexOf("db.update(messages)\n      .set({ content: fullText");
    expect(injectAt).toBeGreaterThan(-1);
    expect(persistAt).toBeGreaterThan(injectAt);
  });
});

describe("阶段2a 断言⑥②：交接卡落库后 messages.content 确实含交接卡文本", () => {
  test("composeAssistantTextWithHandoff 产出含交接卡全文；真实 db 往返后 content 不丢", () => {
    const conv = Chat.createConversation("交接卡落库content测试", "agent");
    const card = buildHandoffCard(abortSignal);
    const finalText = composeAssistantTextWithHandoff("正在处理任务", card);
    // 纯函数本身含交接卡四段
    expect(finalText).toContain("交接说明");
    expect(finalText).toContain("948a0d55");
    expect(finalText).toContain("非模型自述");
    expect(finalText).toContain("正在处理任务");
    // 真实 db 往返：把 finalText 落库为 assistant 消息，读回后 content 仍含交接卡文本
    const inserted = db.insert(messages).values({
      conversationId: conv.id,
      role: "assistant",
      content: finalText,
    }).returning().get();
    const row = db.select().from(messages).where(eq(messages.id, inserted.id)).get();
    expect(row?.content).toContain("交接说明");
    expect(row?.content).toContain("948a0d55");
    expect(row?.content).toContain("非模型自述");
  });
});
