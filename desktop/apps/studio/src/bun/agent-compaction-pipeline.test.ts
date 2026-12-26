/**
 * 压缩流水线的**顺序**（收网 → 去重 → 摘要 → 裁剪）。
 *
 * 为什么单开一个文件钉这个：这几步的顺序错了，界面上看不出来 ——
 * `rewind`（探索收网）曾经在这里直接 `return`，于是收网过的会话从下一次请求起
 * 永远走不到去重 / 摘要 / 裁剪：历史重新涨过窗口时（8k 窗口下几轮就够）没有任何兜底，
 * 而收网那一刻又刚好把旧摘要作废了，等于"再也压不动"。表现只是"这个会话越用越卡"，
 * 没有报错、没有日志，回看历史也看不出哪里不对。
 */
import { afterEach, describe, expect, test } from "bun:test";

import { readAppLogsInMemory } from "./app-log";
import { makeContextTransform, listAgentEvents, type CompactionHost } from "./agent";
import { CORE_TOOLS } from "./agent-router";
import { estimateMessagesTokens } from "./agent-compaction";
import {
  rememberContextOverflow,
  rememberPromptTokens,
  resetContextUsageCache,
} from "./agent-context";
import type { RewindState } from "./agent-checkpoint";
import { updateSettings } from "./db/settings";

/** 纯文本消息：内容足够长，好把 token 数顶过预算。 */
const text = (body: string) => ({ role: "user", content: [{ type: "text", text: body }] });

const filler = (tag: string, chars: number) => text(`${tag} ${"x".repeat(chars)}`);

const host = (over: Partial<CompactionHost> = {}): CompactionHost => ({
  workspace: "/tmp/yanzhiti-desk-pipeline-ws",
  summary: null,
  compactedDropped: 0,
  ...over,
});

/** 摘要那一步要真调模型，这里全程只测确定性的裁剪路径。 */
const makeTransform = (h: CompactionHost, conversationId = 9001) =>
  makeContextTransform(h, conversationId, {} as never);

afterEach(() => {
  updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
  resetContextUsageCache();
});

