/**
 * 一轮 Agent 跑完之后，该给用户一个什么交代。
 *
 * pi-agent-core 的 StreamFn 契约写得很清楚：**失败不许抛异常** —— 模型请求出错、
 * 被中断，都会被编码成一条 stopReason = "error" | "aborted" 的助手消息，然后
 * `agent.prompt()` 照常 resolve（见 pi-agent-core `handleRunFailure`）。
 *
 * 换句话说：一次失败的请求，从调用方看和"模型答完了、只是什么都没说"长得一模一样。
 * 不主动认领这个状态，用户看到的就是「任务跑了一半 → 没有产出 → 也没有任何报错」。
 * 这里把这几种收尾状态判出来，交给 agent.ts 落成事件与可见提示。
 */
export type TurnOutcome =
  | { kind: "ok" }
  /** 既没有正文也没有工具调用就结束了：界面会是一个空白气泡，必须补一句说明。 */
  | { kind: "empty" }
  | { kind: "aborted"; detail: string }
  | { kind: "error"; detail: string };

/**
 * 从超窗错误文本里抠出「请求 tokens / 窗口 tokens」。
 *
 * llama.cpp 服务端的原生报错是裸 JSON（`n_prompt_tokens: 20786, n_ctx: 16384`），
 * vLLM / OpenAI 风格则是 "maximum context length ... tokens, however you
 * requested ... tokens"。数字能让用户直接判断差多少，抠不到就返回 null ——
 * 提示词里少摆数字，绝不编造。
 */
export function contextOverflowTokens(detail: string): { prompt: number; window: number } | null {
  const prompt =
    /n_prompt_tokens"?\s*[:=]\s*(\d+)/i.exec(detail)?.[1] ??
    /reques(?:t|ted)\s*\(?\s*(\d+)\s*tokens/i.exec(detail)?.[1];
  const window =
    /n_ctx"?\s*[:=]\s*(\d+)/i.exec(detail)?.[1] ??
    /(?:context size|context length)\s*(?:is)?\s*\(?(\d+)\s*tokens/i.exec(detail)?.[1];
  if (prompt && window) return { prompt: Number(prompt), window: Number(window) };
  return null;
}

/**
 * 超窗失败的收尾提示（对话气泡与输入框上方的错误横幅共用）。
 *
 * 为什么要有这条：自动压缩重试全部失败后，整轮以 error 收尾，若不做翻译，
 * 用户看到的就是上游 400 的裸 JSON（见 agent.ts 的 userFacingDetail 链）。
 * 一句话交代「差多少 + 怎么办」，不摆裸 JSON；原文仍完整落在
 * app.log（agent.turn.error）供排查。
 */
export function contextOverflowNotice(detail: string): string {
  const nums = contextOverflowTokens(detail);
  return (
    "当前任务超出模型上下文" +
    (nums ? `（${nums.prompt} > ${nums.window}）` : "") +
    "，请切换模型或新开会话后重试。"
  );
}

/**
 * 推理服务**运行期**内存类硬失败的人话翻译。
 *
 * 背景：llama.cpp server 捕获 C++ 异常后回包 `got exception: <原文>`；MSVC 构建下
 * `std::bad_alloc` 的 what() 就是 "bad allocation"。用户看到的就是一句裸英文
 * （实机现场：聊天回复中途 "⚠ got exception: bad allocation"）。启动期的显存 OOM
 * 已由 llama.ts 的 VRAM_OOM_RE + reduceArgsForVram 自动降参兜底，但运行中途的
 * 分配失败此前既不落日志也不翻译。
 *
 * 认领两类措辞（RAM 与显存分开给建议）：`bad allocation` / `std::bad_alloc` 是
 * 进程堆分配失败（RAM 侧）；`out of (device )memory` / `Device memory allocation`
 * 是 GPU 显存侧。其余错误返回 null，交回原有裸文本链路 —— 绝不把未认领的错误
 * 硬翻译成错误的方向（超窗 / 401 / 配额各有自己的处理链）。
 */
const MEMORY_FAILURE_RE =
  /(?:got exception:\s*)?(?:std::)?bad[_ ]alloc(?:ation)?|CUDA out of memory|out of device memory|Device memory allocation of size \d+ failed|hipErrorOutOfMemory/i;

export function friendlyInferenceError(detail: string): string | null {
  if (!MEMORY_FAILURE_RE.test(detail)) return null;
  const isVram = /CUDA out of memory|out of device memory|Device memory allocation|hipErrorOutOfMemory/i.test(
    detail,
  );
  return isVram
    ? "本地模型显存不足，本轮生成中断。可以：在「设置 → 本地模型」调低上下文长度或 GPU 层数、换更小的量化档，或重启推理服务后重试。"
    : "本地推理进程内存不足，本轮生成中断。可以：重启推理服务后重试；关闭其他占内存的程序；或在「设置 → 本地模型」调低上下文长度、换更小的量化档。";
}

export function classifyTurnOutcome(input: {
  /** `agent.state.errorMessage`：本轮失败 / 被中断时的错误文本。 */
  errorMessage?: string;
  /** 最后一条助手消息的 stopReason，用来区分"被中断"和"真出错"。 */
  lastStopReason?: string;
  /** 本轮累计的正文（思考内容不算）是否非空。 */
  hasText: boolean;
  /** 是否因为到达步数上限而停止 —— 那种情况 agent.ts 另有提示，不重复。 */
  reachedStepLimit: boolean;
}): TurnOutcome {
  const detail = input.errorMessage?.trim() ?? "";
  if (detail) {
    const aborted = input.lastStopReason === "aborted" || /abort/i.test(detail);
    return aborted ? { kind: "aborted", detail } : { kind: "error", detail };
  }
  if (input.hasText || input.reachedStepLimit) return { kind: "ok" };
  return { kind: "empty" };
}

/**
 * 交互式回合收尾该不该发「跑完了」通知。
 *
 * 失败回合（error / aborted）发「跑完了」是事故级误导：conv25 的 max_s 硬顶
 *（seq858 中断）与 conv26/27 的 error 终止，系统都发了「跑完了：…」，正文却是
 * 截断的半截话或「对话内容太长」兜底文案 —— 用户以为办成了，其实没办成。
 *
 * headless（自动化 / `yanzhiti agent run`）例外：无人值守、本来就没人在看，
 * 失败更需要通知人来处理，所以 automation 文案保持无条件发。
 */
export function shouldNotifyRunFinished(
  outcome: TurnOutcome,
  headless: boolean,
): boolean {
  if (headless) return true;
  return outcome.kind === "ok";
}
