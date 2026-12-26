/**
 * 装配收口的单测：窗口是硬约束，min-4 是软偏好。
 *
 * 重点验证三件事：
 *   1. 放得下就原样返回（收口不是"每次都要动一刀"）；
 *   2. 超窗时先卸流水线追加物（从末尾 = 追加反序），保留区不动；
 *   3. 追加物卸完还超窗才卸保留区里最老的历史，且占位数字同步更正、
 *      没有占位时补一条——不能让模型看到历史缺了一截却不知道为什么。
 */
import { describe, expect, test } from "bun:test";

import {
  computeFitWindow,
  DEFAULT_SCALE_PRIOR,
  fitContextToWindow,
  resolveBudgetScale,
  resolveBudgetScaleFromPrompt,
  type ContextFitLandmarks,
} from "./agent-context-fit";
import { estimateMessagesTokens } from "./agent-compaction";
import type { MessageLike } from "../shared/token-estimate";

// 消息形状与被测代码同宽（RoughMessage / MessageLike）：content 可能是字符串，
// 也可能是分块数组（工具调用 / 工具结果），测试 helper 不能把它锁窄成 string。
const msg = (role: string, content: string): MessageLike => ({ role, content });
const placeholder = (dropped: number) => msg("user", `（已省略 ${dropped} 条）`);

/** 每条约 100 tokens 的消息（400 个 ASCII 字符 ≈ 100 token）。 */
const filler = (tag: string) => msg("user", `${tag} ${"x".repeat(400)}`);

/** 造一份装配结果：core = 压缩产物，injections = 流水线追加物。 */
const assemble = (core: MessageLike[], injections: MessageLike[] = []) => {
  const second = core[1]?.content;
  const placeholderIndex = typeof second === "string" && second.startsWith("（已省略") ? 1 : -1;
  const dropped =
    placeholderIndex >= 0 && typeof second === "string"
      ? Number(/（已省略 (\d+) 条）/.exec(second)?.[1] ?? 0)
      : 0;
  return {
    messages: [...core, ...injections],
    coreLength: core.length,
    placeholderIndex,
    dropped,
  } satisfies ContextFitLandmarks<MessageLike>;
};