describe("压缩流水线", () => {
  test("收网之后照样走裁剪：上下文回到窗口之内（不是「收网完就再也不压了」）", async () => {
    const window = 512;
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: String(window) });
    // 打点**之前**就已经很长了（读了半天资料才想到打点）：收网只替换打点之后的那段，
    // 剩下的历史本身仍然超过窗口 —— 这正是"收网完还要继续压"的场景。
    // 如果收网后直接 return，这份历史就永远压不下去（实测 3211 tokens 原样发给 512 窗口的
    // 模型），8k 窗口下几轮之后必然溢出。
    const beforeCheckpoint = Array.from({ length: 30 }, (_, i) => filler(`打点前 ${i}`, 400));
    const exploration = Array.from({ length: 5 }, (_, i) => filler(`探索 ${i}`, 400));
    const messages = [text("任务：找出崩溃原因"), ...beforeCheckpoint, ...exploration];
    const rewind: RewindState = {
      at: beforeCheckpoint.length + 1,
      report: "结论：问题在 a.ts:42",
      cutTo: null,
    };

    const tokensIn = estimateMessagesTokens(messages as never);
    const out = await makeTransform(host({ rewind }))(messages as never[]);
    const tokensOut = estimateMessagesTokens(out as never);

    // 硬约束是这个：发给模型的东西必须放得进窗口，否则这一轮直接失败。
    expect(tokensOut).toBeLessThanOrEqual(window);
    // 而且确实是被"压"下来的，不是本来就小。
    expect(tokensOut).toBeLessThan(tokensIn / 4);
    // 任务陈述与那份结论都还在（压缩的既定安全约束：结论是收网后唯一的成果）。
    const joined = JSON.stringify(out);
    expect(joined).toContain("找出崩溃原因");
    expect(joined).toContain("a.ts:42");
    // 打点之后的中间过程确实被拿掉了。
    expect(joined).not.toContain("探索 0");
  });

  test("收网只在执行轨迹里记一条（按步记会刷出一整列重复行）", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const messages = [text("任务"), filler("探索", 200)];
    const rewind: RewindState = { at: 1, report: "结论", cutTo: null };
    const conversationId = 9002;
    const transform = makeTransform(host({ rewind }), conversationId);

    await transform(messages as never[]);
    expect(rewind.logged).toBe(true);
    await transform(messages as never[]);
    await transform(messages as never[]);

    // 轨迹里的 rewind 行只有一条：transformContext 每一步都会被调一次，不记标志的话
    // 一个 10 步的回合就会在时间线上排出 10 条一模一样的"探索收网"。
    const rows = listAgentEvents(conversationId).filter((e) => e.toolName === "rewind");
    expect(rows).toHaveLength(1);
    expect(rows[0]!.output).toContain("探索收网");

    // 结论消息也只放一条（反复重建上下文不会把结论叠起来）。
    const out = await transform(messages as never[]);
    const conclusionCount = JSON.stringify(out).split('"text":"（探索收网').length - 1;
    expect(conclusionCount).toBe(1);
  });

  test("收网之后新增的内容接在结论后面，再被后续裁剪正常处理", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const rewind: RewindState = { at: 1, report: "结论：问题在 a.ts:42", cutTo: null };
    const transform = makeTransform(host({ rewind }));

    await transform([text("任务"), filler("探索 A", 100), filler("探索 B", 100)] as never[]);
    // 收网之后模型接着干活：这些新消息不能被吞掉。
    const out = await transform([
      text("任务"),
      filler("探索 A", 100),
      filler("探索 B", 100),
      text("收网之后的新一步"),
    ] as never[]);

    const joined = JSON.stringify(out);
    expect(joined).toContain("收网之后的新一步");
    expect(joined).toContain("a.ts:42");
    expect(joined).not.toContain("探索 A");
  });

  test("空台账 + 无压力：原样放行，不注入占位模板（内容门控）", async () => {
    // 约束③：ledger 完全为空（无 goal/todo/结论）且上下文低于预算线时，
    // makeContextTransform 不应往 messages[0] 后塞任何工作台账/总结占位。
    // 这条锁死阶段 B 的设计意图：按内容门控，不按压力门控。
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const conversationId = 9004; // 临时库中该会话无 goal/todo/snapshot
    const messages = [
      text("任务：定位崩溃"),
      ...Array.from({ length: 45 }, (_, i) => filler(`历史 ${i}`, 400)),
    ];
    const tokensIn = estimateMessagesTokens(messages as never);

    const out = await makeTransform(host(), conversationId)(messages as never[]);
    // 冷启动 scale 先验（默认 2.5）让首轮 fitWindow 收缩到 (window−reserve)/2.5，
    // 即便无 overflow 压力，45 条历史也会被收口压缩 —— 这是第 4 项的预期语义。
    // 本测试要钉的是「内容门控」：空台账时不注入占位模板，而不是「绝不压缩」。
    expect(JSON.stringify(out)).not.toContain("工作台账");
    expect(estimateMessagesTokens(out as never)).toBeLessThan(tokensIn);
  });

  test("compact.overflow 落盘预算公式各输入（baseBudget/fitWindow/system/tool/history/scale/measured/estimated）", async () => {
    // 可观测性回归：136 次溢出一直只有 fitWindow，无法复核根因。
    // 这条钉住 detail 的 8 个字段必须随事件落盘（纯日志，不碰 fits 判定）。
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "2048" });
    const conversationId = 9010;
    // 单条消息就超窗：让 fitContextToWindow 返回 fits=false，走到 overflow 打点。
    const messages = [filler("超大单条", 20000)];
    const since = Date.now();
    await makeTransform(host({ systemPromptTokens: 100, toolTokens: 50 }), conversationId)(
      messages as never[],
    );
    const hit = readAppLogsInMemory({ event: "agent.compact.overflow", since, limit: 5 })
      .find((e) => (e.detail as Record<string, unknown>)?.conversationId === conversationId);
    expect(hit).toBeDefined();
    const d = hit!.detail as Record<string, unknown>;
    for (const key of [
      "baseBudget", "fitWindow", "systemTokens", "toolTokens",
      "historyTokens", "scale", "measured", "estimated",
    ]) {
      expect(typeof d[key] === "number").toBe(true);
    }
    expect(d.systemTokens).toBe(100);
    expect(d.toolTokens).toBe(50);
  });

  test("本地压缩后估算仍超窗即裁剪工具（不等服务端 400），落盘 tools_trimmed_for_overflow", async () => {
    // 136 次 overflow 中 0 次触发工具裁剪——旧代码只在服务端 400 重试分支裁，
    // 本地估算判定放不下（fits=false）却傻等服务端拒绝。这条钉住前移后的触发。
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "2048" });
    const conversationId = 9011;
    const messages = [filler("超大单条", 20_000)]; // 单条超窗 → fits=false
    const tools = [
      ...CORE_TOOLS.map((name) => ({ name })),
      ...Array.from({ length: 13 }, (_, i) => ({ name: `extra_tool_${i}` })),
    ];
    let applied: { name: string }[] | null = null;
    const since = Date.now();

    await makeTransform(
      host({
        overflowToolTrim: {
          tools,
          usedToolNames: new Set<string>(),
          apply: (kept) => {
            applied = kept;
          },
        },
      }),
      conversationId,
    )(messages as never[]);

    const events = readAppLogsInMemory({
      event: "agent.compact.tools_trimmed_for_overflow",
      since,
      limit: 10,
    }).filter((e) => (e.detail as Record<string, unknown>)?.conversationId === conversationId);
    expect(events.length).toBeGreaterThan(0); // 断言 tools_trimmed_for_overflow > 0
    expect((events[0]!.detail as Record<string, unknown>).trigger).toBe("local_estimate");
    expect(applied).not.toBeNull();
    expect((applied as unknown as { name: string }[]).length).toBeLessThan(tools.length);
  });

  test("超窗压力：溢出过一轮后预算收紧、历史真的被压掉（不是停止等用户重试）", async () => {
    // 场景：8192 窗口，历史估算 ~4.1k tokens —— 低于 60% 预算线（4915），
    // 正常一轮不会压缩。但上一轮请求被服务端以超窗拒绝（估算偏低 / 窗口虚配），
    // 那种响应没有 usage，实测校准拿不到证据 —— 若不记压力，重发多少次都同样被拒，
    // 用户看到的就是"上下文满了，没有压缩，而是停止"。
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const conversationId = 9003;
    const messages = [
      text("任务：定位崩溃"),
      ...Array.from({ length: 45 }, (_, i) => filler(`历史 ${i}`, 400)),
    ];
    const tokensIn = estimateMessagesTokens(messages as never);

    // 冷启动先验基线：scale=2.5 已让首轮按 (8192−2048)/2.5≈2457 收口，这份历史被压。
    const before = await makeTransform(host(), conversationId)(messages as never[]);
    const tokensBefore = estimateMessagesTokens(before as never);
    expect(tokensBefore).toBeLessThan(tokensIn);

    // 溢出一次：pressure 衰减进一步收紧，同一份历史被压得更狠（相对先验基线）。
    rememberContextOverflow(conversationId);
    const after = await makeTransform(host(), conversationId)(messages as never[]);
    const tokensOut = estimateMessagesTokens(after as never);
    expect(tokensOut).toBeLessThan(tokensIn);
    // 任务陈述永远保留。
    expect(JSON.stringify(after)).toContain("定位崩溃");
    // 轨迹把"为什么这次压得这么狠"说清楚（用户回看时间线不能是一笔糊涂账）。
    const compactRows = listAgentEvents(conversationId).filter((e) => e.toolName === "compact");
    expect(
      compactRows.some(
        (row) =>
          (row.output ?? "").includes("超窗自愈") && (row.output ?? "").includes("连续 1 次"),
      ),
    ).toBe(true);

    // 请求发进去（拿到实测 usage）后压力解除：不再叠加 pressure 收紧。
    // conv39（2026-12-09）修复：measured=3000 < estimatedNow≈4642 属「估算高估」，
    // scale 必须回 1（不再错误地套冷启动先验 2.5 放大窗口收缩）。此时 fitWindow≈6144
    // > estimated≈4642，历史本就放得下 → recovered 回到未压缩的 tokensIn，
    // 而不是旧逻辑下那个建立在错误缩放上的 tokensBefore(2417)。
    // 锯齿自愈 = 压力解除后不再叠加收紧；基线随实测校准，而非恒定先验。
    rememberPromptTokens(conversationId, 3000);
    const recovered = await makeTransform(host(), conversationId)(messages as never[]);
    expect(estimateMessagesTokens(recovered as never)).toBe(tokensIn);
  });
});

