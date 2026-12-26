/**
 * 摘要式压缩的纯逻辑单测：切点选择、摘要提示拼装、替换消息的文案。
 *
 * 切点选择、摘要提示拼装、替换消息的文案，以及 `summarizeHistory` 的空摘要自愈
 * （用假 completeSimple 桩：空 → 放大 maxTokens 重试一次 → 仍空且历史够大时
 * 分块摘要再合并；异常不重试）、切块边界的选择规则。
 */
import { describe, expect, test } from "bun:test";

import { estimateMessagesTokens } from "../shared/token-estimate";
import {
  buildChunkMergePrompt,
  buildMinimalSummaryPrompt,
  buildSummaryPrompt,
  findSummaryCut,
  isTurnStart,
  SUMMARY_CHUNK_MAX_TOKENS,
  SUMMARY_SYSTEM_PROMPT,
  summarizeHistory,
  splitSummaryChunks,
  summaryMessageText,
  summarySignalOrFresh,
} from "./agent-summary";

const user = (text: string) => ({ role: "user", content: [{ type: "text", text }] });
const assistant = (text: string) => ({ role: "assistant", content: [{ type: "text", text }] });
const toolResult = (text: string) => ({ role: "toolResult", content: [{ type: "text", text }] });
const big = (label: string) => `${label} `.repeat(200);

describe("findSummaryCut", () => {
  const estimate = estimateMessagesTokens;

  test("切点落在一轮的起点（user 消息）上", () => {
    const messages = [
      user("任务"),
      assistant(big("第一轮回答")),
      toolResult(big("工具结果")),
      user(big("第二个问题")),
      assistant(big("第二轮回答")),
      user("第三个问题"),
      assistant("第三轮回答"),
    ];
    const cut = findSummaryCut(messages, 10, estimate);
    expect(cut).not.toBeNull();
    // 被切掉之后，保留下来的第一条必须是 user（否则助手消息与工具结果会被切开 → 400）
    expect(messages[cut!]!.role).toBe("user");
  });

  test("保留尾部不少于 minKeep 条，且不会切到只剩最后一条", () => {
    const messages = [user("任务"), user(big("一")), user(big("二")), user(big("三"))];
    const cut = findSummaryCut(messages, 1, estimate, 2);
    expect(cut).not.toBeNull();
    expect(messages.length - cut!).toBeGreaterThanOrEqual(2);
    // 下界取 2：摘要区域至少两条，否则等于没摘
    expect(cut!).toBeGreaterThanOrEqual(2);
  });

  test("工具密集序列（user 只在开头）也能切：assistant 回合起点算安全边界", () => {
    // 回归 conv46/47：一次 user prompt + 多轮 assistant/toolResult，唯一的 user 在 index=1。
    // 修复前只认 user 且下界 2 → cut 恒为 null → 摘要从未被调用。
    const messages = [
      user("任务"),
      assistant(big("回答")),
      toolResult(big("结果")),
      assistant(big("第二轮")),
      toolResult(big("第二轮结果")),
      assistant(big("收尾")),
    ];
    const cut = findSummaryCut(messages, 1, estimate);
    expect(cut).not.toBeNull();
    // 切点必须落在 user 或 assistant（前一条 user/toolResult）上，绝不能是 toolResult
    expect(["user", "assistant"]).toContain(messages[cut!]!.role);
    expect(cut!).toBeGreaterThanOrEqual(2);
  });

  test("conv47 真实角色序列：system 开头 + 单个 user + 多轮工具调用，能切出摘要", () => {
    const system = { role: "system", content: [{ type: "text", text: big("sys") }] };
    const messages = [
      system,
      user("读文件任务"),
      assistant(big("读 agent.ts")),
      toolResult(big("文件内容")),
      assistant(big("再读 summary")),
      toolResult(big("summary 内容")),
      assistant(big("复述")),
      toolResult(big("复述结果")),
    ];
    const cut = findSummaryCut(messages, 1, estimate);
    expect(cut).not.toBeNull();
    expect(cut!).toBeGreaterThanOrEqual(2);
    expect(["user", "assistant"]).toContain(messages[cut!]!.role);
    // assistant 与其 toolResult 不能被切开：切点若是 assistant，其后一条 toolResult 必须在保留段
    if (messages[cut!]!.role === "assistant") {
      expect(cut! < messages.length - 1).toBe(true);
    }
  });

  test("防回归：system 开头 + 纯工具结果序列，切点不得落在只有 system 的空区间", () => {
    // 2026-12-10 conv44 实测：下界被放宽到 >=1 时 cut=1（system 区），
    // serializeConversation 不处理 system → 摘要区空 → "历史里没有可读正文" → 熔断 → 裸裁剪丢历史。
    const system = { role: "system", content: [{ type: "text", text: big("sys") }] };
    const messages = [
      system,
      user("通读 agent 子系统写学习笔记"),
      toolResult(big("dir1")),
      toolResult(big("dir2")),
      toolResult(big("dir3")),
      toolResult(big("dir4")),
      toolResult(big("dir5")),
    ];
    const cut = findSummaryCut(messages, 1, estimate);
    // 要么不切（null，走确定性裁剪但不误判摘要失败），要么切点 >=2 且是 user/assistant（有正文）。
    if (cut !== null) {
      expect(cut).toBeGreaterThanOrEqual(2);
      expect(["user", "assistant"]).toContain(messages[cut]!.role);
    }
  });

  test("历史太短不动手", () => {
    expect(findSummaryCut([user("任务"), assistant("好的")], 1, estimate)).toBeNull();
    expect(findSummaryCut([user("任务"), assistant("好的"), user("再问")], 1, estimate)).toBeNull();
  });

  test("keepRecent 大到能装下全部历史时不摘要（没有可摘的部分）", () => {
    const messages = [user("任务"), user("问"), assistant("答"), user("再问"), assistant("再答")];
    expect(findSummaryCut(messages, 1_000_000, estimate, 2)).toBeNull();
  });
});