describe("fitContextToWindow", () => {
  test("放得下就原样返回（不加消息、不改顺序、不碰追加物）", () => {
    const core = [msg("user", "任务"), placeholder(3), filler("最近 1"), filler("最近 2")];
    const input = assemble(core, [msg("user", "交接指南")]);
    const result = fitContextToWindow(input, 10_000, placeholder);
    expect(result.messages).toEqual(input.messages);
    expect(result.droppedExtra).toBe(0);
    expect(result.removedInjections).toBe(0);
    expect(result.fits).toBe(true);
  });

  test("超窗时先卸追加物，从末尾开始（追加反序：checkpoint → 交接指南 → 自愈 → 守卫）", () => {
    const core = [msg("user", "任务"), placeholder(3), filler("最近 1"), filler("最近 2")];
    const injections = [
      msg("user", "守卫补回"),
      msg("user", "交接指南"),
      msg("user", "checkpoint 提醒"),
    ];
    const input = assemble(core, injections);
    // 窗口卡在"卸掉最后一条追加物刚好放得下"的刻度上。
    const withoutLast = estimateMessagesTokens([...core, ...injections.slice(0, 2)]);
    const withAll = estimateMessagesTokens(input.messages);
    expect(withAll).toBeGreaterThan(withoutLast);

    const result = fitContextToWindow(input, withoutLast, placeholder);
    expect(result.fits).toBe(true);
    // 追加反序：先卸 checkpoint 提醒，交接指南与守卫补回还在
    expect(result.messages.at(-1)?.content).toBe("交接指南");
    expect(result.removedInjections).toBe(1);
    expect(result.droppedExtra).toBe(0);
    // 保留区一条没动
    expect(result.messages.slice(0, input.coreLength)).toEqual(core);
  });

  test("追加物卸完还超窗：卸保留区里最老的历史，占位数字同步更正", () => {
    const core = [
      msg("user", "任务"),
      placeholder(3),
      filler("老 1"),
      filler("老 2"),
      filler("最新"),
    ];
    const input = assemble(core, [msg("user", "交接指南")]);
    // 窗口卡在"全卸掉追加物、再卸一条最老的，才放得下"的刻度上。
    const withoutOldest = estimateMessagesTokens([core[0]!, core[1]!, core[3]!, core[4]!]);

    const result = fitContextToWindow(input, withoutOldest, placeholder);
    expect(result.fits).toBe(true);
    expect(result.removedInjections).toBe(1);
    expect(result.droppedExtra).toBe(1);
    // 老 1 被卸掉，老 2 与最新还在
    expect(
      result.messages.some((m) => typeof m.content === "string" && m.content.startsWith("老 1 ")),
    ).toBe(false);
    expect(result.messages[2]?.content).toContain("老 2");
    expect(result.messages[3]?.content).toContain("最新");
    // 占位数字从 3 更正为 4（省了几条就说几条）
    expect(result.messages[1]?.content).toBe("（已省略 4 条）");
  });

  test("没有占位时卸保留区会补一条占位（没压缩就被顶超窗，例如 3 条以内的超大消息）", () => {
    const core = [msg("user", "任务"), filler("超大 1"), filler("当前轮次")];
    const input = assemble(core);
    expect(input.placeholderIndex).toBe(-1);

    const result = fitContextToWindow(input, 150, placeholder);
    expect(result.fits).toBe(true);
    // 任务陈述与当前轮次必须还在，中间补了占位
    expect(result.messages[0]?.content).toBe("任务");
    expect(result.messages[1]?.content).toBe("（已省略 1 条）");
    expect(result.messages[2]?.content).toContain("当前轮次");
    expect(result.droppedExtra).toBe(1);
  });

  test("只剩核心也放不下：返回 fits=false，不死循环、不卸最后一条", () => {
    const core = [msg("user", "任务"), placeholder(2), filler("当前轮次")];
    const input = assemble(core);
    // 窗口小到最后一条本身都放不下。
    const result = fitContextToWindow(input, 10, placeholder);
    expect(result.fits).toBe(false);
    // 最后一条（当前轮次）与任务陈述、占位都还在 —— 尽力了，但不动核心
    expect(result.messages).toHaveLength(3);
    expect(result.messages[2]?.content).toContain("当前轮次");
    expect(result.droppedExtra).toBe(0);
  });

  test("收网结论（保留区最后一条）同样受保护：先卸的是它前面的老历史", () => {
    const core = [
      msg("user", "任务"),
      placeholder(5),
      filler("打点前 27"),
      msg("user", "（探索收网）结论：问题在 a.ts:42"),
    ];
    const input = assemble(core);
    // 窗口卡在"卸掉打点前 27 才放得下"的刻度上。
    const withoutOldest = estimateMessagesTokens([core[0]!, core[1]!, core[3]!]);
    const result = fitContextToWindow(input, withoutOldest, placeholder);
    expect(result.fits).toBe(true);
    expect(result.messages.at(-1)?.content).toContain("a.ts:42");
    expect(result.droppedExtra).toBe(1);
  });

  // ── 工具配对保护 ─────────────────────────────────────────────────
  // 收口卸保留区时不能把 assistant(tool_calls) 和它对应的 toolResult 拆开，
  // 否则真实 OpenAI 兼容服务会 400（tool 消息必须紧跟带 tool_calls 的助手消息）。

  /** 带工具调用的助手消息。 */
  const toolCallMsg = (id: string): MessageLike => ({
    role: "assistant",
    content: [{ type: "toolCall", id, name: "read_file", arguments: { path: "a.ts" } }],
  });
  /** 工具结果消息（AgentMessage 形态，角色是 toolResult）。 */
  const toolResultMsg = (id: string, text: string): MessageLike => ({
    role: "toolResult",
    toolCallId: id,
    toolName: "read_file",
    content: [{ type: "text", text }],
  });

  test("卸到 assistant(tool_calls) 时连带后面的 toolResult 一起卸（不留孤儿）", () => {
    // core = [任务, 占位(2), assistant(c1), toolResult(c1), user, assistant]
    // 可卸区间的第一条就是 assistant(c1)，卸它时必须连带 toolResult(c1)。
    const core = [
      msg("user", "任务"),
      placeholder(2),
      toolCallMsg("c1"),
      toolResultMsg("c1", "x".repeat(400)),
      msg("user", "继续"),
      msg("assistant", "好的"),
    ];
    const input = assemble(core);
    // 窗口设得刚好需要卸掉 assistant(c1)+toolResult(c1) 才放得下。
    const target = estimateMessagesTokens([core[0]!, core[1]!, core[4]!, core[5]!]);
    const result = fitContextToWindow(input, target, placeholder);
    expect(result.fits).toBe(true);
    // assistant(c1) 和 toolResult(c1) 都被卸掉了
    expect(result.droppedExtra).toBe(2);
    // 结果里没有孤儿 toolResult
    const hasOrphanToolResult = result.messages.some(
      (m) => m.role === "toolResult" || m.role === "tool",
    );
    expect(hasOrphanToolResult).toBe(false);
    // 占位数字从 2 更正为 4
    expect(result.messages[1]?.content).toBe("（已省略 4 条）");
  });

  test("保留区里有多组工具回合，卸第一组时只连带卸它自己的 toolResult", () => {
    // core = [任务, 占位(2), assistant(c1), toolResult(c1), assistant(c2), toolResult(c2), user]
    // 卸第一条 assistant(c1) 时应该只连带 toolResult(c1)，不影响 c2 的配对。
    const core = [
      msg("user", "任务"),
      placeholder(2),
      toolCallMsg("c1"),
      toolResultMsg("c1", "x".repeat(400)),
      toolCallMsg("c2"),
      toolResultMsg("c2", "y".repeat(400)),
      msg("user", "继续"),
    ];
    const input = assemble(core);
    // 窗口设得需要卸掉第一组工具回合（c1 的 assistant + toolResult）。
    const target = estimateMessagesTokens([core[0]!, core[1]!, core[4]!, core[5]!, core[6]!]);
    const result = fitContextToWindow(input, target, placeholder);
    expect(result.fits).toBe(true);
    expect(result.droppedExtra).toBe(2);
    // 第二组（c2）配对完整保留
    expect(result.messages.some((m) => m.role === "assistant")).toBe(true);
    expect(result.messages.some((m) => m.role === "toolResult" || m.role === "tool")).toBe(true);
    // c2 的 toolResult 还在（content 包含 "y"）
    const c2Result = result.messages.find((m) => {
      if (m.role !== "toolResult") return false;
      const parts = Array.isArray(m.content) ? m.content : [];
      return parts.some((p) => (p as { text?: string }).text?.includes("y"));
    });
    expect(c2Result).toBeDefined();
  });

  test("卸普通消息时不连带后面的 toolResult（只有 assistant(tool_calls) 才连带卸）", () => {
    // core = [任务, 占位(2), user(很大), assistant(c1), toolResult(c1), user]
    // 卸的第一条是普通 user 消息，不应该连带卸后面的 toolResult。
    const core = [
      msg("user", "任务"),
      placeholder(2),
      filler("很大的 user 消息"),
      toolCallMsg("c1"),
      toolResultMsg("c1", "z".repeat(400)),
      msg("user", "继续"),
    ];
    const input = assemble(core);
    // 窗口设得只需要卸掉那条很大的 user 消息。
    const target = estimateMessagesTokens([core[0]!, core[1]!, core[3]!, core[4]!, core[5]!]);
    const result = fitContextToWindow(input, target, placeholder);
    expect(result.fits).toBe(true);
    expect(result.droppedExtra).toBe(1);
    // assistant(c1) 和 toolResult(c1) 配对完整保留
    expect(result.messages.some((m) => m.role === "assistant")).toBe(true);
    expect(result.messages.some((m) => m.role === "toolResult")).toBe(true);
  });

  // ── 工作台账保护（protectedHead=2）────────────────────────────────
  // 小模型会把「工作台账」插在任务陈述之后（agent-working-state.ts）：
  // 收口卸保留区时这两条都不能动，否则模型又不知道做到哪了。

  test("protectedHead=2：任务陈述与工作台账都不被收口卸掉", () => {
    const core = [
      msg("user", "任务"),
      msg("user", "（工作台账）"),
      placeholder(3),
      filler("老 1"),
      filler("老 2"),
      filler("最新"),
    ];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: 2,
      dropped: 3,
      protectedHead: 2,
    };
    // 窗口卡在"卸掉 老 1 才放得下"的刻度上。
    const withoutOldest = estimateMessagesTokens([
      core[0]!,
      core[1]!,
      core[2]!,
      core[4]!,
      core[5]!,
    ]);
    const result = fitContextToWindow(input, withoutOldest, placeholder);
    expect(result.fits).toBe(true);
    expect(result.messages[0]?.content).toBe("任务");
    expect(result.messages[1]?.content).toBe("（工作台账）");
    // 卸的是台账之后的 老 1，占位数字同步更正
    expect(result.droppedExtra).toBe(1);
    expect(result.messages[2]?.content).toBe("（已省略 4 条）");
    expect(result.messages[3]?.content).toContain("老 2");
    expect(result.messages[4]?.content).toContain("最新");
  });

  test("protectedHead=2 且没有占位时，收口补的占位落在台账之后（不占掉台账这一格）", () => {
    const core = [msg("user", "任务"), msg("user", "（工作台账）"), filler("老 1"), filler("最新")];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: -1,
      dropped: 0,
      protectedHead: 2,
    };
    // 窗口卡在"卸掉 老 1、补上占位后刚好放得下"的刻度上。
    const target = estimateMessagesTokens([core[0]!, core[1]!, placeholder(1), core[3]!]);
    const result = fitContextToWindow(input, target, placeholder);
    expect(result.fits).toBe(true);
    // 任务陈述与台账留在原位
    expect(result.messages[0]?.content).toBe("任务");
    expect(result.messages[1]?.content).toBe("（工作台账）");
    // 占位插在台账之后
    expect(result.messages[2]?.content).toBe("（已省略 1 条）");
    expect(result.messages[3]?.content).toContain("最新");
  });

  // ── 收口死循环回归（agent-live-check 压缩段卡死的根因）──────────────
  // 保护头（任务陈述 / 系统提示）本身超窗时：卸货把可卸区间清空后仍超窗，
  // 循环必须按**当前列表**判断边界并以 fits=false 终止 —— 旧实现按进循环时的
  // coreLength 算边界，列表缩短后 splice 变成空操作，over() 永真，死循环。

  test("保护头本身超窗、卸货区间被清空后：循环终止并如实报告 fits=false", () => {
    // 复刻 live-check 压缩段的形态：没有占位（dropped=0），4 条消息
    // （保护头 + user + assistant(toolCall) + toolResult），保护头单独就超窗。
    const core = [
      msg("user", "任务陈述 " + "x".repeat(2000)),
      msg("user", "中间进展 " + "z".repeat(400)),
      toolCallMsg("c1"),
      toolResultMsg("c1", "y".repeat(400)),
    ];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: -1,
      dropped: 0,
      protectedHead: 1,
    };
    const result = fitContextToWindow(input, 50, placeholder);
    expect(result.fits).toBe(false);
    // user 卸 1 条 + 工具回合整组卸 2 条；保护头卸不掉
    expect(result.droppedExtra).toBe(3);
    expect(result.messages).toHaveLength(2);
    expect(result.messages[0]?.content).toContain("任务陈述");
    // 占位是卸货时补的，数字如实累计（0 + 3）
    expect(result.messages[1]?.content).toBe("（已省略 3 条）");
  });

  test("已有占位时保护头超窗：卸完整组工具回合后终止，占位数字同步更正", () => {
    const core = [
      msg("user", "任务陈述 " + "x".repeat(2000)),
      placeholder(1),
      toolCallMsg("c1"),
      toolResultMsg("c1", "y".repeat(400)),
    ];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: 1,
      dropped: 1,
      protectedHead: 1,
    };
    const result = fitContextToWindow(input, 50, placeholder);
    expect(result.fits).toBe(false);
    expect(result.droppedExtra).toBe(2);
    expect(result.messages).toHaveLength(2);
    expect(result.messages[0]?.content).toContain("任务陈述");
    expect(result.messages[1]?.content).toBe("（已省略 3 条）");
  });

  test("单条超大 toolResult 就地截断：头尾保留、中段省略、fits 转 true", () => {
    // 复刻"学习源码"超窗的形态：保护头 + 一条巨型工具结果（读大文件）+ 最后一条。
    // 历史已卸无可卸（就 3 条、都受保护/是最后一条），整条 toolResult 单条顶爆窗口。
    const huge = "HEAD_MARK" + "y".repeat(4000) + "TAIL_MARK";
    // 真实形态：toolResult 前有配对的 assistant(toolCall)，整组受保护、卸货卸不掉，
    // 逼出"单条就超窗→就地截断"分支（孤儿 toolResult 会被整条卸，那是另一条路径）。
    const core = [
      msg("user", "任务陈述"),
      toolCallMsg("c1"),
      toolResultMsg("c1", huge),
      msg("user", "当前轮次问题"),
    ];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: -1,
      dropped: 0,
      protectedHead: 3, // 任务陈述 + 工具调用 + 工具结果都受保护（真实的最近工具回合）
    };
    // 窗口 300 tokens：保护头+最后一条放得下，巨型 toolResult 单条放不下。
    const result = fitContextToWindow(input, 300, placeholder);
    expect(result.fits).toBe(true);
    expect(result.truncated).toBe(1);
    // 消息条数不变（就地截断，不丢整条），保护头与最后一条原样保留。
    expect(result.messages).toHaveLength(4);
    expect(result.messages[0]?.content).toBe("任务陈述");
    expect(result.messages[3]?.content).toBe("当前轮次问题");
    const truncatedText = (result.messages[2]?.content as { text: string }[])[0]?.text ?? "";
    expect(truncatedText).toContain("HEAD_MARK");
    expect(truncatedText).toContain("TAIL_MARK");
    expect(truncatedText).toContain("省略");
    expect(truncatedText.length).toBeLessThan(huge.length);
  });
});