/**
 * M1 护栏（conv25-followup 第二批验收）：全链路断言——单条大工具结果
 * 不再触发 compact.overflow 的「单条消息就超窗」。修复前 capChars=fitWindow*2，
 * 单条截完仍超 messagesBudget → fits=false → 打点；修复后按单条预算收紧 → 不打点。
 */
describe("单条工具输出护栏（不打 compact.overflow）", () => {
  const bigToolResult = () => ({
    role: "toolResult", toolCallId: "c1", toolName: "read_file",
    content: [{ type: "text", text: "x".repeat(24_000) }],
  });

  test("固定开销在可救范围内时，单条 24000 字符结果收口后不打 compact.overflow", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "24576" });
    const conversationId = 9016;
    const messages = [text("任务：读大文件"), bigToolResult()];
    const since = Date.now();
    const out = await makeTransform(
      host({ systemPromptTokens: 6000, toolTokens: 6000 }), conversationId,
    )(messages as never[]);

    const hits = readAppLogsInMemory({ event: "agent.compact.overflow", since, limit: 10 })
      .filter((e) => (e.detail as Record<string, unknown>)?.conversationId === conversationId);
    expect(hits.length).toBe(0); // 护栏前：单条消息就超窗 → 有打点
    expect(estimateMessagesTokens(out as never)).toBeLessThanOrEqual(24_000);
  });
});

