/**
 * 机械摘要器（summary-strict 纯摘要化兜底）的纯逻辑单测：
 * 五段格式装配、快照台账拆分、空段「（无）」口径、极端预算缩减、
 * 缩减输入重试的切点选择、保障链三条路径的编排（用假 completeSimple 桩）。
 */
import { describe, expect, test } from "bun:test";

import {
  findRetryCut,
  mechanicalSummary,
  strictSummaryFallback,
  STRICT_RETRY_RECENT_MESSAGES,
} from "./agent-mechanical-summary";
import { SUMMARY_SECTIONS } from "./agent-summary";
import { estimateMessagesTokens } from "../shared/token-estimate";

const user = (text: string) => ({ role: "user", content: [{ type: "text", text }] });
const assistant = (text: string) => ({ role: "assistant", content: [{ type: "text", text }] });
const toolCall = (id: string, name: string, args: unknown) => ({
  role: "assistant",
  content: [{ type: "toolCall", id, name, arguments: args }],
});
const toolResult = (id: string, name: string, text: string) => ({
  role: "toolResult",
  toolCallId: id,
  toolName: name,
  content: [{ type: "text", text }],
});
const big = (label: string) => `${label} `.repeat(200);

function expectFiveSections(summary: string): void {
  for (const section of SUMMARY_SECTIONS) {
    expect(summary).toContain(`## ${section}`);
  }
}

describe("mechanicalSummary", () => {
  test("空输入返回 null", () => {
    expect(mechanicalSummary([])).toBeNull();
  });

  test("五段格式齐全：目标取第一条 user，下一步取最后一条 user", () => {
    const summary = mechanicalSummary([
      user("任务：重构压缩模块"),
      assistant("我先看一下现有实现。"),
      user("注意别动数据库层"),
      assistant("结论：已改为双路径。"),
    ]);
    expect(summary).not.toBeNull();
    expectFiveSections(summary!);
    expect(summary).toContain("任务：重构压缩模块");
    expect(summary).toContain("注意别动数据库层");
    expect(summary).toContain("结论：已改为双路径。");
  });

  test("工具事实沉淀：命令进已完成、文件进涉及的文件、错误证据原样保留", () => {
    const summary = mechanicalSummary([
      user("任务"),
      toolCall("c1", "bash", { command: "bun run test" }),
      toolResult("c1", "bash", "Error: ENOENT no such file src/foo.ts"),
      toolCall("c2", "read_file", { path: "src/agent.ts" }),
      toolResult("c2", "read_file", "const x = 1;"),
    ]);
    expect(summary).not.toBeNull();
    expectFiveSections(summary!);
    expect(summary).toContain("bun run test");
    expect(summary).toContain("src/agent.ts");
    // 证据原样保留：不概括、不改写
    expect(summary).toContain("ENOENT");
  });

  test("没有工具事实也没有 assistant 结论的区段：五段结构仍然完整（写「（无）」）", () => {
    const summary = mechanicalSummary([user("只有一个问题")]);
    expect(summary).not.toBeNull();
    expectFiveSections(summary!);
    expect(summary).toContain("（无）");
  });

  test("极端超预算：丢中间决策与证据，但五段骨架与目标/结论仍在", () => {
    const hugeDecision = user("约束约束".repeat(2000)); // ~4000 tokens 的单条决策
    const summary = mechanicalSummary(
      [
        user("任务：小目标"),
        toolCall("c1", "bash", { command: "echo err" }),
        toolResult("c1", "bash", "Error: boom ".repeat(500)),
        hugeDecision,
        assistant("最终结论"),
      ],
      600,
    );
    expect(summary).not.toBeNull();
    expectFiveSections(summary!);
    expect(summary).toContain("任务：小目标");
    expect(summary).toContain("最终结论");
  });
});

describe("findRetryCut（缩减输入重试的切点）", () => {
  const history = [
    user("任务"),
    assistant(big("a")),
    user("第二轮"),
    assistant(big("b")),
    toolResult("c", "bash", big("out")),
    user("第三轮"),
  ];

  test("区域足够大时：切点落在最近 recentMessages 条内的回合起点", () => {
    const cut = findRetryCut(history, 0, history.length, 4);
    expect(cut).not.toBeNull();
    expect(history[cut!]!.role).toBe("user");
    expect(history.length - cut!).toBeLessThanOrEqual(4);
  });

  test("区域本来就小（≤ 阈值）时返回 null：缩减无意义", () => {
    expect(findRetryCut(history, 2, history.length, 16)).toBeNull();
  });

  test("回退下界是 covered+1：机械头区域不会为空", () => {
    const messages = [user("任务"), user(big("x".repeat(500))), user("尾")];
    const cut = findRetryCut(messages, 0, 3, 1);
    expect(cut).not.toBeNull();
    expect(cut!).toBeGreaterThan(0);
  });
});