describe("fitContextToWindow 的固定开销（system+工具，压缩砍不掉）", () => {
  test("固定开销吃满窗口时，即使 messages 很小也判定放不下（不再误判 fits:true）", () => {
    // 一条 filler ≈100 token + 任务陈述少量，messages 合计约 110 token。
    // 窗口 200：messages-only 看 110<200 → 误判放得下；但固定开销 150 → 110+150=260>200。
    const core = [msg("user", "任务陈述"), filler("历史")];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: -1,
      dropped: 0,
      protectedHead: 1,
    };
    const withoutOverhead = fitContextToWindow(input, 200, placeholder);
    expect(withoutOverhead.fits).toBe(true); // 旧行为：messages ~110 < 200

    const withOverhead = fitContextToWindow(input, 200, placeholder, 150);
    expect(withOverhead.fits).toBe(false); // 新行为：150 固定 + messages ~110 > 200
  });

  test("固定开销为 0 时行为与旧版完全一致（相容性）", () => {
    const core = [msg("user", "任务陈述")];
    const input: ContextFitLandmarks<MessageLike> = {
      messages: core,
      coreLength: core.length,
      placeholderIndex: -1,
      dropped: 0,
      protectedHead: 1,
    };
    const a = fitContextToWindow(input, 50, placeholder);
    const b = fitContextToWindow(input, 50, placeholder, 0);
    expect(a).toEqual(b);
  });
});

