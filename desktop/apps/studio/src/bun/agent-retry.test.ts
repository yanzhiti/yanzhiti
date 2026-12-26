import { describe, expect, test } from "bun:test";

import {
  decideRetryBudget,
  dropTrailingFailures,
  emptyTurnNudgeText,
  failureReasonOf,
  isContextOverflowFailure,
  isEmptyAssistantTurn,
  isQuotaExhaustedFailure,
  isRetryableTurnFailure,
  isServerUnavailableFailure,
  isUnexpectedAbortFailure,
  lastAssistantMessage,
  parseOverflowRequestTokens,
  parseOverflowWindow,
  retryBackoffMs,
  retryNoticeText,
} from "./agent-retry";

const assistant = (input: {
  stopReason?: string;
  text?: string;
  tool?: boolean;
  error?: string;
}) => ({
  role: "assistant",
  stopReason: input.stopReason,
  errorMessage: input.error,
  content: [
    ...(input.text === undefined ? [] : [{ type: "text", text: input.text }]),
    ...(input.tool ? [{ type: "toolCall", id: "c1", name: "read_file", arguments: {} }] : []),
  ],
});

describe("isRetryableTurnFailure", () => {
  test("瞬时错误（503 / 网络中断 / 超时）算可重试", () => {
    for (const error of [
      "503 Service Unavailable",
      "fetch failed",
      "socket hang up",
      "request timed out",
    ]) {
      expect(isRetryableTurnFailure(assistant({ stopReason: "error", error: error }))).toBe(true);
    }
  });

  test("配额 / 计费类错误不重试：再试多少次都一样，属于该换模型", () => {
    expect(
      isRetryableTurnFailure(
        assistant({ stopReason: "error", error: "insufficient_quota: out of budget" }),
      ),
    ).toBe(false);
  });

  test("智谱 BigModel 的配额措辞不重试（pi-ai 名单匹配不上，本地名单兜底）", () => {
    // 线上真实报错原文（app.log 11-05 / 11-07 / 11-11）：pi-ai 的不可重试名单只有
    // "quota exceeded"（quota 在前），匹配不上 "AccountQuotaExceeded"（驼峰无空格）
    // 和 "exceeded the ... usage quota"（语序相反）；而它的可重试名单里 "429" /
    // "TooManyRequests" 全命中 → 配额耗尽被当瞬时错误烧光重试预算。本地名单必须兜住。
    for (const error of [
      '429: {"code":"AccountQuotaExceeded","message":"You have exceeded the monthly usage quota. It will reset at 2026-11-12 23:59:59 +0800 CST.","type":"TooManyRequests"}',
      '429: {"code":"AccountQuotaExceeded","message":"You have exceeded the weekly usage quota. It will reset at 2026-11-09 00:00:00 +0800 CST.","type":"TooManyRequests"}',
      "AccountQuotaExceeded",
    ]) {
      expect(isQuotaExhaustedFailure(assistant({ stopReason: "error", error }))).toBe(true);
      expect(isRetryableTurnFailure(assistant({ stopReason: "error", error }))).toBe(false);
    }
  });

  test("限流（ServerOverloaded / 429 无配额语义）仍然可重试", () => {
    // 关键回归：配额名单不能误伤真正的瞬时限流 —— 那类等一会儿重试是能过的。
    for (const error of [
      '429: {"code":"ServerOverloaded","message":"The service is currently unable to handle additional requests due to server overload.","type":"TooManyRequests"}',
      "429 Too Many Requests",
    ]) {
      expect(isQuotaExhaustedFailure(assistant({ stopReason: "error", error }))).toBe(false);
      expect(isRetryableTurnFailure(assistant({ stopReason: "error", error }))).toBe(true);
    }
  });

  test("isQuotaExhaustedFailure 的形态判定与非配额文本", () => {
    expect(isQuotaExhaustedFailure(assistant({ stopReason: "stop", text: "quota exceeded" }))).toBe(
      false,
    );
    expect(isQuotaExhaustedFailure(assistant({ stopReason: "error" }))).toBe(false);
    expect(isQuotaExhaustedFailure(undefined)).toBe(false);
    expect(isQuotaExhaustedFailure(assistant({ stopReason: "error", error: "fetch failed" }))).toBe(
      false,
    );
  });

  test("正常答完、被中断、没有消息都不算可重试", () => {
    expect(isRetryableTurnFailure(assistant({ stopReason: "stop", text: "done" }))).toBe(false);
    expect(isRetryableTurnFailure(assistant({ stopReason: "aborted", error: "aborted" }))).toBe(
      false,
    );
    expect(isRetryableTurnFailure(assistant({ stopReason: "error" }))).toBe(false);
    expect(isRetryableTurnFailure(undefined)).toBe(false);
    expect(isRetryableTurnFailure({ role: "user" })).toBe(false);
  });
});

