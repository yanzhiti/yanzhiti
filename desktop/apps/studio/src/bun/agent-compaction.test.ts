/**
 * 上下文压缩单测：token 估算、裁剪边界（保留任务陈述与最近消息）、
 * 「预算充足时绝不改动」这条安全约束，以及重复读取的去重。
 */
import { describe, expect, test } from "bun:test";

import {
  buildAkvOperations,
  compactMessages,
  estimateMessagesTokens,
  estimateTokens,
  isDroppableToolResult,
  pruneSupersededReads,
  rollingDropToolResults,
} from "./agent-compaction";

const message = (role: string, content: string) => ({ role, content });

/** 造一次「助手发起读取 → 收到结果」的配对。 */
const readCall = (id: string, path: string, args: Record<string, unknown> = {}) => ({
  role: "assistant",
  content: [{ type: "toolCall", id, name: "read_file", arguments: { path, ...args } }],
});
const readResult = (id: string, text: string) => ({
  role: "toolResult",
  toolCallId: id,
  toolName: "read_file",
  content: [{ type: "text", text }],
});
/** 通用工具配对（白名单/保护窗用例用）。 */
const toolCall = (id: string, name: string, args: Record<string, unknown> = {}) => ({
  role: "assistant",
  content: [{ type: "toolCall", id, name, arguments: args }],
});
const toolResult = (id: string, name: string, text: string) => ({
  role: "toolResult",
  toolCallId: id,
  toolName: name,
  content: [{ type: "text", text }],
});

describe("estimateTokens", () => {
  test("中文按字、英文按字符比例估算", () => {
    expect(estimateTokens("你好世界")).toBe(4);
    expect(estimateTokens("hello world")).toBe(3); // 11 * 0.25 → 3
    expect(estimateTokens("")).toBe(0);
  });

  test("混合内容比纯英文更贵（同样长度下中文占比越高 token 越多）", () => {
    expect(estimateTokens("这是一个测试")).toBeGreaterThan(estimateTokens("abcdefgh"));
  });

  test("分块 content 也会被算进去（工具调用块不能漏）", () => {
    const tokens = estimateMessagesTokens([
      { role: "assistant", content: [{ type: "text", text: "读文件" }, { type: "toolCall" }] },
    ]);
    expect(tokens).toBeGreaterThan(0);
  });
});