/**
 * 冷启动 scale 保守先验：首轮没有实测 token 时，旧代码 scale=1 让 fitWindow
 * 虚胖到接近整个窗口，单条大消息直接超窗（conv25/26/27 三次全败）。
 */
describe("冷启动 scale 保守先验（首轮盲放超窗修复）", () => {
  const WINDOW = 32_768;
  const reserve = Math.min(Math.floor(WINDOW / 4), 8_192);

  test("measured=0 首轮 scale 用保守先验（>1），不再盲放为 1", () => {
    expect(DEFAULT_SCALE_PRIOR).toBeGreaterThan(1);
    expect(resolveBudgetScale(0, 12_000)).toBe(DEFAULT_SCALE_PRIOR);
  });

  test("首轮 fitWindow 不得超过 (window − reserve) / prior", () => {
    const scale = resolveBudgetScale(0, 12_000);
    const fit = computeFitWindow(WINDOW, scale);
    expect(fit).toBeLessThanOrEqual(Math.floor((WINDOW - reserve) / DEFAULT_SCALE_PRIOR));
  });

  test("有可信实测且实测>估算时仍按 measured/estimatedNow 校准（不破坏旧逻辑）", () => {
    expect(resolveBudgetScale(24_000, 10_000)).toBeCloseTo(2.4);
    expect(resolveBudgetScale(80_000, 10_000)).toBe(8); // 封顶 8 倍
  });

  // conv39（2026-12-09）方向性 bug：实测已存在但估算高估时，旧实现落到 else 分支
  // 返回冷启动先验 2.5，把窗口 32768 又折成 fitWindow=9830，导致「没超窗却按超窗处理」、
  // 工具被砍到 11 个、模型反复探查。冷启动先验只该在「没有实测」时用；
  // 有实测且实测<=估算（估算高估）时必须回 1，绝不能放大。
  test("有实测但估算高估（实测<=估算）时返回 1，不再套冷启动先验放大", () => {
    expect(resolveBudgetScale(8_000, 10_000)).toBe(1); // 实测<估算：估算高估 → 不放大
    expect(resolveBudgetScale(10_000, 10_000)).toBe(1); // 相等 → 不放大
    // conv39 真实数值：measured=23624 < estimated=47174，旧代码错误地给 2.5
    expect(resolveBudgetScale(23_624, 47_174)).toBe(1);
    expect(resolveBudgetScale(0, 47_174)).toBe(DEFAULT_SCALE_PRIOR); // 仍无实测 → 先验保留
  });

  test("prior 可配置注入：自定义先验直接决定首轮 scale 与 fitWindow", () => {
    const prior = 3.5;
    const scale = resolveBudgetScale(0, 9_000, prior);
    expect(scale).toBe(prior);
    expect(computeFitWindow(WINDOW, scale)).toBeLessThanOrEqual(
      Math.floor((WINDOW - reserve) / prior),
    );
  });
});

