/**
 * P2 D3 降级测试（IMPL-3，构造数据③）。
 * 验收 D9=2 / D10 拍板值 / 独立 reason code / 有效应答定义。
 */
import { describe, expect, test } from "bun:test";
import {
  NO_COMPLETION_REASON_CODE,
  NO_COMPLETION_RESPONSE_LIMIT,
  buildNoCompletionResponseCard,
  canAskThisRound,
  isEffectiveAnswer,
  markCompletionAsked,
  newNoCompletionResponseState,
  onCompletionTurnBoundary,
  recordCompletionAnswer,
  shouldHandoffNoCompletion,
} from "./agent-completion-response";

describe("有效应答定义（用户拍板：任何非空回复=有效，空/超时=无应答）", () => {
  test("空数组 / null / 全空白 = 无应答", () => {
    expect(isEffectiveAnswer([])).toBe(false);
    expect(isEffectiveAnswer([[]])).toBe(false);
    expect(isEffectiveAnswer([["   "], ["\t"]])).toBe(false);
    expect(isEffectiveAnswer(null)).toBe(false);
    expect(isEffectiveAnswer(undefined)).toBe(false);
  });

  test("任一非空回复 = 有效", () => {
    expect(isEffectiveAnswer([["确认"]])).toBe(true);
    expect(isEffectiveAnswer([[""], ["按交付物验收"]])).toBe(true);
    expect(isEffectiveAnswer(["直接输入"])).toBe(true);
  });

  test("有效应答重置无应答计数；无应答跨轮 +1", () => {
    const s = newNoCompletionResponseState();
    recordCompletionAnswer(s, []);
    expect(s.unansweredRounds).toBe(1);
    recordCompletionAnswer(s, [["确认"]]);
    expect(s.unansweredRounds).toBe(0); // 有效应答重置
    recordCompletionAnswer(s, []);
    expect(s.unansweredRounds).toBe(1);
  });
});

describe("D9=2：连续无应答达阈值才升级交接卡", () => {
  test("阈值为 2（用户显式拍板值，非默认）", () => {
    expect(NO_COMPLETION_RESPONSE_LIMIT).toBe(2);
  });

  test("第 1 轮无应答不交接，第 2 轮无应答才交接", () => {
    const s = newNoCompletionResponseState();
    markCompletionAsked(s);
    recordCompletionAnswer(s, []);
    expect(shouldHandoffNoCompletion(s)).toBe(false);
    onCompletionTurnBoundary(s);
    markCompletionAsked(s);
    recordCompletionAnswer(s, []);
    expect(shouldHandoffNoCompletion(s)).toBe(true);
    expect(s.unansweredRounds).toBe(2);
  });
});

describe("D10：轮询不阻塞 / 每轮最多一次 / 跨轮重问延续 / 计入2b", () => {
  test("每轮最多问一次：同轮第二次 canAsk=false", () => {
    const s = newNoCompletionResponseState();
    expect(canAskThisRound(s)).toBe(true);
    markCompletionAsked(s);
    expect(canAskThisRound(s)).toBe(false);
  });

  test("新回合只重置本轮已问标记，不清零无应答计数（跨轮延续）", () => {
    const s = newNoCompletionResponseState();
    markCompletionAsked(s);
    recordCompletionAnswer(s, []);
    expect(s.unansweredRounds).toBe(1);
    onCompletionTurnBoundary(s);
    expect(s.askedThisRound).toBe(false); // 可再问
    expect(s.unansweredRounds).toBe(1); // 计数延续，未清零
  });

  test("达阈值后不再问（升级交接卡），轮询不无限", () => {
    const s = newNoCompletionResponseState();
    for (let i = 0; i < 2; i++) {
      markCompletionAsked(s);
      recordCompletionAnswer(s, []);
      onCompletionTurnBoundary(s);
    }
    expect(canAskThisRound(s)).toBe(false); // 已到阈值
  });
});

describe("独立 reason code 交接卡（N 账目按 reason 单列，非打转中止）", () => {
  const card = buildNoCompletionResponseCard(
    { goal: "梳理 apps/studio 源码分层", askedRounds: 2, loopKey: "todo_write:contents:abc" },
    999,
  );

  test("reasonCode=no_completion_response，与 doom 缺省 / max_tool_calls 区分", () => {
    expect(NO_COMPLETION_REASON_CODE).toBe("no_completion_response");
    expect(card.reasonCode).toBe("no_completion_response");
    expect(card.reasonCode).not.toBe("max_tool_calls");
    const parsed = JSON.parse(JSON.stringify(card));
    expect(parsed.reasonCode).toBe("no_completion_response"); // 进落库 JSON
  });

  test("卡内记录已问轮数 + stage=abort + 正确设计行为标注（不计误杀）", () => {
    expect(card.diagnostic).toContain("无应答 2/2");
    expect(card.diagnostic).toContain("不计误杀");
    expect(card.stage).toBe("abort");
    expect(card.attempted).toContain("轮询提问 2 轮");
    expect(card.attempted).toContain("计入 2b 预算");
    expect(card.blocker).toContain("非打转中止");
    expect(card.loopKey).toBe("todo_write:contents:abc");
    expect(card.at).toBe(999);
  });
});
