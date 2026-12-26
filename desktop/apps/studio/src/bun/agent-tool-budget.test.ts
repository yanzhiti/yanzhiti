  /**
   * 合并两组测试：
   * ① 任务运行级工具调用硬顶（2b）规格测试；
   * ② 工具集窗口预算裁剪测试。
   * 证据等级：均为纯构造测试（状态机 / 纯函数，无 app.log 序列可用）。
   */
  import { describe, expect, test } from "bun:test";
  import { readFileSync } from "node:fs";
  import { TaskToolBudget, buildMaxToolCallsCard, TOOL_BUDGET_RATIO, toolBudgetTokens, trimToolsToBudget } from "./agent-tool-budget";
  import { renderHandoffCard, composeAssistantTextWithHandoff } from "./agent-doom-loop";
  import { CORE_TOOLS } from "./agent-router";

const agentSrc = readFileSync(new URL("./agent.ts", import.meta.url), "utf-8");

describe("2b：边界 >=（199 不触发 / 200 触发）", () => {
  test("第 199 次未到限不 abort；第 200 次（used>=limit）abort", () => {
    const b = new TaskToolBudget();
    let decision = { action: "none" };
    for (let i = 1; i <= 199; i++) {
      b.record();
      decision = b.check(200);
    }
    // 199 次：只在 120/160 各提醒一次，绝不 abort
    expect(decision.action).not.toBe("abort");
    expect(b.count).toBe(199);

    b.record(); // 第 200 次
    expect(b.check(200).action).toBe("abort");
    expect(b.count).toBe(200);
  });
});

describe("2b：跨自动续跑不重置（关键回归）", () => {
  test("agent.ts：toolBudget.reset() 只在 !goalContinuation 守卫内，续跑绝不重置", () => {
    expect(agentSrc).toContain("if (!opts.goalContinuation) {\n    session.toolBudget.reset();\n  }");
    // 确认没有无条件 toolBudget.reset（不能紧跟 doomLoop.reset() 那样裸调）
    expect(agentSrc).not.toContain("session.doomLoop.reset();\n  session.toolBudget.reset();");
  });

  test("续跑跨轮累计：两轮 record 累积到 200 才 abort，不因轮次切换归零", () => {
    const b = new TaskToolBudget();
    // 第一轮（新用户消息后）调 120 次
    for (let i = 0; i < 120; i++) b.record();
    expect(b.check(200).action).not.toBe("abort");
    // 自动续跑第二轮：不 reset，继续 record 到 200
    for (let i = 0; i < 80; i++) b.record();
    expect(b.count).toBe(200);
    expect(b.check(200).action).toBe("abort");
  });
});

describe("2b：无豁免——exempt 工具与 is_error 失败调用都计数", () => {
  test("agent.ts：record() 在 tool_execution_start 最开头无条件调用，先看任何工具名/isError 判断", () => {
    // record 紧跟 case 开头（仅一条本轮统计++与注释），在 budget check / doom / exempt 之前
    expect(agentSrc).toContain(
      'case "tool_execution_start": {\n        toolCalls += 1; // 本轮统计用（emitStats / contextFingerprint），与 2b 硬顶计数分离\n        // 2b：任务运行级工具调用硬顶——唯一不依赖任何检测器信号的保险。\n        // 所有工具调用都计数（含 exempt / is_error）；默认 200，边界 >=；0 关闭。\n        session.toolBudget.record();',
    );
    // record() 调用点只有无参数形式 session.toolBudget.record()——没有传工具名/isError 的过滤调用
    const recordCalls = agentSrc.match(/toolBudget\.record\([^)]*\)/g) ?? [];
    expect(recordCalls).toEqual(["toolBudget.record()"]);
  });

  test("行为：record() 不接收工具名/错误标记，每次调用无差别 +1", () => {
    const b = new TaskToolBudget();
    // 模拟各类调用：exempt(checkpoint)、普通、失败——统一 record() 无参
    b.record(); // checkpoint (exempt)
    b.record(); // todo_write
    b.record(); // 一个 is_error 的失败调用
    expect(b.count).toBe(3);
    expect(b.check(200).action).toBe("none");
  });
});

describe("2b：新用户消息重置", () => {
  test("reset() 清零 used 与提醒标记，计数从头开始", () => {
    const b = new TaskToolBudget();
    for (let i = 0; i < 200; i++) b.record();
    expect(b.check(200).action).toBe("abort");
    b.reset();
    expect(b.count).toBe(0);
    expect(b.check(200).action).toBe("none");
    // 提醒标记也重置：120 次时重新触发 warn60
    for (let i = 0; i < 120; i++) b.record();
    expect(b.check(200).action).toBe("warn60");
  });
});