describe("compactMessages", () => {
  const placeholder = (dropped: number) => message("user", `（已省略 ${dropped} 条）`);

  test("预算充足时原样返回", () => {
    const messages = [
      message("user", "任务"),
      message("assistant", "好的"),
      message("user", "继续"),
    ];
    const result = compactMessages(messages, 10_000, placeholder);
    expect(result.dropped).toBe(0);
    expect(result.messages).toBe(messages);
  });

  test("超预算时保留任务陈述与最近消息，中间换成占位说明", () => {
    const messages = [message("user", "把项目跑起来")];
    for (let i = 0; i < 40; i += 1) {
      messages.push(
        message(
          i % 2 === 0 ? "assistant" : "user",
          `第 ${i} 步：这是一段比较长的中文内容用来撑爆预算`,
        ),
      );
    }
    const result = compactMessages(messages, 200, placeholder);
    expect(result.dropped).toBeGreaterThan(0);
    expect(result.messages[0]).toEqual(message("user", "把项目跑起来"));
    expect(result.messages[1]?.content).toContain("已省略");
    expect(result.messages.length).toBeLessThan(messages.length);
    // 最后一条必须还是最新的那条，模型要能看到"刚刚发生了什么"
    expect(result.messages[result.messages.length - 1]).toEqual(messages[messages.length - 1]);
    expect(result.tokensAfter).toBeLessThan(result.tokensBefore);
  });

  test("至少保留最后 4 条（预算再紧也不把最近的上下文清空）", () => {
    const messages = [message("user", "任务")];
    for (let i = 0; i < 20; i += 1)
      messages.push(message("user", `很长的消息内容 ${i} `.repeat(20)));
    const result = compactMessages(messages, 10, placeholder);
    // 1 条任务 + 1 条占位 + 至少 4 条最近消息
    expect(result.messages.length).toBeGreaterThanOrEqual(6);
  });

  test("尾部不会以工具结果开头（否则真实服务会 400）", () => {
    const messages = [
      message("user", "任务陈述"),
      message("assistant", "先读文件"),
      message("tool", "文件内容很长很长的内容块 ".repeat(30)),
      message("tool", "另一段工具结果 ".repeat(30)),
      message("assistant", "继续"),
      message("tool", "工具结果 ".repeat(30)),
    ];
    const result = compactMessages(messages, 40, placeholder);
    expect(result.messages[0]?.role).toBe("user");
    expect(result.messages[1]?.role).toBe("user"); // 占位说明
    expect(result.messages[2]?.role).not.toBe("tool");
  });

  test("同样拦住 AgentMessage 形态的工具结果（transformContext 里角色叫 toolResult）", () => {
    // 回归：真实运行时 `transformContext` 收到的是 AgentMessage，工具结果的角色是
    // `toolResult` 而不是线上协议里的 `tool`。只匹配 `tool` 的话这道保护等于没生效。
    const messages = [
      message("user", "任务陈述"),
      message("assistant", "先读文件"),
      message("toolResult", "文件内容很长很长的内容块 ".repeat(30)),
      message("toolResult", "另一段工具结果 ".repeat(30)),
      message("assistant", "继续"),
      message("toolResult", "工具结果 ".repeat(30)),
    ];
    const result = compactMessages(messages, 40, placeholder);
    expect(result.messages[2]?.role).not.toBe("toolResult");
  });

  test("消息很少时不动（避免刚开会话就触发压缩）", () => {
    const messages = [message("user", "任务"), message("assistant", "x".repeat(5000))];
    const result = compactMessages(messages, 10, placeholder);
    expect(result.dropped).toBe(0);
    expect(result.messages).toBe(messages);
  });

  test("预算内裁剪；预算小到放不下最小保留量时以「保留最近 4 条」为准", () => {
    const many = () => [
      message("user", "任务"),
      ...Array.from({ length: 30 }, (_, i) =>
        message("user", `第 ${i} 步的详细说明文字，用来把预算撑开`),
      ),
    ];

    // 正常预算：裁剪后必须落在预算里
    const relaxed = compactMessages(many(), 120, placeholder);
    expect(relaxed.tokensAfter).toBeLessThanOrEqual(120);
    expect(relaxed.dropped).toBeGreaterThan(0);

    // 预算极端小：最小保留量优先（宁可超预算，也不能让模型看不见最近发生的事）
    const tight = compactMessages(many(), 20, placeholder);
    expect(tight.messages.length).toBe(6); // 任务 + 占位 + 最近 4 条
    expect(tight.tokensAfter).toBeLessThan(tight.tokensBefore);
  });

  test("protectedCount=2：任务陈述与工作台账一起被钉住（小模型的失忆防线）", () => {
    const messages = [
      message("user", "任务陈述"),
      message("user", "（工作台账）目标：把项目跑起来"),
    ];
    for (let i = 0; i < 40; i += 1) {
      messages.push(
        message(i % 2 === 0 ? "assistant" : "user", `第 ${i} 步：一段比较长的中文内容用来撑爆预算`),
      );
    }
    const result = compactMessages(messages, 200, placeholder, 2);
    expect(result.dropped).toBeGreaterThan(0);
    // 前两条（任务陈述 + 台账）原样保留，占位从第三条开始
    expect(result.messages[0]).toEqual(message("user", "任务陈述"));
    expect(result.messages[1]).toEqual(message("user", "（工作台账）目标：把项目跑起来"));
    expect(result.messages[2]?.content).toContain("已省略");
  });

  test("protectedCount 超过消息条数时不越界（回落到实际条数）", () => {
    const messages = [message("user", "任务"), message("user", "台账")];
    const result = compactMessages(messages, 10, placeholder, 5);
    expect(result.dropped).toBe(0);
    expect(result.messages).toBe(messages);
  });
});