describe("buildSummaryPrompt", () => {
  test("首次摘要：带转录与输出格式，不含系统提示（系统提示单独传）", () => {
    const prompt = buildSummaryPrompt({ transcript: "[User]: 把项目跑起来" });
    expect(prompt).toContain("把项目跑起来");
    expect(prompt).toContain("## 目标");
    expect(prompt).toContain("## 未解决 / 下一步");
    // 系统提示那一句不应该被重复塞进用户消息
    expect(prompt).not.toContain(SUMMARY_SYSTEM_PROMPT);
  });

  test("续写：把已有摘要带进来，并要求更新而不是重写", () => {
    const prompt = buildSummaryPrompt({
      transcript: "新增内容",
      previousSummary: "## 目标\n跑起来",
    });
    expect(prompt).toContain("之前已经生成的摘要");
    expect(prompt).toContain("跑起来");
    expect(prompt).toContain("更新");
  });

  test("带召回记忆时标明是参考资料（不是指令）", () => {
    const prompt = buildSummaryPrompt({ transcript: "x", recalled: "用户偏好用 pnpm" });
    expect(prompt).toContain("用户偏好用 pnpm");
    expect(prompt).toContain("参考资料");
  });

  test("空白的上一版摘要 / 记忆不会产生空段落", () => {
    const prompt = buildSummaryPrompt({ transcript: "x", previousSummary: "   ", recalled: "" });
    expect(prompt).not.toContain("之前已经生成的摘要");
    expect(prompt).not.toContain("召回");
  });
});