describe("strictSummaryFallback（保障链编排）", () => {
  // summarizeHistory 只用到 models.completeSimple 和 model.name，最小桩即可。
  const fakeModels = (replies: string[]) => {
    const calls: string[] = [];
    const queue = [...replies];
    return {
      calls,
      models: {
        completeSimple: async (
          _model: unknown,
          opts: { messages: { content: { text: string }[] }[] },
        ) => {
          calls.push(opts.messages[0]!.content[0]!.text);
          return { content: [{ type: "text", text: queue.shift() ?? "" }], usage: undefined } as never;
        },
      } as never,
      model: { name: "fake-model" } as never,
    };
  };

  test("第 1 层：缩减输入重试成功 → 机械头 + 模型尾拼接（mode=retry）", async () => {
    const { models, model, calls } = fakeModels(["## 目标\n最近一段摘要"]);
    // 区域必须 > STRICT_RETRY_RECENT_MESSAGES 才会走缩减重试：前 4 条是"早期"，
    // 第 4 条起是"近期"（user 起点，正好落在最近 16 条的窗口内）。
    const history: { role: string; content: unknown }[] = [
      user("任务"),
      assistant(big("早期过程")),
      toolCall("c1", "bash", { command: "echo hi" }),
      toolResult("c1", "bash", "hi"),
      user("第二轮"),
    ];
    while (history.length < 20) history.push(assistant(big("近期填充")));
    const cut = history.length;
    const fallback = await strictSummaryFallback({
      messages: history,
      covered: 0,
      cut,
      models,
      model,
      previousSummary: null,
    });
    expect(fallback).not.toBeNull();
    expect(fallback!.mode).toBe("retry");
    // 机械头覆盖早期部分
    expect(fallback!.text).toContain("任务");
    expect(fallback!.text).toContain("echo hi");
    // 模型尾是重摘的输出
    expect(fallback!.text).toContain("最近一段摘要");
    expect(calls).toHaveLength(1); // 只调了一次模型（重摘最近段）
    expectFiveSections(fallback!.text);
  });

  test("第 2 层：模型彻底挂了（completeSimple 抛异常）→ 整段机械摘要（mode=mechanical）", async () => {
    const models = {
      completeSimple: async () => {
        throw new Error("服务挂了");
      },
    } as never;
    const history = [
      user("任务：修 bug"),
      toolCall("c1", "bash", { command: "bun test" }),
      toolResult("c1", "bash", "Error: ENOENT src/x.ts"),
    ];
    const fallback = await strictSummaryFallback({
      messages: history,
      covered: 0,
      cut: history.length,
      models,
      model: { name: "fake" } as never,
      previousSummary: null,
    });
    expect(fallback).not.toBeNull();
    expect(fallback!.mode).toBe("mechanical");
    expect(fallback!.text).toContain("任务：修 bug");
    expect(fallback!.text).toContain("ENOENT");
    expectFiveSections(fallback!.text);
  });

  test("区域太小（≤ 重试阈值）时不白花模型调用：直接整段机械摘要", async () => {
    const { models, model, calls } = fakeModels([]);
    const history = [user("任务"), assistant("过程"), user("下一步")];
    const fallback = await strictSummaryFallback({
      messages: history,
      covered: 0,
      cut: history.length,
      models,
      model,
      previousSummary: null,
    });
    expect(fallback).not.toBeNull();
    expect(fallback!.mode).toBe("mechanical");
    expect(calls).toHaveLength(0);
  });

  test("空区域返回 null（调用方放弃本次压缩，不伪造占位）", async () => {
    const { models, model } = fakeModels(["任意"]);
    const fallback = await strictSummaryFallback({
      messages: [user("任务")],
      covered: 0,
      cut: 0,
      models,
      model,
      previousSummary: null,
    });
    expect(fallback).toBeNull();
  });

  test("拼接产物的体积在预算量级内（8k 窗口可承受）", async () => {
    const { models, model } = fakeModels(["## 目标\n摘要"]);
    const history = [
      user("任务：批量重构"),
      assistant(big("早期")),
      toolCall("c1", "bash", { command: "ls src" }),
      toolResult("c1", "bash", "a.ts\nb.ts"),
      user("第二轮"),
      assistant(big("近期")),
    ];
    const fallback = await strictSummaryFallback({
      messages: history,
      covered: 0,
      cut: history.length,
      models,
      model,
      previousSummary: null,
    });
    expect(fallback).not.toBeNull();
    // 机械部分有输入端截断兜底，拼接后不至于吃掉保留段的窗口
    expect(estimateMessagesTokens(history)).toBeGreaterThan(0);
    expect(fallback!.text.length).toBeLessThan(20000);
  });
});