import { describe, test, expect } from "bun:test";
import { readFileSync } from "fs";
import { stopAllChatGenerations, getActiveTurnCount } from "./chat";
import { stopAllAgentRuns, stopAgentRun, onAgentRunState } from "./agent";
import { stopAllTriggers } from "./agent-triggers";
import { closeDurableHarness } from "./durable/durable-harness";

describe("stopAll* API (B1-T14)", () => {
  test("stopAllChatGenerations 存在且返回数字", () => {
    const result = stopAllChatGenerations();
    expect(typeof result).toBe("number");
    expect(result).toBeGreaterThanOrEqual(0);
  });

  test("stopAllChatGenerations 无在途时返回 0", () => {
    expect(getActiveTurnCount()).toBe(0);
    expect(stopAllChatGenerations()).toBe(0);
  });

  test("stopAllAgentRuns 存在且返回数字", () => {
    const result = stopAllAgentRuns();
    expect(typeof result).toBe("number");
    expect(result).toBeGreaterThanOrEqual(0);
  });

  test("stopAllTriggers 存在且可调用", () => {
    expect(() => stopAllTriggers()).not.toThrow();
  });

  test("closeDurableHarness 存在且可调用", async () => {
    await expect(closeDurableHarness()).resolves.toBeUndefined();
  });
});

/**
 * 停止按钮必须"有反应"：没有可中止的会话时（早退回合，后端从未把该会话放进
 * running 集合），也要推一条权威的 running=false，前端才能清掉卡住的运行态。
 * 2026-11-18 现场就是 stopAgentRun 直接 return {ok:false} 什么都不推，界面永久转圈。
 */
describe("停止按钮的权威终态 (2026-11-18 卡死回归)", () => {
  const NO_SESSION_ID = 2_147_000_001; // 不可能存在的会话 id

  test("无会话时 stopAgentRun 推送 running=false 终态", () => {
    const received: Array<{ conversationId: number; running: boolean }> = [];
    const off = onAgentRunState((payload) => received.push(payload));
    try {
      const result = stopAgentRun(NO_SESSION_ID);
      expect(result.ok).toBe(false); // 确实没有会话可中止
      const terminal = received.filter(
        (p) => p.conversationId === NO_SESSION_ID && p.running === false,
      );
      expect(terminal.length).toBeGreaterThanOrEqual(1);
    } finally {
      off();
    }
  });

  test("前端 chatDone / agentRunState 终态走权威清除，不被确认宽限吞掉", () => {
    const rpc = readFileSync("src/mainview/lib/rpc.ts", "utf-8");
    // chatDone 收尾用 finishRunFor（穿透宽限），不能是会被吞的 setRunningFor(...,false)
    expect(rpc).toContain("useAgentStore.getState().finishRunFor(conversationId)");
    // agentRunState 的 false 分支也必须走 finishRunFor。
    // 允许该分支是带清理逻辑的代码块（如磁盘写满兜底时补的 setStreaming(false)）：
    // 只要 else 分支里确实调用了 finishRunFor 即算通过，不锁死成单行写法。
    expect(rpc).toMatch(/else\s*\{[\s\S]{0,400}?store\.finishRunFor\(conversationId\)/);
  });
});