describe("isContextOverflowFailure", () => {
  test("各家的超窗措辞都认（OpenAI / vLLM / Anthropic / llama.cpp / Ollama）", () => {
    for (const error of [
      "This model's maximum context length is 16384 tokens. However, you requested 20000 tokens",
      "prompt is too long: 220000 tokens > 200000 maximum",
      "the request exceeds the available context size (n_ctx=8192)",
      "prompt too long: input length exceeds context length by 1337 tokens",
      "Context window exceeded",
      "input length exceeds context length",
    ]) {
      expect(isContextOverflowFailure(assistant({ stopReason: "error", error }))).toBe(true);
    }
  });

  test("中文超窗措辞也认（云网关常见：当前任务超出模型上下文 / 上下文超限）", () => {
    for (const error of [
      "当前任务超出模型上下文（50528 > 49152），请切换模型或新开会话后重试。",
      "上下文超出限制，请缩短输入",
      "超过模型上下文长度上限",
      "请求 token 超超出上下文窗口",
    ]) {
      expect(isContextOverflowFailure(assistant({ stopReason: "error", error }))).toBe(true);
    }
  });

  test("瞬时 / 限流 / 传输类错误不是超窗（那类走普通重试路径）", () => {
    for (const error of [
      "503 Service Unavailable",
      "429 Too Many Requests",
      "fetch failed",
      "exceeded request buffer limit while retrying upstream",
    ]) {
      expect(isContextOverflowFailure(assistant({ stopReason: "error", error }))).toBe(false);
    }
  });

  test("配额类措辞里带 token / limit 的不算超窗", () => {
    expect(
      isContextOverflowFailure(
        assistant({ stopReason: "error", error: "insufficient_quota: token budget exceeded" }),
      ),
    ).toBe(false);
  });

  test("非 error 收尾 / 没有错误文本 / 非助手消息都不算", () => {
    expect(isContextOverflowFailure(assistant({ stopReason: "stop", text: "done" }))).toBe(false);
    expect(isContextOverflowFailure(assistant({ stopReason: "error" }))).toBe(false);
    expect(isContextOverflowFailure(undefined)).toBe(false);
    expect(isContextOverflowFailure({ role: "user" })).toBe(false);
  });
});

describe("parseOverflowWindow（从报错解析服务端真实窗口）", () => {
  test("中文「A > B」取右侧窗口值", () => {
    expect(parseOverflowWindow("当前任务超出模型上下文（50528 > 49152），请切换模型后重试")).toBe(
      49152,
    );
    expect(parseOverflowWindow("上下文超限 70000＞65536")).toBe(65536);
  });

  test("英文各家措辞", () => {
    expect(
      parseOverflowWindow(
        "This model's maximum context length is 16384 tokens. However, you requested 20000 tokens",
      ),
    ).toBe(16384);
    expect(parseOverflowWindow("prompt is too long: 220000 tokens > 200000 maximum")).toBe(200000);
    expect(parseOverflowWindow("the request exceeds the available context size (n_ctx=8192)")).toBe(
      8192,
    );
  });

  test("带千分位的数字", () => {
    expect(parseOverflowWindow("context length exceeded: 1,300,000 > 1,048,576")).toBe(1048576);
  });

  test("没有可信窗口时返回 null（不擅自改设置）", () => {
    expect(parseOverflowWindow(undefined)).toBeNull();
    expect(parseOverflowWindow("503 Service Unavailable")).toBeNull();
    expect(parseOverflowWindow("context window exceeded")).toBeNull();
    expect(parseOverflowWindow("prompt too long")).toBeNull();
  });
});