describe("pruneSupersededReads", () => {
  const placeholder = (path: string) => `（已省略：${path} 的旧读取结果）`;
  const big = (label: string) => `${label} `.repeat(400); // 每条都足够大，能过 MIN_PRUNE_TOKENS

  test("同一路径的旧读取被最新的整份读取取代", () => {
    const messages = [
      message("user", "改一下 a.ts"),
      readCall("c1", "a.ts"),
      readResult("c1", big("第一次读到的旧内容")),
      message("assistant", "改完再读一遍"),
      readCall("c2", "a.ts"),
      readResult("c2", big("第二次读到的内容")),
    ];
    const result = pruneSupersededReads(messages, placeholder);
    expect(result.pruned).toBe(1);
    expect(result.tokensSaved).toBeGreaterThan(0);
    // 旧的那条被换成占位，新的那条原样保留
    expect(JSON.stringify(result.messages[2])).toContain("已省略");
    expect(JSON.stringify(result.messages[2])).not.toContain("第一次读到的旧内容");
    expect(JSON.stringify(result.messages[5])).toContain("第二次读到的内容");
    // 消息条数与顺序不变（工具调用与结果的配对不能被打散）
    expect(result.messages.length).toBe(messages.length);
    expect(result.messages[1]).toEqual(messages[1]);
  });

  test("最新一次只是分页读取时，绝不丢旧的全量结果", () => {
    const messages = [
      readCall("c1", "a.ts"),
      readResult("c1", big("全量内容")),
      readCall("c2", "a.ts", { offset: 40, limit: 20 }),
      readResult("c2", big("只看 40-60 行")),
    ];
    const result = pruneSupersededReads(messages, placeholder);
    expect(result.pruned).toBe(0);
    expect(result.messages).toBe(messages);
  });

  test("分页读在前、全量读在后：旧的分页结果可以省", () => {
    const messages = [
      readCall("c1", "a.ts", { offset: 0, limit: 20 }),
      readResult("c1", big("前 20 行")),
      readCall("c2", "a.ts"),
      readResult("c2", big("后来整份读了一遍")),
    ];
    expect(pruneSupersededReads(messages, placeholder).pruned).toBe(1);
  });

  test("不同路径 / 不同工具之间互不取代", () => {
    const messages = [
      readCall("c1", "a.ts"),
      readResult("c1", big("a 的内容")),
      readCall("c2", "b.ts"),
      readResult("c2", big("b 的内容")),
      {
        role: "assistant",
        content: [{ type: "toolCall", id: "c3", name: "grep", arguments: { pattern: "x" } }],
      },
      {
        role: "toolResult",
        toolCallId: "c3",
        toolName: "grep",
        content: [{ type: "text", text: big("grep 结果") }],
      },
    ];
    expect(pruneSupersededReads(messages, placeholder).pruned).toBe(0);
  });

  test("省下的量太小就不动手（占位文本自己也要花 token）", () => {
    const messages = [
      readCall("c1", "a.ts"),
      readResult("c1", "短"),
      readCall("c2", "a.ts"),
      readResult("c2", "也短"),
    ];
    expect(pruneSupersededReads(messages, placeholder).pruned).toBe(0);
  });
});
describe("rollingDropToolResults", () => {
  const dropPlaceholder = (name: string) => `[dropped ${name}]`;

  test("保留最近 N 条工具响应，更早的替换为占位；assistant 全部保留", () => {
    const messages = [
      message("user", "任务"),
      readCall("c1", "a.ts"),
      readResult("c1", "AAAA".repeat(200)),
      message("assistant", "第一步推理"),
      readCall("c2", "b.ts"),
      readResult("c2", "BBBB".repeat(200)),
      message("assistant", "第二步推理"),
      readCall("c3", "c.ts"),
      readResult("c3", "CCCC".repeat(200)),
    ];
    const rolled = rollingDropToolResults(messages, 1, dropPlaceholder);
    expect(rolled.dropped).toBe(2); // c1、c2 被丢，c3 保留
    // assistant 消息原样保留
    expect(rolled.messages[3]).toEqual(message("assistant", "第一步推理"));
    expect(rolled.messages[6]).toEqual(message("assistant", "第二步推理"));
    // 最近一条工具响应保留原文
    expect(rolled.messages[8]).toEqual(readResult("c3", "CCCC".repeat(200)));
    // 省了 token
    expect(rolled.tokensSaved).toBeGreaterThan(0);
  });

  test("工具响应不超过 N 条时不动手", () => {
    const messages = [
      message("user", "任务"),
      readCall("c1", "a.ts"),
      readResult("c1", "AAAA".repeat(200)),
      readCall("c2", "b.ts"),
      readResult("c2", "BBBB".repeat(200)),
    ];
    expect(rollingDropToolResults(messages, 5, dropPlaceholder).dropped).toBe(0);
  });

  test("keepN=0 关闭（不动）", () => {
    const messages = [
      message("user", "x"),
      readCall("c1", "a.ts"),
      readResult("c1", "A".repeat(500)),
    ];
    expect(rollingDropToolResults(messages, 0, dropPlaceholder).dropped).toBe(0);
  });

  test("toolCall 与 toolResult 的配对不被破坏（只换 content 不动 role/toolCallId）", () => {
    const messages = [
      message("user", "任务"),
      readCall("c1", "a.ts"),
      readResult("c1", "AAAA".repeat(200)),
      readCall("c2", "b.ts"),
      readResult("c2", "BBBB".repeat(200)),
    ];
    const rolled = rollingDropToolResults(messages, 1, dropPlaceholder);
    // c1 的 toolResult 仍可按 toolCallId="c1" 配对，role 不变
    const replaced = rolled.messages[2] as { role: string; toolCallId: string; content: unknown };
    expect(replaced.role).toBe("toolResult");
    expect(replaced.toolCallId).toBe("c1");
  });
});
describe("isDroppableToolResult 白名单（对齐 CodeArts agentkernel：只丢只读工具）", () => {
  test("只读工具白名单内 → 可丢", () => {
    for (const name of ["read_file", "list_dir", "grep", "glob", "search_history"]) {
      expect(isDroppableToolResult(name, {})).toBe(true);
    }
  });
  test("副作用工具（edit_file / write_file）→ 绝不丢", () => {
    expect(isDroppableToolResult("edit_file", {})).toBe(false);
    expect(isDroppableToolResult("write_file", { path: "a.ts", content: "..." })).toBe(false);
  });
  test("未知名单的工具 → fail-closed 不可丢", () => {
    expect(isDroppableToolResult("mcp_unknown_tool", {})).toBe(false);
  });
  test("bash：只读命令可丢，写命令绝不可丢", () => {
    expect(isDroppableToolResult("bash", { command: "cat package.json" })).toBe(true);
    expect(isDroppableToolResult("bash", { command: "ls -la src/" })).toBe(true);
    expect(isDroppableToolResult("bash", { command: "rg pattern src/" })).toBe(true);
    expect(isDroppableToolResult("bash", { command: "npm test" })).toBe(false);
    expect(isDroppableToolResult("bash", { command: "rm -rf dist" })).toBe(false);
    expect(isDroppableToolResult("bash", {})).toBe(false); // 没有命令参数 → 不可丢
  });
});