describe("2b：0 关闭（逃生门）", () => {
  test("limit=0 时任意计数都不 abort、不提醒", () => {
    const b = new TaskToolBudget();
    for (let i = 0; i < 500; i++) {
      b.record();
      expect(b.check(0).action).toBe("none");
    }
    expect(b.count).toBe(500);
  });
});

describe("2b：提醒在 120/160 触发（共享计数器）", () => {
  test("60%→120 触发 warn60，80%→160 触发 warn80，各一次性", () => {
    const b = new TaskToolBudget();
    const fired: string[] = [];
    for (let i = 1; i <= 199; i++) {
      b.record();
      const a = b.check(200).action;
      if (a !== "none") fired.push(`${i}:${a}`);
    }
    expect(fired).toEqual(["120:warn60", "160:warn80"]);
  });
});

describe("2b：中止卡 + reason code 落库", () => {
  test("独立 reason code max_tool_calls + stage=abort + 计数/上限文案齐全", () => {
    const card = buildMaxToolCallsCard(200, 200, 1700000000000);
    expect(card.kind).toBe("doom_loop_handoff");
    expect(card.reasonCode).toBe("max_tool_calls");
    expect(card.stage).toBe("abort");
    expect(card.toolCallsUsed).toBe(200);
    expect(card.toolCallsLimit).toBe(200);
    expect(card.at).toBe(1700000000000);
    // JSON 落库后 reason code 可解析（N 账目按 reason 分类）
    const parsed = JSON.parse(JSON.stringify(card));
    expect(parsed.reasonCode).toBe("max_tool_calls");
    expect(parsed.stage).toBe("abort");
  });

  test("渲染文案含当前计数/上限/继续方法", () => {
    const text = renderHandoffCard(buildMaxToolCallsCard(200, 200));
    expect(text).toContain("交接说明");
    expect(text).toContain("200/200");
    expect(text).toContain("发送新消息即重置计数继续");
    expect(text).toContain("非模型自述");
    // 2b 卡不显示 doom 默认「连续无进展 X 次」诊断行
    expect(text).not.toContain("连续无进展");
  });

  test("交接卡并入正文后含 2b 内容（composeAssistantTextWithHandoff 复用）", () => {
    const finalText = composeAssistantTextWithHandoff("正在处理", buildMaxToolCallsCard(200, 200));
    expect(finalText).toContain("正在处理");
    expect(finalText).toContain("200/200");
    expect(finalText).toContain("max_tool_calls");
  });

  test("agent.ts：abort 分支双落库 + 独立日志事件 + reason code detail", () => {
    expect(agentSrc).toContain("buildMaxToolCallsCard(budget.used, budget.limit)");
    expect(agentSrc).toContain('toolName: "doom_loop_handoff"');
    expect(agentSrc).toContain("output: JSON.stringify(card)");
    expect(agentSrc).toContain('event: "agent.max_tool_calls.interrupt"');
    expect(agentSrc).toContain('reasonCode: "max_tool_calls"');
    expect(agentSrc).toContain("composeAssistantTextWithHandoff(fullText, session.forcedHandoffCard)");
  });
});

// ============ 工具集窗口预算裁剪测试 ============

interface FakeTool {
  name: string;
  cost: number;
}

function makeTools(spec: Array<[string, number]>): FakeTool[] {
  return spec.map(([name, cost]) => ({ name, cost }));
}

const costOf = (t: FakeTool) => t.cost;

test("预算公式：窗口 × 0.6 − 系统提示（32k 现场实测值）", () => {
  // 32768 × 0.6 = 19660.8 → floor 后 19660 − 3333 = 16327
  expect(TOOL_BUDGET_RATIO).toBe(0.6);
  expect(toolBudgetTokens(32768, 3333)).toBe(16327);
  expect(toolBudgetTokens(16384, 3333)).toBe(6497);
});

test("窗口未知 / 非法时不裁（返回 Infinity 预算）", () => {
  expect(toolBudgetTokens(0, 3333)).toBe(Infinity);
  expect(toolBudgetTokens(Number.NaN, 3333)).toBe(Infinity);
  expect(toolBudgetTokens(-1, 3333)).toBe(Infinity);
});