describe("parseOverflowRequestTokens（从报错解析服务端真实请求量，激活 scale 校准）", () => {
  test("llama.cpp 的 prompt (N tokens) 取 N，不是括号里的窗口", () => {
    expect(
      parseOverflowRequestTokens(
        '400: {"type":"invalid_request_error","message":"request exceeds the context window: prompt (33822 tokens) leaves no room to answer in the context (32768); requests are never truncated"}',
      ),
    ).toBe(33822);
  });

  test("中文「A > B」取左侧请求量 A", () => {
    expect(parseOverflowRequestTokens("当前任务超出模型上下文（50528 > 49152）")).toBe(50528);
  });

  test("llama.cpp 新版 request (N tokens) exceeds ... (window tokens) 取 N（462 回归）", () => {
    const msg =
      '400: {"code":400,"message":"request (16533 tokens) exceeds the available context size (16384 tokens), try increasing it","type":"exceed_context_size_error","n_prompt_tokens":16533,"n_ctx":16384}';
    expect(parseOverflowRequestTokens(msg)).toBe(16533);
  });

  test("vLLM / OpenAI 各家措辞", () => {
    expect(parseOverflowRequestTokens("prompt is too long: 220000 tokens > 200000 maximum")).toBe(
      220000,
    );
    expect(
      parseOverflowRequestTokens(
        "This model's maximum context length is 16384 tokens. However, you requested 20000 tokens",
      ),
    ).toBe(20000);
  });

  test("带千分位 / 无法解析时返回 null", () => {
    expect(parseOverflowRequestTokens("prompt (1,300,000 tokens) exceeds 1,048,576")).toBe(
      1300000,
    );
    expect(parseOverflowRequestTokens(undefined)).toBeNull();
    expect(parseOverflowRequestTokens("503 Service Unavailable")).toBeNull();
    expect(parseOverflowRequestTokens("prompt too long")).toBeNull();
  });
});

describe("isEmptyAssistantTurn", () => {
  test("没正文也没工具调用 = 空回合", () => {
    expect(isEmptyAssistantTurn(assistant({ stopReason: "stop" }))).toBe(true);
    expect(isEmptyAssistantTurn(assistant({ stopReason: "stop", text: "   " }))).toBe(true);
  });

  test("有正文或工具调用就不是空回合", () => {
    expect(isEmptyAssistantTurn(assistant({ stopReason: "stop", text: "好" }))).toBe(false);
    expect(isEmptyAssistantTurn(assistant({ stopReason: "toolUse", tool: true }))).toBe(false);
  });

  test("出错 / 被中断另有路径，不算空回合（否则会同时触发两条自愈）", () => {
    expect(isEmptyAssistantTurn(assistant({ stopReason: "error", error: "503" }))).toBe(false);
    expect(isEmptyAssistantTurn(assistant({ stopReason: "aborted", error: "aborted" }))).toBe(
      false,
    );
  });
});

describe("dropTrailingFailures", () => {
  test("摘掉末尾的失败空壳，continue() 才不会因为最后一条是 assistant 而抛", () => {
    const messages = [
      { role: "user", content: "做点事" },
      assistant({ stopReason: "error", error: "503" }),
    ];
    expect(dropTrailingFailures(messages)).toHaveLength(1);
  });

  test("正常答完的助手消息永远不动（那可能是这一轮的结论）", () => {
    const messages = [{ role: "user" }, assistant({ stopReason: "stop", text: "好了" })];
    expect(dropTrailingFailures(messages)).toHaveLength(2);
  });

  test("连续多条失败一起摘掉；中间夹着工具结果就停下", () => {
    const consecutive = [
      { role: "user" },
      assistant({ stopReason: "error", error: "503" }),
      assistant({ stopReason: "aborted" }),
    ];
    expect(dropTrailingFailures(consecutive)).toHaveLength(1);

    const withTool = [
      { role: "user" },
      { role: "toolResult", toolCallId: "c1" },
      assistant({ stopReason: "error", error: "503" }),
    ];
    const kept = dropTrailingFailures(withTool);
    expect(kept).toHaveLength(2);
    expect(kept[kept.length - 1]!.role).toBe("toolResult");
  });

  test("没有可摘的就原样返回（不产生无谓的数组拷贝）", () => {
    const messages = [{ role: "user" }, assistant({ stopReason: "stop", text: "x" })];
    expect(dropTrailingFailures(messages)).toBe(messages);
  });
});