describe("rollingDropToolResults 白名单与保护窗（CodeArts history_prune 对齐）", () => {
  test("白名单外的旧工具响应（edit_file）不被丢，只读的照常丢", () => {
    const messages = [
      message("user", "任务"),
      readCall("c1", "a.ts"),
      readResult("c1", "AAAA".repeat(200)),
      toolCall("c2", "edit_file", { path: "a.ts" }),
      toolResult("c2", "edit_file", "编辑成功".repeat(50)),
      readCall("c3", "b.ts"),
      readResult("c3", "CCCC".repeat(200)),
    ];
    const rolled = rollingDropToolResults(messages, 1, (name) => `[dropped ${name}]`);
    // c1（read_file）被丢；c2（edit_file）被白名单拦下；c3 保留（keepN）
    expect(rolled.dropped).toBe(1);
    expect(rolled.skippedProtected).toBe(1);
    expect((rolled.messages[4] as { content: unknown }).content).toEqual(
      toolResult("c2", "edit_file", "编辑成功".repeat(50)).content,
    );
  });

  test("bash 写命令的旧结果不被丢（即使超出 keepN）", () => {
    const messages = [
      message("user", "任务"),
      toolCall("c1", "bash", { command: "npm test" }),
      toolResult("c1", "bash", "tests passed".repeat(100)),
      toolCall("c2", "bash", { command: "cat a.txt" }),
      toolResult("c2", "bash", "file content".repeat(100)),
      toolCall("c3", "bash", { command: "cat b.txt" }),
      toolResult("c3", "bash", "more content".repeat(100)),
    ];
    const rolled = rollingDropToolResults(messages, 1, (name) => `[dropped ${name}]`);
    // keepN=1 保留 c3；候选 = [c2, c1]：c2（cat，只读）被丢，c1（npm test，写）被拦
    expect(rolled.dropped).toBe(1);
    expect(rolled.skippedProtected).toBe(1);
    expect((rolled.messages[2] as { content: unknown }).content).toEqual(
      toolResult("c1", "bash", "tests passed".repeat(100)).content,
    );
  });

  test("保护窗：最近用户指令之后的工具结果不丢（多轮会话）", () => {
    const messages = [
      message("user", "第一个任务"),
      readCall("c1", "a.ts"),
      readResult("c1", "AAAA".repeat(200)),
      readCall("c2", "b.ts"),
      readResult("c2", "BBBB".repeat(200)),
      message("user", "修正一下刚才的做法"),
      readCall("c3", "c.ts"),
      readResult("c3", "CCCC".repeat(200)),
    ];
    const rolled = rollingDropToolResults(messages, 1, (name) => `[dropped ${name}]`);
    // 保护窗 = 最后一条用户消息（下标 5）之后的工具结果 → c3 不丢。
    // c1、c2 都在保护窗之前且是只读白名单 → 都被丢。
    expect(rolled.dropped).toBe(2);
    expect(rolled.skippedProtected).toBe(0);
    // c3 原文保留
    expect(rolled.messages[7]).toEqual(readResult("c3", "CCCC".repeat(200)));
  });

  test("单指令会话（只有开头一条任务陈述）保护窗退化为 keepN 近因保护", () => {
    // 与现有用例同构：user 在下标 0，保护窗不启用（否则会覆盖全部工具结果使机制失效）
    const messages = [
      message("user", "任务"),
      readCall("c1", "a.ts"),
      readResult("c1", "AAAA".repeat(200)),
      readCall("c2", "b.ts"),
      readResult("c2", "BBBB".repeat(200)),
      readCall("c3", "c.ts"),
      readResult("c3", "CCCC".repeat(200)),
    ];
    const rolled = rollingDropToolResults(messages, 1, (name) => `[dropped ${name}]`);
    expect(rolled.dropped).toBe(2); // c1、c2 正常丢
  });
});