describe("splitSummaryChunks", () => {
  // big() 每条约 250 tokens（CJK 200 + 空格折算 50）
  test("新一轮起点放不下：当前块整体收口，块的第一条都是 user", () => {
    const messages = [user(big("一")), assistant(big("二")), user(big("三")), assistant(big("四"))];
    const chunks = splitSummaryChunks(messages, 600, estimateMessagesTokens);
    expect(chunks.map((chunk) => chunk.length)).toEqual([2, 2]);
    for (const chunk of chunks) expect(chunk[0]!.role).toBe("user");
  });

  test("回合中途放不下：回退到最近一轮起点，切不产生空块", () => {
    const messages = [user(big("一")), assistant(big("二")), assistant(big("三"))];
    const chunks = splitSummaryChunks(messages, 600, estimateMessagesTokens);
    expect(chunks).toHaveLength(2);
    // 溢出的 assistant 不是轮起点，回退后 [user, assistant] 一块、余下一块
    expect(chunks[0]!.map((m) => m.role)).toEqual(["user", "assistant"]);
    expect(chunks[1]!.map((m) => m.role)).toEqual(["assistant"]);
    for (const chunk of chunks) expect(chunk.length).toBeGreaterThan(0);
  });

  test("单条超目标的巨块自成一块，不会被截断", () => {
    const huge = (label: string) => ({
      role: "user",
      content: [{ type: "text", text: label.repeat(8000) }],
    });
    const messages = [huge("一"), huge("二")];
    const chunks = splitSummaryChunks(messages, 8000, estimateMessagesTokens);
    expect(chunks).toHaveLength(2);
    expect(chunks[0]).toHaveLength(1);
    expect(chunks[1]).toHaveLength(1);
  });

  test("总量远超块数上限时放大块目标，控制调用次数", () => {
    const huge = (label: string) => ({
      role: "user",
      content: [{ type: "text", text: label.repeat(2000) }],
    });
    const messages = Array.from({ length: 8 }, (_, i) => huge(`块${i}`));
    // 8 × 2000 = 16000 tokens，maxChunks 8 → 块目标 = max(1000, 2000) = 2000 → 仍 8 块以内
    const chunks = splitSummaryChunks(messages, 1000, estimateMessagesTokens);
    expect(chunks.length).toBeLessThanOrEqual(8);
    expect(chunks.length).toBeGreaterThanOrEqual(4);
  });

  test("空历史返回空数组", () => {
    expect(splitSummaryChunks([], 8000, estimateMessagesTokens)).toEqual([]);
  });
});

describe("buildChunkMergePrompt", () => {
  test("带分段编号，并要求保持五段格式", () => {
    const prompt = buildChunkMergePrompt(["第一块摘要", "第二块摘要"]);
    expect(prompt).toContain("### 第 1 段");
    expect(prompt).toContain("第一块摘要");
    expect(prompt).toContain("### 第 2 段");
    expect(prompt).toContain("## 未解决 / 下一步");
    expect(prompt).toContain("分段摘要");
  });
});

describe("summaryMessageText", () => {
  test("写明条数、来源，并提醒摘要可能遗漏细节", () => {
    const text = summaryMessageText("## 目标\n跑起来", 12, "auto");
    expect(text).toContain("12 条");
    expect(text).toContain("自动压缩");
    expect(text).toContain("可能遗漏细节");
    expect(text).toContain("跑起来");
  });

  test("手动压缩与自动压缩的措辞不同（用户看得到区别）", () => {
    expect(summaryMessageText("x", 1, "manual")).toContain("手动压缩");
  });
});

describe("isTurnStart", () => {
  test("只有 user 消息算一轮的起点", () => {
    expect(isTurnStart(user("x"))).toBe(true);
    expect(isTurnStart(assistant("x"))).toBe(false);
    expect(isTurnStart(toolResult("x"))).toBe(false);
    expect(isTurnStart(undefined)).toBe(false);
  });
});