/**
 * M1 护栏（conv25-followup 第二批验收）：单条工具结果不能触发
 * "单条消息就超窗"。conv28 实测 system 7998 + tools 15734 = 23732，
 * 冷启动 scale=2.5 折算固定开销 ≈9493、fitWindow≈9830，留给单条消息
 * 的预算仅 ≈337 token。旧代码 capChars=fitWindow*2≈19660 字符（≈4915
 * token），截完仍超预算但 seen 已耗尽无 victim 可截 → fits:false。
 */
describe("单条工具输出护栏（fitWindow 推出的单条预算）", () => {
  const toolResultMsg = (text: string): MessageLike => ({
    role: "toolResult",
    toolCallId: "c1",
    toolName: "read_file",
    content: [{ type: "text", text }],
  });

  test("固定开销吃满窗口时，单条 24000 字符结果被截到单条预算内 → fits=true，不再报单条超窗", () => {
    // conv28 口径：fitWindow≈9830，固定开销 system+tools 折算后 ≈9493。
    const fitWindow = 9_830;
    const fixedOverhead = 9_493;
    const input = assemble([msg("user", "任务"), toolResultMsg("x".repeat(24_000))]);
    const result = fitContextToWindow(
      input,
      fitWindow,
      placeholder,
      fixedOverhead,
    );
    // 护栏前：capChars≈19660 字符，截完仍超 messagesBudget≈337 → fits=false。
    expect(result.fits).toBe(true);
    expect(result.truncated).toBeGreaterThan(0);
    const text = JSON.stringify(result.messages[1]!.content);
    expect(text.length).toBeLessThanOrEqual(24_000); // 单条上限不越 24000
  });
});

describe("resolveBudgetScaleFromPrompt（实测 prompt 与完整估算同口径）", () => {
  test("工具开销大时不再把 scale 放大到上限（conv620 实测口径）", () => {
    // 实测 19668 = system 1547 + tools 17241 + history ~1931；旧实现只和 1931 比 → 8x。
    expect(resolveBudgetScaleFromPrompt(19668, 1931, 1547, 17241)).toBe(1);
    // 对比旧口径确实会封顶到 8（回归证据）。
    expect(resolveBudgetScale(19668, 1931)).toBe(8);
  });

  test("估算确实低估时才放大，且按完整口径", () => {
    // 实测 40000 / 完整估算 20000 → 2 倍。
    expect(resolveBudgetScaleFromPrompt(40000, 10000, 5000, 5000)).toBe(2);
  });

  test("无实测时回落冷启动先验", () => {
    expect(resolveBudgetScaleFromPrompt(0, 1931, 1547, 17241)).toBe(DEFAULT_SCALE_PRIOR);
  });
});
