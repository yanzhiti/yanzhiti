import { describe, expect, test } from "bun:test";

import {
  classifyTurnOutcome,
  contextOverflowNotice,
  contextOverflowTokens,
  friendlyInferenceError,
  shouldNotifyRunFinished,
} from "./agent-outcome";

describe("shouldNotifyRunFinished（失败回合不许发「跑完了」）", () => {
  // 事故实证：conv25 的 max_s 硬顶与 conv26/27 的 error 终止，
  // 系统都发了 notification.run_finished，正文是截断半截话或兜底文案。根因：通知无条件发。
  test("error 终止：不得发 run_finished 文案", () => {
    expect(
      shouldNotifyRunFinished({ kind: "error", detail: "对话内容太长" }, false),
    ).toBe(false);
  });

  test("max_s 硬顶走 aborted：不得发 run_finished 文案", () => {
    expect(
      shouldNotifyRunFinished(
        { kind: "aborted", detail: "任务运行级工具调用已达上限 200/200" },
        false,
      ),
    ).toBe(false);
  });

  test("正常答完仍发 run_finished（不误伤成功路径）", () => {
    expect(shouldNotifyRunFinished({ kind: "ok" }, false)).toBe(true);
  });

  test("headless 自动化：失败也保留通知", () => {
    expect(shouldNotifyRunFinished({ kind: "error", detail: "x" }, true)).toBe(true);
  });
});

describe("classifyTurnOutcome", () => {
  test("正常答完：有正文就是 ok", () => {
    expect(
      classifyTurnOutcome({ hasText: true, reachedStepLimit: false, lastStopReason: "stop" }),
    ).toEqual({ kind: "ok" });
  });

  test("请求失败不抛异常，只能靠 errorMessage 认出来", () => {
    expect(
      classifyTurnOutcome({
        errorMessage: "fetch failed: ECONNRESET",
        lastStopReason: "error",
        hasText: false,
        reachedStepLimit: false,
      }),
    ).toEqual({ kind: "error", detail: "fetch failed: ECONNRESET" });
  });

  test("被中断（stopReason=aborted）判成 aborted，不是 error", () => {
    expect(
      classifyTurnOutcome({
        errorMessage: "This operation was aborted",
        lastStopReason: "aborted",
        hasText: true,
        reachedStepLimit: false,
      }).kind,
    ).toBe("aborted");
  });

  test("没有 stopReason 时按错误文本兜底识别中断", () => {
    expect(
      classifyTurnOutcome({
        errorMessage: "Request aborted by user",
        hasText: false,
        reachedStepLimit: false,
      }).kind,
    ).toBe("aborted");
  });

  test("没有任何输出也没报错：判定为空回答（界面必须解释一句）", () => {
    expect(
      classifyTurnOutcome({ hasText: false, reachedStepLimit: false, lastStopReason: "stop" }),
    ).toEqual({ kind: "empty" });
  });

  test("到达步数上限时不再重复提示空回答", () => {
    expect(
      classifyTurnOutcome({ hasText: false, reachedStepLimit: true, lastStopReason: "toolUse" }),
    ).toEqual({ kind: "ok" });
  });

  test("只有空白正文（换行 / 空格）也算空回答", () => {
    const hasText = " \n\n\n ".trim().length > 0;
    expect(
      classifyTurnOutcome({ hasText, reachedStepLimit: false, lastStopReason: "stop" }).kind,
    ).toBe("empty");
  });
});

describe("friendlyInferenceError", () => {
  test("llama.cpp 的 bad_alloc（用户实机现场）翻成内存不足 + 可操作建议", () => {
    const notice = friendlyInferenceError("got exception: bad allocation")!;
    expect(notice).toContain("内存不足");
    expect(notice).toContain("重启推理服务");
    // 不把 C++ 异常原文透传给用户
    expect(notice).not.toContain("bad allocation");
  });

  test("带 HTTP 状态前缀的错误原文也能识别", () => {
    const notice = friendlyInferenceError('500: {"error":{"message":"got exception: bad allocation"}}')!;
    expect(notice).toContain("内存不足");
  });

  test("std::bad_alloc 措辞与显存 OOM 措辞同样识别为内存类失败", () => {
    expect(friendlyInferenceError("std::bad_alloc")).toContain("内存不足");
    expect(friendlyInferenceError("CUDA out of memory")).toContain("显存");
    expect(friendlyInferenceError("Device memory allocation of size 8140000000 failed")).toContain(
      "显存",
    );
  });

  test("无关错误返回 null，不做任何改写", () => {
    expect(friendlyInferenceError("HTTP 401")).toBeNull();
    expect(friendlyInferenceError("Connection error.")).toBeNull();
    expect(friendlyInferenceError("")).toBeNull();
  });
});

describe("contextOverflowTokens", () => {
  test("llama.cpp 风格：从裸 JSON 里抠出 n_prompt_tokens / n_ctx", () => {
    const detail =
      '400: {"code":400,"message":"request (20786 tokens) exceeds the available context size ' +
      '(16384 tokens), try increasing it","type":"exceed_context_size_error",' +
      '"n_prompt_tokens":20786,"n_ctx":16384}';
    expect(contextOverflowTokens(detail)).toEqual({ prompt: 20786, window: 16384 });
  });

  test("vLLM / OpenAI 风格：从措辞里抠出两个数字", () => {
    const detail =
      "This model's maximum context length is 8192 tokens, however you requested 12000 tokens";
    expect(contextOverflowTokens(detail)).toEqual({ prompt: 12000, window: 8192 });
  });

  test("抠不到数字就返回 null，不编造", () => {
    expect(contextOverflowTokens("input length exceeds context length")).toBeNull();
    expect(contextOverflowTokens("")).toBeNull();
  });
});

describe("contextOverflowNotice", () => {
  test("抠得到数字：一句话交代差多少与怎么办", () => {
    const detail =
      '400: {"code":400,"message":"request (20786 tokens) exceeds the available context size ' +
      '(16384 tokens), try increasing it","n_prompt_tokens":20786,"n_ctx":16384}';
    const notice = contextOverflowNotice(detail);
    expect(notice).toContain("20786 > 16384");
    expect(notice).toContain("切换模型");
    expect(notice).toContain("新开会话");
    // 不把上游 JSON 原文透传给用户
    expect(notice).not.toContain("exceed_context_size_error");
  });

  test("抠不到数字：只给通用建议，不摆数字", () => {
    const notice = contextOverflowNotice("input length exceeds context length");
    expect(notice).toContain("超出模型上下文");
    expect(notice).toContain("切换模型");
    expect(notice).not.toContain("tokens");
    expect(notice).not.toContain("> ");
  });
});