describe("lastAssistantMessage / failureReasonOf", () => {
  test("从后往前找助手消息", () => {
    const messages: { role?: string; stopReason?: string }[] = [
      { role: "user" },
      assistant({ stopReason: "stop" }),
    ];
    expect(lastAssistantMessage(messages)?.stopReason).toBe("stop");
    expect(lastAssistantMessage([{ role: "user" }])).toBeUndefined();
  });

  test("原因缺省时说明「未给出原因」，过长则截断", () => {
    expect(failureReasonOf(assistant({ stopReason: "error" }))).toBe("未给出原因");
    expect(failureReasonOf(assistant({ stopReason: "error", error: "x".repeat(500) })).length).toBe(
      301,
    );
  });
});

describe("退避与文案", () => {
  test("800ms 起翻倍，8s 封顶", () => {
    expect(retryBackoffMs(1)).toBe(800);
    expect(retryBackoffMs(2)).toBe(1600);
    expect(retryBackoffMs(3)).toBe(3200);
    expect(retryBackoffMs(4)).toBe(6400);
    expect(retryBackoffMs(5)).toBe(8000);
    expect(retryBackoffMs(99)).toBe(8000);
  });

  test("轨迹文案带次数与原因，空回合提醒标明是系统消息", () => {
    const notice = retryNoticeText({ attempt: 2, max: 3, reason: "503" });
    expect(notice).toContain("2/3");
    expect(notice).toContain("503");
    expect(emptyTurnNudgeText(1)).toContain("系统消息");
    expect(emptyTurnNudgeText(2)).toContain("最后一次");
    // 提醒是给模型看的，不能反过来变成"再问用户一次"。
    expect(emptyTurnNudgeText(2)).not.toContain("ask_user");
  });
});

