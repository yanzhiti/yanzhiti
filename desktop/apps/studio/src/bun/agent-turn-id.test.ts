/**
 * P2 真实轮次边界：turn_id 落库测试（构造数据③ + 源码接线断言）。
 *
 * 验收拍板断言 (a)–(e) 与前置条件 (i)–(iv)：
 *  (a) 用户轮与续跑轮产生不同 turn_id；(b) 同一轮内多事件共享 turn_id；
 *  (c) goal 续跑事件存在且 turn_id == 续跑轮 turn_id；
 *  (d) NULL 归「未知回合」桶、读取 NULL-safe；(e) 跨会话隔离 / 删除会话重置；
 *  (iv-a) fork/导入后新轮从 max(已有)+1 续编；(iv-b) 重载/重启从 db max+1 恢复。
 *
 * 全程只读/构造 db 行，不调用真实模型、不写用户 db、不碰 doom 集合。
 */
import { beforeEach, describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { eq, inArray } from "drizzle-orm";

import { db } from "./db";
import { agentEvents } from "./db/schema";
import {
  UNKNOWN_TURN_ID,
  groupByTurn,
  isContinuationGoalEvent,
  maxTurnId,
  nextTurnId,
  normalizeTurnId,
  toTurnIdValue,
} from "./agent-turn-id";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");
const chatSrc = readFileSync(new URL("./chat.ts", import.meta.url), "utf-8");

const CONV_A = 910001;
const CONV_B = 910002;

function addEvent(conversationId: number, turnId: string | null, toolName = "tool_start") {
  return db
    .insert(agentEvents)
    .values({ conversationId, kind: "tool_start", toolName, turnId })
    .returning()
    .get() as { id: number };
}

beforeEach(() => {
  // 只清本测试用的两个会话，不碰用户其它会话。
  db.delete(agentEvents)
    .where(inArray(agentEvents.conversationId, [CONV_A, CONV_B]))
    .run();
});

describe("turn_id 数值分配与 db 恢复", () => {
  test("maxTurnId 用 integer cast：10 不被 9 字典序压过（两位数正确）", () => {
    addEvent(CONV_A, "9");
    addEvent(CONV_A, "10");
    expect(maxTurnId(CONV_A)).toBe(10);
    expect(nextTurnId(CONV_A)).toBe(11);
  });

  test("(iv-b) 重载/重启：清空内存后 nextTurnId 仍从 db max+1 恢复（非只靠内存）", () => {
    addEvent(CONV_A, "1");
    addEvent(CONV_A, "2");
    addEvent(CONV_A, "7");
    // 模拟全新进程：没有任何内存状态，只有 db。
    expect(nextTurnId(CONV_A, 0)).toBe(8);
  });

  test("(iv-a) fork/导入：新会话带着原 turn_id，新轮从 max+1 续编不从 1 重排", () => {
    // fork 出的新会话复制了原会话的 turn_id 1..5。
    addEvent(CONV_B, "1");
    addEvent(CONV_B, "5");
    expect(nextTurnId(CONV_B)).toBe(6);
    expect(nextTurnId(CONV_B)).not.toBe(1);
  });

  test("inMemoryFloor 防止同进程未落库序号回退", () => {
    addEvent(CONV_A, "3");
    // 内存已分配到 8，但 db max 只有 3（尚未落库）。
    expect(nextTurnId(CONV_A, 8)).toBe(9);
  });

  test("无 turn_id 的会话首轮从 1 开始", () => {
    addEvent(CONV_A, null);
    expect(maxTurnId(CONV_A)).toBe(0);
    expect(nextTurnId(CONV_A)).toBe(1);
  });

  test("(e) 跨会话隔离：A 的 max 不影响 B", () => {
    addEvent(CONV_A, "20");
    addEvent(CONV_B, "2");
    expect(nextTurnId(CONV_A)).toBe(21);
    expect(nextTurnId(CONV_B)).toBe(3);
  });

  test("toTurnIdValue 产出字符串（text 列）", () => {
    expect(toTurnIdValue(12)).toBe("12");
    expect(typeof toTurnIdValue(12)).toBe("string");
  });
});

describe("NULL-safe 读取（约束③）", () => {
  test("(d) NULL / 空串 / NaN / 非数值归入未知回合桶", () => {
    expect(normalizeTurnId(null)).toBe(UNKNOWN_TURN_ID);
    expect(normalizeTurnId(undefined)).toBe(UNKNOWN_TURN_ID);
    expect(normalizeTurnId("")).toBe(UNKNOWN_TURN_ID);
    expect(normalizeTurnId("  ")).toBe(UNKNOWN_TURN_ID);
    expect(normalizeTurnId(NaN)).toBe(UNKNOWN_TURN_ID);
    expect(normalizeTurnId("abc")).toBe(UNKNOWN_TURN_ID);
    expect(normalizeTurnId(0)).toBe(UNKNOWN_TURN_ID);
  });

  test("(d) groupByTurn 把 NULL 历史行隔离到未知桶，有值行按轮分组，不抛错", () => {
    const events = [
      { id: 1, turnId: null },
      { id: 2, turnId: "1" },
      { id: 3, turnId: "1" },
      { id: 4, turnId: "2" },
      { id: 5, turnId: "" },
    ];
    const groups = groupByTurn(events);
    expect(groups.get(UNKNOWN_TURN_ID)?.map((e) => e.id)).toEqual([1, 5]);
    expect(groups.get(1)?.map((e) => e.id)).toEqual([2, 3]);
    expect(groups.get(2)?.map((e) => e.id)).toEqual([4]);
  });

  test("(b) 同一轮内多事件共享 turn_id（分组后单桶）", () => {
    const events = [
      { turnId: "3", kind: "tool_start" },
      { turnId: "3", kind: "tool_end" },
      { turnId: "3", kind: "status" },
    ];
    const groups = groupByTurn(events);
    expect(groups.size).toBe(1);
    expect(groups.get(3)?.length).toBe(3);
  });
});

describe("续跑标记（isContinuation，复用 goal 事件不新增列）", () => {
  test("(i) 只有「自动继续推进」的 goal 事件算续跑标记；其它 goal 事件不算", () => {
    expect(isContinuationGoalEvent({ toolName: "goal", output: "目标未完成，自动继续推进：X（第 2 次续跑）" })).toBe(true);
    expect(isContinuationGoalEvent({ toolName: "goal", output: "目标已自动续跑 5 次，先停在这里" })).toBe(false);
    expect(isContinuationGoalEvent({ toolName: "goal", output: "目标恢复自动推进：X" })).toBe(false);
    expect(isContinuationGoalEvent({ toolName: "goal", output: "目标完成，停止自动推进" })).toBe(false);
    expect(isContinuationGoalEvent({ toolName: "tool_start", output: "自动继续推进" })).toBe(false);
  });

  test("(c) goal 续跑事件存在且 turn_id == 续跑轮 turn_id（模拟 maybeContinueGoal 预分配 + 锚定）", () => {
    addEvent(CONV_A, "1"); // 用户轮
    const nextTurnSeq = nextTurnId(CONV_A); // = 2，预分配续跑轮
    // 模拟 maybeContinueGoal：goal 事件显式锚定预分配的下一轮序号。
    addEvent(CONV_A, toTurnIdValue(nextTurnSeq), "goal");
    // 模拟 runAgentTurn 用 turnIdOverride 复用同一号写本轮事件。
    addEvent(CONV_A, toTurnIdValue(nextTurnSeq), "tool_start");
    const goalEvents = groupByTurn(
      db.select().from(agentEvents).where(eq(agentEvents.conversationId, CONV_A)).all().map((r) => ({ turnId: r.turnId, toolName: r.toolName })),
    );
    // 续跑标记事件与本轮工具事件落在同一个 turn_id 桶（=2），与用户轮（=1）不同。
    expect(goalEvents.get(2)?.length).toBe(2);
    expect(goalEvents.get(1)?.length).toBe(1);
  });
});

describe("源码接线断言（生产者侧写入，不依赖 B2）", () => {
  test("recordEvent 写入 turnId，缺省取 currentTurnId", () => {
    expect(agentSrc).toContain("turnId: row.turnId === undefined ? currentTurnId(row.conversationId) : row.turnId");
  });

  test("goal 续跑事件锚定预分配的 nextTurnSeq，并把它作为 turnIdOverride 传给 runAgentTurn", () => {
    expect(agentSrc).toContain("const nextTurnSeq = nextTurnId(opts.conversationId)");
    expect(agentSrc).toContain("turnId: toTurnIdValue(nextTurnSeq)");
    expect(agentSrc).toContain("turnIdOverride: nextTurnSeq");
  });

  test("新 assistant message 插入时分配 turn_id，设置 activeTurnIds", () => {
    expect(agentSrc).toContain("const turnSeq = opts.turnIdOverride ?? nextTurnId(conversationId)");
    expect(agentSrc).toContain("activeTurnIds.set(conversationId, toTurnIdValue(turnSeq))");
  });

  test("删除会话时清理 activeTurnIds（删除会话重置语义）", () => {
    expect(agentSrc).toContain("activeTurnIds.delete(conversationId)");
  });

  test("chat.ts 分叉路径透传 turnId（fork 后新轮从 max+1 续编）", () => {
    expect(chatSrc).toContain("turnId: event.turnId");
  });

  test("不依赖 B2 collector 作为 turn_id 来源", () => {
    expect(agentSrc).toContain('import { nextTurnId, toTurnIdValue } from "./agent-turn-id"');
  });
});