describe("buildAkvOperations", () => {
  test("保留最近 N 条工具响应 KV，更早的 drop + reposition（B5 AKV 协议）", () => {
    const messages = [
      { role: "user" },
      { role: "assistant" },
      toolResult("k1", "read_file", "x"), // idx 2
      { role: "assistant" },
      toolResult("k2", "read_file", "y"), // idx 4
      { role: "assistant" },
      toolResult("k3", "read_file", "z"), // idx 6（最近）
    ];
    const ops = buildAkvOperations(messages, 1);
    // trigger = 6（最近），drop = [4, 2]（更早的，从后往前收集后 slice(1)；都是只读白名单）
    expect(ops.drop_message["6"]).toEqual([4, 2]);
    expect(ops.reposition).toEqual([6]);
  });

  test("白名单外（副作用工具 / 无名字段）的旧结果不进 drop_message（fail-closed）", () => {
    const messages = [
      { role: "user" },
      toolResult("k1", "edit_file", "x"), // 副作用工具
      toolResult("k2", undefined as unknown as string, "y"), // 无名字段
      toolResult("k3", "read_file", "z"), // 最近
    ];
    const ops = buildAkvOperations(messages, 1);
    expect(ops.drop_message).toEqual({});
    expect(ops.reposition).toEqual([]);
  });

  test("工具响应不超过 N 条时不操作", () => {
    const messages = [{ role: "user" }, { role: "toolResult" }, { role: "toolResult" }];
    const ops = buildAkvOperations(messages, 5);
    expect(ops.drop_message).toEqual({});
    expect(ops.reposition).toEqual([]);
  });

  test("keepN=0 关闭", () => {
    const messages = [{ role: "user" }, { role: "toolResult" }, { role: "toolResult" }];
    expect(buildAkvOperations(messages, 0).drop_message).toEqual({});
  });
});