describe("decideRetryBudget（超窗与瞬时错误预算独立）", () => {
  // 模拟 runTurnWithRecovery 循环的决策序列：每次拿 decideRetryBudget 的返回值
  // 更新计数，和 agent.ts 里的真实用法一致。
  type BudgetState = {
    action: "retry" | "give_up" | "stop";
    overflowRetries: number;
    attempt: number;
  };
  const step = (
    state: { overflowRetries: number; attempt: number },
    input: {
      overflowHit: boolean;
      retryable?: boolean;
      stopped?: boolean;
    },
    retryLimit = 2,
    maxOverflow = 6,
  ): BudgetState => {
    const d = decideRetryBudget({
      overflowHit: input.overflowHit,
      overflowRetries: state.overflowRetries,
      maxOverflowRetries: maxOverflow,
      attempt: state.attempt,
      retryLimit,
      retryable: input.retryable ?? true,
      stopped: input.stopped ?? false,
    });
    return { action: d.action, overflowRetries: d.overflowRetries, attempt: d.attempt };
  };
  /** 初始状态（action 占位——循环里第一次决策之前没有"上一次动作"）。 */
  const init = (): BudgetState => ({ action: "retry", overflowRetries: 0, attempt: 0 });

  test("回归：连续超窗 2 次后遇到 503，503 仍有完整的重试额度", () => {
    // Bug：旧实现在超窗分支里 attempt += 1，导致连续超窗 retryLimit 次之后，
    // 紧接着的一次 503 因 attempt >= retryLimit 直接 give_up——超窗白压了。
    let s = init();

    // 超窗第 1 次：重试，attempt 不动
    s = step(s, { overflowHit: true });
    expect(s.action).toBe("retry");
    expect(s.overflowRetries).toBe(1);
    expect(s.attempt).toBe(0);

    // 超窗第 2 次（旧 retryLimit=2 在这里就会放弃）：仍重试，attempt 仍是 0
    s = step(s, { overflowHit: true });
    expect(s.action).toBe("retry");
    expect(s.overflowRetries).toBe(2);
    expect(s.attempt).toBe(0);

    // 503 瞬时错误：修复前这里直接 give_up（bug），修复后仍可重试
    s = step(s, { overflowHit: false, retryable: true });
    expect(s.action).toBe("retry");
    expect(s.attempt).toBe(1);
    expect(s.overflowRetries).toBe(2);

    // 503 第二次：retryLimit=2 还允许再试一次
    s = step(s, { overflowHit: false, retryable: true });
    expect(s.action).toBe("retry");
    expect(s.attempt).toBe(2);

    // 503 第三次：瞬时错误自己的预算这才耗尽
    s = step(s, { overflowHit: false, retryable: true });
    expect(s.action).toBe("give_up");
  });

  test("超窗耗尽自己的预算（与 retryLimit 无关）：连续超窗 6 次后才放弃", () => {
    let s = init();
    for (let i = 0; i < 6; i++) {
      s = step(s, { overflowHit: true });
      expect(s.action).toBe("retry");
    }
    expect(s.overflowRetries).toBe(6);
    // 第 7 次：超窗预算（maxOverflow=6）耗尽
    s = step(s, { overflowHit: true });
    expect(s.action).toBe("give_up");
    // 全程没消耗瞬时错误额度
    expect(s.attempt).toBe(0);
  });

  test("不可重试的失败（配额/计费）正常停止，不算放弃", () => {
    const s = step({ overflowRetries: 0, attempt: 0 }, { overflowHit: false, retryable: false });
    expect(s.action).toBe("stop");
  });

  test("用户停止：无论哪种失败都 give_up", () => {
    expect(
      step({ overflowRetries: 0, attempt: 0 }, { overflowHit: true, stopped: true }).action,
    ).toBe("give_up");
    expect(
      step({ overflowRetries: 0, attempt: 0 }, { overflowHit: false, stopped: true }).action,
    ).toBe("give_up");
  });

  test("瞬时错误重试不消耗超窗预算", () => {
    let s = init();
    s = step(s, { overflowHit: false, retryable: true });
    s = step(s, { overflowHit: false, retryable: true });
    // 两次 503 重试后超窗预算仍是 0
    expect(s.overflowRetries).toBe(0);
    expect(s.attempt).toBe(2);
    // 瞬时预算耗尽
    expect(step(s, { overflowHit: false, retryable: true }).action).toBe("give_up");
    // 但超窗预算还是满的，遇到超窗仍可重试
    expect(step(s, { overflowHit: true }).action).toBe("retry");
  });
});