test("预算内：原样返回，不触发裁剪", () => {
  const tools = makeTools([
    ["read_file", 100],
    ["bash", 300],
  ]);
  const r = trimToolsToBudget({
    tools,
    systemPromptTokens: 1000,
    contextWindow: 32768,
    cost: costOf,
  });
  expect(r.trimmed).toBe(false);
  expect(r.tools).toEqual(tools);
  expect(r.kept).toBe(2);
  expect(r.dropped).toBe(0);
});

test("32k 现场：超预算时裁到预算内，核心工具全保留，顺序不乱", () => {
  // 模拟真实形态：base 工具在前、外围（媒体生成 / 浏览器 / MCP）在后
  const spec: Array<[string, number]> = [
    ...CORE_TOOLS.map((n) => [n, 50] as [string, number]),
    ["bash", 400],
    ["write_file", 200],
    ["spawn_image", 250],
    ["browser_click", 300],
    ["mcp_foo_bar", 500],
  ];
  const tools = makeTools(spec);
  const r = trimToolsToBudget({
    tools,
    systemPromptTokens: 3333,
    contextWindow: 32768,
    cost: costOf,
  });
  // 总 1700 ≤ 16327：不该裁 —— 用更大的系统提示压出超预算场景
  expect(r.trimmed).toBe(false);

  const tight = trimToolsToBudget({
    tools,
    systemPromptTokens: 18900,
    contextWindow: 32768,
    cost: costOf,
  });
  // budget = 19660 − 18900 = 760，总 1700 超出 → 裁
  expect(tight.trimmed).toBe(true);
  expect(tight.budget).toBe(760);
  // 核心工具一个不少
  const keptNames = tight.tools.map((t) => t.name);
  for (const core of CORE_TOOLS) expect(keptNames).toContain(core);
  // 剩余装填不超预算（核心 350 + bash 400 = 750，browser/mcp 装不下）
  expect(tight.tokensAfter).toBeLessThanOrEqual(tight.budget);
  expect(tight.kept).toBe(CORE_TOOLS.length + 1);
  // 顺序保持原序（核心不挪位、装填按原顺序）
  const orderIdx = keptNames.map((n) => spec.findIndex(([name]) => name === n));
  expect([...orderIdx].sort((a, b) => a - b)).toEqual(orderIdx);
  // 被裁的是排在外围的
  expect(tight.droppedNames).toEqual(["write_file", "spawn_image", "browser_click", "mcp_foo_bar"]);
});

test("核心工具无条件保留：哪怕核心本身就把预算吃满", () => {
  const tools = makeTools(CORE_TOOLS.map((n) => [n, 500] as [string, number]));
  const r = trimToolsToBudget({
    tools,
    systemPromptTokens: 19_000,
    contextWindow: 32768, // budget = 660，核心 7 × 500 = 3500 装不下
    cost: costOf,
  });
  expect(r.trimmed).toBe(true);
  expect(r.kept).toBe(CORE_TOOLS.length);
  expect(r.dropped).toBe(0);
  // 超出预算的部分如实报出（发送前预检负责拦截，这里不静默砍底线）
  expect(r.tokensAfter).toBeGreaterThan(r.budget);
});

test("幂等：裁剪结果再过一遍不变化", () => {
  const tools = makeTools([
    ...CORE_TOOLS.map((n) => [n, 50] as [string, number]),
    ["bash", 400],
    ["browser_click", 300],
    ["mcp_foo_bar", 500],
  ]);
  const first = trimToolsToBudget({
    tools,
    systemPromptTokens: 18900,
    contextWindow: 32768,
    cost: costOf,
  });
  expect(first.trimmed).toBe(true);
  const second = trimToolsToBudget({
    tools: first.tools,
    systemPromptTokens: 18900,
    contextWindow: 32768,
    cost: costOf,
  });
  expect(second.trimmed).toBe(false);
  expect(second.tools).toEqual(first.tools);
});

test("负成本按 0 处理：不计入总量，也不会把预算算负", () => {
  const tools = makeTools([
    ["read_file", -50],
    ["bash", 300],
  ]);
  const r = trimToolsToBudget({
    tools,
    systemPromptTokens: 19_000,
    contextWindow: 32768,
    cost: costOf,
  });
  // 300（负值钳到 0）≤ 660：不裁，但成本按钳位后的算
  expect(r.trimmed).toBe(false);
  expect(r.tokensBefore).toBe(300);
});