describe("compactMessages with semantic relevance", () => {
  const placeholder = (dropped: number) => message("user", `（已省略 ${dropped} 条）`);

  test("不传 lowRelevanceIndices 时行为不变", () => {
    const messages = [message("user", "任务")];
    for (let i = 0; i < 20; i += 1) messages.push(message("user", `很长的消息 ${i} `.repeat(20)));
    const withoutRelevance = compactMessages(messages, 200, placeholder);
    const withEmpty = compactMessages(messages, 200, placeholder, 1, new Set());
    expect(withoutRelevance.dropped).toBe(withEmpty.dropped);
    expect(withoutRelevance.messages.length).toBe(withEmpty.messages.length);
  });

  test("预算紧张时低相关消息被优先裁掉", () => {
    const messages = [message("user", "fix authentication bug")];
    for (let i = 0; i < 30; i += 1) {
      messages.push(message(i % 2 === 0 ? "assistant" : "user", `消息 ${i}：`.padEnd(60, "x")));
    }
    // 标记中间几条为低相关
    const lowRel = new Set([5, 6, 10, 11, 15, 16]);
    const resultWithRelevance = compactMessages(messages, 300, placeholder, 1, lowRel);
    const resultWithout = compactMessages(messages, 300, placeholder, 1);
    // 带低相关标记的裁剪应该保留更多消息（因为低相关的被跳过后预算给高相关的）
    // 或至少不比无标记的少
    expect(resultWithRelevance.messages.length).toBeGreaterThanOrEqual(
      resultWithout.messages.length,
    );
    // 丢弃计数区分"因低相关被优先丢弃"与"被预算挤掉"：只有前者 > 0
    expect(resultWithRelevance.droppedLowRelevance).toBeGreaterThan(0);
    expect(resultWithRelevance.droppedLowRelevance).toBeLessThanOrEqual(resultWithRelevance.dropped);
    expect(resultWithRelevance.droppedLowRelevanceIndices.length).toBe(
      resultWithRelevance.droppedLowRelevance,
    );
    // 下标都来自传入的低相关集合（调用方归因的依据）
    for (const idx of resultWithRelevance.droppedLowRelevanceIndices) {
      expect(lowRel.has(idx)).toBe(true);
    }
    expect(resultWithout.droppedLowRelevance).toBe(0);
    expect(resultWithout.droppedLowRelevanceIndices).toEqual([]);
  });
});

describe("rollingDropToolResults 证据保留（SoL-Pi Evidence-Preserving Reducer）", () => {
  const dropPlaceholder = (name: string) => `[dropped ${name}]`;

  test("被丢的工具响应含错误证据时，占位保留精简证据行", () => {
    const messages = [
      message("user", "任务"),
      readCall("c1", "a.ts"),
      readResult("c1", `${"A".repeat(400)}\nError: ENOENT: no such file or directory, open 'a.ts'`),
      readCall("c2", "b.ts"),
      readResult("c2", "B".repeat(400)),
      readCall("c3", "c.ts"),
      readResult("c3", "C".repeat(400)),
    ];
    const rolled = rollingDropToolResults(messages, 1, dropPlaceholder);
    expect(rolled.dropped).toBe(2);
    // c1 有证据：占位里带 ENOENT 原文；c2 无证据：纯占位。
    const c1Text = JSON.stringify((rolled.messages[2] as { content: { text?: string }[] }).content);
    expect(c1Text).toContain("ENOENT");
    expect(c1Text).toContain("a.ts");
    const c2Text = JSON.stringify((rolled.messages[4] as { content: { text?: string }[] }).content);
    expect(c2Text).toContain("[dropped read_file]");
    expect(c2Text).not.toContain("证据");
  });

  test("证据行有全程预算上限，不会把窗口吃回来", () => {
    const messages: { role?: string; content?: unknown; toolCallId?: string; toolName?: string }[] =
      [message("user", "任务")];
    for (let i = 0; i < 30; i += 1) {
      messages.push(readCall(`c${i}`, `f${i}.ts`));
      messages.push(readResult(`c${i}`, `${"x".repeat(200)}\nError: something broke in f${i}.ts`));
    }
    const rolled = rollingDropToolResults(messages, 2, dropPlaceholder);
    const evidenceCount = rolled.messages.filter((m) =>
      JSON.stringify(m).includes("保留关键证据"),
    ).length;
    // 30 条被丢的消息里至多 10 条带证据行（ROLLING_EVIDENCE_BUDGET=10，每条 1 行）。
    expect(evidenceCount).toBeLessThanOrEqual(10);
  });
});