describe("isServerUnavailableFailure", () => {
  test("连接类错误判定为服务不可用（需要先重载模型，而非重发 HTTP）", () => {
    for (const msg of [
      "fetch failed",
      "connect ECONNREFUSED 127.0.0.1:19780",
      "ECONNRESET",
      "socket hang up",
      // pi-ai 对网络错误的通用包装文案（2026-12-05 实机：llama-server 被卸载后
      // 请求失败收成 "Connection error."，旧名单匹配不上 → recovery 被跳过，
      // 两次重试全撞死端口）
      "Connection error.",
    ]) {
      expect(isServerUnavailableFailure(assistant({ stopReason: "error", error: msg }))).toBe(true);
    }
  });

  test("一般瞬时错误（5xx / 限流）不算服务不可用 —— 重发就能好", () => {
    for (const msg of ["503 Service Unavailable", "429 Too Many Requests", "rate limit exceeded"]) {
      expect(isServerUnavailableFailure(assistant({ stopReason: "error", error: msg }))).toBe(false);
    }
  });

  test("非 error 形态 / 非助手消息一律 false", () => {
    expect(isServerUnavailableFailure(assistant({ stopReason: "stop", error: "fetch failed" }))).toBe(false);
    expect(isServerUnavailableFailure(undefined)).toBe(false);
    expect(isServerUnavailableFailure({ role: "user", stopReason: "error", errorMessage: "fetch failed" })).toBe(false);
  });
});
describe("isUnexpectedAbortFailure（意外中断：内存看门狗卸载模型 → 流断 → aborted）", () => {
  test("aborted 且用户没按停止 = 意外中断，应触发自愈", () => {
    expect(isUnexpectedAbortFailure(assistant({ stopReason: "aborted" }), false)).toBe(true);
    expect(isUnexpectedAbortFailure(assistant({ stopReason: "aborted", error: "" }), false)).toBe(
      true,
    );
  });

  test("用户按了停止的 aborted = 尊重用户意图，不重试", () => {
    expect(isUnexpectedAbortFailure(assistant({ stopReason: "aborted" }), true)).toBe(false);
  });

  test("error 形态 + errorMessage=aborted（内核对非用户 abort 的编码）也算意外中断", () => {
    // 2026-12-05 dispatch_diag 取证：stopReason=error errMsg=aborted（守卫卸载 → 流断），
    // 旧判定只认 stopReason=aborted，这种形态漏成裸「已停止」。
    expect(
      isUnexpectedAbortFailure(assistant({ stopReason: "error", error: "aborted" }), false),
    ).toBe(true);
    expect(
      isUnexpectedAbortFailure(assistant({ stopReason: "error", error: "Aborted by signal" }), false),
    ).toBe(true);
    // 用户按了停止的同样不重试
    expect(
      isUnexpectedAbortFailure(assistant({ stopReason: "error", error: "aborted" }), true),
    ).toBe(false);
    // 普通连接错误不是 abort（走 isServerUnavailableFailure 路径）
    expect(
      isUnexpectedAbortFailure(assistant({ stopReason: "error", error: "Connection error." }), false),
    ).toBe(false);
  });

  test("error / stop / 非助手消息不算意外中断（各自走原路径）", () => {
    expect(isUnexpectedAbortFailure(assistant({ stopReason: "error", error: "fetch failed" }), false)).toBe(false);
    expect(isUnexpectedAbortFailure(assistant({ stopReason: "stop", text: "答完了" }), false)).toBe(false);
    expect(isUnexpectedAbortFailure(undefined, false)).toBe(false);
    expect(isUnexpectedAbortFailure({ role: "user", stopReason: "aborted" }, false)).toBe(false);
  });
});

describe("意外中断的自愈决策（与 agent.ts runTurnWithRecovery 用法一致）", () => {
  // 复刻循环体里的真实组合：retryable = isRetryableTurnFailure(failed) || unexpectedAbort
  const decideWith = (msg: { role?: string; stopReason?: string }, stopped: boolean) =>
    decideRetryBudget({
      overflowHit: false,
      overflowRetries: 0,
      maxOverflowRetries: 6,
      attempt: 0,
      retryLimit: 2,
      retryable:
        isRetryableTurnFailure(msg as never) || isUnexpectedAbortFailure(msg as never, stopped),
      stopped,
    });

  test("2026-12-05 实机事故场景：模型被卸载 → aborted，自动重载后续跑（不再裸「已停止」）", () => {
    const failed = assistant({ stopReason: "aborted" });
    const decision = decideWith(failed, false);
    expect(decision.action).toBe("retry");
    expect(decision.attempt).toBe(1);
  });

  test("用户按停止的 aborted 仍然放弃（老规则保护用户意图）", () => {
    const failed = assistant({ stopReason: "aborted" });
    expect(decideWith(failed, true).action).toBe("give_up");
  });

  test("aborted 的重试消耗瞬时错误预算，预算耗尽后放弃", () => {
    const failed = assistant({ stopReason: "aborted" });
    let state = { attempt: 0, overflowRetries: 0 };
    const step = (stopped: boolean) =>
      decideRetryBudget({
        overflowHit: false,
        overflowRetries: state.overflowRetries,
        maxOverflowRetries: 6,
        attempt: state.attempt,
        retryLimit: 2,
        retryable: isRetryableTurnFailure(failed as never) || isUnexpectedAbortFailure(failed, stopped),
        stopped,
      });
    let d = step(false);
    expect(d.action).toBe("retry");
    state.attempt = d.attempt;
    d = step(false);
    expect(d.action).toBe("retry");
    state.attempt = d.attempt;
    expect(step(false).action).toBe("give_up"); // attempt=2 >= retryLimit=2
  });
});