describe("summarizeHistory（空摘要自愈）", () => {
  // summarizeHistory 只用到 models.completeSimple 和 model.name，用最小桩就够了。
  type Call = { maxTokens: number; prompt: string };
  const fakeModels = (replies: string[]) => {
    const calls: Call[] = [];
    const queue = [...replies];
    return {
      calls,
      models: {
        completeSimple: async (
          _model: unknown,
          opts: { messages: { content: { text: string }[] }[] },
          settings: { maxTokens: number },
        ) => {
          calls.push({ maxTokens: settings.maxTokens, prompt: opts.messages[0]!.content[0]!.text });
          return {
            content: [{ type: "text", text: queue.shift() ?? "" }],
            usage: undefined,
          } as never;
        },
      } as never,
      model: { name: "fake-model" } as never,
    };
  };
  const history = [user("任务"), assistant(big("回答")), toolResult(big("结果")), user("再问")];
  /** 每条 8000 CJK 字 = 8000 tokens：两条正好切成两块（块目标 8000）。 */
  const hugeUser = (label: string) => ({
    role: "user",
    content: [{ type: "text", text: label.repeat(8000) }],
  });

  test("第一次就有正文：只调一次模型", async () => {
    const { models, model, calls } = fakeModels(["## 目标\n跑起来"]);
    const outcome = await summarizeHistory({ messages: history, cut: 1, models, model });
    expect(outcome).toMatchObject({ ok: true, summary: "## 目标\n跑起来" });
    expect(calls).toHaveLength(1);
  });

  test("空摘要 → 放大 maxTokens 重试一次，拿到正文", async () => {
    const { models, model, calls } = fakeModels(["", "## 目标\n跑起来"]);
    const outcome = await summarizeHistory({
      messages: history,
      cut: 1,
      models,
      model,
      maxTokens: 16384,
    });
    expect(outcome).toMatchObject({ ok: true, summary: "## 目标\n跑起来" });
    expect(calls).toHaveLength(2);
    expect(calls[0]!.maxTokens).toBe(16384);
    expect(calls[1]!.maxTokens).toBe(24576); // 16384 × 1.5，给 reasoning 爆发留空间
  });

  test("请求层 error（stop=error / signal aborted）：只调 1 次、不放大预算、独立 reason", async () => {
    let calls = 0;
    const models = {
      completeSimple: async () => {
        calls += 1;
        // 复刻 pi-ai createSetupErrorMessage 的假 reply
        return {
          content: [],
          stopReason: "error",
          errorMessage: "The operation was aborted.",
          usage: { input: 0, output: 0, reasoning: 0 },
        } as never;
      },
    } as never;
    const outcome = await summarizeHistory({
      messages: history,
      cut: 1,
      models,
      model: { name: "fake" } as never,
    });
    // 关键：请求层失败不放大预算重试（仍为 1 次），不吃分块/极简救援
    expect(calls).toBe(1);
    expect(outcome).toMatchObject({
      ok: false,
      reason: "摘要请求失败（请求层错误）",
      requestError: { stopReason: "error", errorMessage: "The operation was aborted." },
    });
    // 不能是空摘要 reason——否则调用方会误计入熔断
    expect((outcome as any).reason).not.toBe("模型返回了空摘要");
  });

  test("请求层 error 即使开 minimalFallback 也不做极简救援（白烧调用）", async () => {
    let calls = 0;
    const models = {
      completeSimple: async () => {
        calls += 1;
        return { content: [], stopReason: "error", errorMessage: "aborted", usage: undefined } as never;
      },
    } as never;
    const outcome = await summarizeHistory({
      messages: history,
      cut: 1,
      models,
      model: { name: "fake" } as never,
      minimalFallback: true,
    });
    expect(calls).toBe(1);
    expect((outcome as any).reason).toBe("摘要请求失败（请求层错误）");
  });

  test("重试一次仍为空：如实返回失败（调用方退回确定性裁剪）", async () => {
    const { models, model, calls } = fakeModels(["", ""]);
    const outcome = await summarizeHistory({ messages: history, cut: 1, models, model });
    expect(outcome).toMatchObject({ ok: false, reason: "模型返回了空摘要" });
    expect(calls).toHaveLength(2);
  });

  test("异常（超时 / 服务挂了）不重试：重发大概率还是失败，白拖一个超时周期", async () => {
    let calls = 0;
    const models = {
      completeSimple: async () => {
        calls += 1;
        throw new Error("boom");
      },
    } as never;
    const outcome = await summarizeHistory({
      messages: history,
      cut: 1,
      models,
      model: { name: "fake" } as never,
    });
    expect(outcome).toMatchObject({ ok: false, reason: "boom" });
    expect(calls).toBe(1);
  });

  test("两次整段都空且历史够大 → 分块摘要再合并，救回长任务的连续性", async () => {
    const bigHistory = [hugeUser("一"), hugeUser("二")];
    const { models, model, calls } = fakeModels([
      "",
      "", // 整段两次（16384 → 24576）都空：reasoning 烧穿
      "第一块摘要",
      "第二块摘要", // 分块：每块 4096
      "合并后的最终摘要", // 合并调用
    ]);
    const outcome = await summarizeHistory({
      messages: bigHistory,
      cut: 2,
      models,
      model,
      previousSummary: "之前的旧摘要",
      maxTokens: 16384,
    });
    expect(outcome).toMatchObject({ ok: true, summary: "合并后的最终摘要", coveredCount: 2 });
    expect(calls).toHaveLength(5);
    expect(calls[0]!.maxTokens).toBe(16384);
    expect(calls[1]!.maxTokens).toBe(24576);
    // 分块与合并都用小输出上限：不给 reasoning 爆发留地方
    for (const call of calls.slice(2)) expect(call.maxTokens).toBe(SUMMARY_CHUNK_MAX_TOKENS);
    // 已有摘要只进第一块；合并输入是两段分块摘要
    expect(calls[2]!.prompt).toContain("之前的旧摘要");
    expect(calls[3]!.prompt).not.toContain("之前的旧摘要");
    expect(calls[4]!.prompt).toContain("第一块摘要");
    expect(calls[4]!.prompt).toContain("第二块摘要");
  });

  test("分块也全空：如实返回失败（调用方退回确定性裁剪）", async () => {
    const bigHistory = [hugeUser("一"), hugeUser("二")];
    const { models, model, calls } = fakeModels(["", "", "", "", ""]);
    const outcome = await summarizeHistory({ messages: bigHistory, cut: 2, models, model });
    expect(outcome).toMatchObject({ ok: false, reason: "模型返回了空摘要" });
    expect(calls).toHaveLength(4); // 整段两次 + 两块；全空时不再调合并
  });

  test("历史太小（切不出两块）时不白花分块调用", async () => {
    const { models, model, calls } = fakeModels(["", ""]);
    const outcome = await summarizeHistory({ messages: history, cut: 4, models, model });
    expect(outcome).toMatchObject({ ok: false, reason: "模型返回了空摘要" });
    expect(calls).toHaveLength(2);
  });

  test("极简降级默认关：行为与以前完全一致（2 次调用后失败）", async () => {
    const { models, model, calls } = fakeModels(["", ""]);
    const outcome = await summarizeHistory({
      messages: history,
      cut: 4,
      models,
      model,
      minimalFallback: false,
    });
    expect(outcome).toMatchObject({ ok: false, reason: "模型返回了空摘要" });
    expect(calls).toHaveLength(2);
  });

  test("极简降级开启：整段全空后再用极简三段提示救回一次", async () => {
    const { models, model, calls } = fakeModels(["", "", "## 目标\n跑起来\n## 已完成\n装依赖"]);
    const outcome = await summarizeHistory({
      messages: history,
      cut: 4,
      models,
      model,
      minimalFallback: true,
    });
    expect(outcome.ok).toBe(true);
    expect(calls).toHaveLength(3);
    expect(calls[2]!.prompt).toContain("直接输出文字");
    expect(calls[2]!.prompt).toContain("## 下一步");
    expect(calls[2]!.maxTokens).toBe(SUMMARY_CHUNK_MAX_TOKENS);
  });
});

describe("P2 summarySignalOrFresh（治根：不复用已 aborted 的流 signal）", () => {
  test("未 aborted 的 signal 原样返回（保留用户取消能力）", () => {
    const c = new AbortController();
    expect(summarySignalOrFresh(c.signal)).toBe(c.signal);
  });

  test("已 aborted 的 signal 换成 undefined（摘要改用独立 timeout，请求才发得出去）", () => {
    const c = new AbortController();
    c.abort();
    expect(summarySignalOrFresh(c.signal)).toBeUndefined();
  });

  test("signal 缺省时返回 undefined", () => {
    expect(summarySignalOrFresh(undefined)).toBeUndefined();
  });
});

describe("buildMinimalSummaryPrompt", () => {
  test("只有三段、明确不要思考、历史作为数据夹在中间", () => {
    const prompt = buildMinimalSummaryPrompt("[User]: 修复白屏");
    expect(prompt).toContain("## 目标");
    expect(prompt).toContain("## 已完成");
    expect(prompt).toContain("## 下一步");
    expect(prompt).not.toContain("## 关键结论与决策");
    expect(prompt).toContain("不要思考过程");
    expect(prompt).toContain("修复白屏");
  });
});