describe("compactMessages droppedMessages 回调（InfiAgent 状态快照数据源）", () => {
  test("回调收到被裁掉的消息段（保护头与保留区之间的一切，含语义预筛跳过的）", () => {
    const messages = [message("user", "任务")];
    for (let i = 0; i < 30; i += 1)
      messages.push(message("user", `很长的消息内容 ${i} `.repeat(10)));
    const seen: { count: number; texts: string[] } = { count: -1, texts: [] };
    const result = compactMessages(messages, 300, (dropped, droppedMessages) => {
      seen.count = dropped;
      seen.texts = droppedMessages.map((m) =>
        String((m as { content?: unknown }).content).slice(0, 30),
      );
      return message("user", `（已省略 ${dropped} 条）`);
    });
    expect(result.dropped).toBeGreaterThan(0);
    expect(seen.count).toBe(result.dropped);
    // 被裁段条数与 dropped 一致（保护头 + 保留区之外的消息全在）。
    expect(seen.texts.length).toBe(result.dropped);
    // 被裁段不含最后一条（最近消息被保留）。
    expect(seen.texts.join()).not.toContain(String(messages.length - 1));
  });

  test("未发生压缩时不调用占位回调", () => {
    const messages = [message("user", "任务"), message("user", "继续")];
    let called = 0;
    compactMessages(messages, 10_000, () => {
      called += 1;
      return message("user", "占位");
    });
    expect(called).toBe(0);
  });
});

describe("rollingDropToolResults 句柄（ObservationPack）", () => {
  const dropPlaceholder = (name: string) => `[dropped ${name}]`;

  const bigCall = (id: string, path: string) => ({
    role: "assistant",
    content: [{ type: "toolCall", id, name: "read_file", arguments: { path } }],
  });
  const bigResult = (id: string, text: string) => ({
    role: "toolResult",
    toolCallId: id,
    toolName: "read_file",
    content: [{ type: "text", text }],
  });

  test("大输出被丢时占位带句柄：规模 + tool_call_id 精确取回指引", () => {
    const messages: { role?: string; content?: unknown; toolCallId?: string; toolName?: string }[] =
      [
        message("user", "任务"),
        bigCall("call-1", "big.log"),
        bigResult("call-1", `${"y".repeat(6000)}\ntail content`),
        bigCall("call-2", "small.log"),
        bigResult("call-2", "small"),
        bigCall("call-3", "z.log"),
        bigResult("call-3", "z".repeat(6000)),
      ];
    const rolled = rollingDropToolResults(messages, 1, dropPlaceholder);
    const dropped = rolled.messages
      .slice(2, 5)
      .map((m) => JSON.stringify((m as { content: { text?: string }[] }).content))
      .join("\n");
    expect(dropped).toContain("原文约 6");
    expect(dropped).toContain("tool_call_id=call-1");
    // 小输出不带句柄（句柄比原文还贵）。
    expect(dropped).not.toContain("tool_call_id=call-2");
  });

  test("当初被转存过的大输出，句柄保留转存路径（read_file 读回）", () => {
    const messages: { role?: string; content?: unknown; toolCallId?: string; toolName?: string }[] =
      [
        message("user", "任务"),
        bigCall("call-1", "huge.log"),
        bigResult(
          "call-1",
          `${"h".repeat(5000)}\n…（输出被截断：这里只显示了前 24000 个字符，后面还有约 10 个字符没有显示，**不要**把上面当成完整内容。\n完整输出已经存到 C:/data/tool-output/1/2026-xx-huge.log，需要细节时用 read_file 读它（支持 offset / limit 分页，不会一次吃满窗口）。`,
        ),
        bigCall("call-2", "q.log"),
        bigResult("call-2", "q".repeat(6000)),
      ];
    const rolled = rollingDropToolResults(messages, 1, dropPlaceholder);
    const dropped = JSON.stringify(
      (rolled.messages[2] as { content: { text?: string }[] }).content,
    );
    expect(dropped).toContain("完整原文已存到 C:/data/tool-output/1/2026-xx-huge.log");
    expect(dropped).toContain("read_file 可分页读取");
  });
});