describe("任务再锚定（压缩后重新贴回最初任务）", () => {
  test("压缩后最后一条消息重申最初任务，避免弱模型把压缩占位当成新问题", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192" });
    const messages = [
      text("任务：找出崩溃原因，不要跑偏"),
      ...Array.from({ length: 40 }, (_, i) => filler(`历史 ${i}`, 400)),
    ];
    const out = await makeTransform(host())(messages as never[]);
    const last = out[out.length - 1] as { role?: string; content?: unknown };
    const lastText = JSON.stringify(last.content ?? "");
    expect(last.role).toBe("user");
    expect(lastText).toContain("任务锚点");
    expect(lastText).toContain("找出崩溃原因");
    expect(lastText).toContain("不是用户提问");
  });
});

describe("弱模型每轮任务锚点（不需要先发生压缩）", () => {
  test("有工具结果时在末尾重贴最初任务，强拉回任务", async () => {
    updateSettings({ AGENT_COMPACT_MODE: "trim", SERVER_CTX_SIZE: "8192", SERVER_MODE: "local" });
    const messages = [
      text("任务：汇总今日AI新闻"),
      { role: "toolResult", toolCallId: "c1", content: [{ type: "text", text: "搜索结果" }] },
    ];
    const out = await makeTransform(host())(messages as never[]);
    const last = out[out.length - 1] as { role?: string; content?: unknown };
    expect(last.role).toBe("user");
    const lastText = JSON.stringify(last.content ?? "");
    expect(lastText).toContain("任务锚点");
    expect(lastText).toContain("汇总今日AI新闻");
  });
});
