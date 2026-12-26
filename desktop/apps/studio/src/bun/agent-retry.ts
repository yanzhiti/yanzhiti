/**
 * 一轮失败之后能不能自己缓过来（对齐 OMP 的 retry classifier / empty-stop-retry）。
 *
 * 为什么需要：pi-agent-core 的契约是「失败不抛异常」—— 请求出错会被编码成一条
 * `stopReason = "error"` 的助手消息，从外面看和「答完了、只是什么都没说」一模一样
 * （见 `agent-outcome.ts` 的说明）。那边负责把这类收尾判出来给用户看；这里再往前一步：
 * **能自愈的就别让用户重发一次**。
 *
 * 分两层，便宜的在前面：
 *
 * 1. **传输层**（内核白送）：`StreamOptions.maxRetries` 交给 pi-ai 的
 *    `retryProviderRequest` —— 408/409/429/5xx 与网络错误按指数退避重试，
 *    遵守服务端的 `retry-after`、带 75–100% 抖动。本地推理服务「模型还在加载」
 *    时返回的 503 正好落在这一层，用户几乎无感。
 * 2. **回合层**（本文件）：整轮以可重试的错误结束时，丢掉那条空壳助手消息、
 *    用 `agent.continue()` 拿着同一条上下文再发一次；以及「空回合」（既没有正文
 *    也没有工具调用）时注入一条 harness 提示，让它重新决定要不要干活。
 *
 * 判据来自 pi-ai 的 `isRetryableAssistantError`：它按几十条厂商错误文本分类
 * （瞬时 / 限流 / 网络 / 流中断），并排除部分配额与计费类错误 —— 但它的名单
 * 匹配不上智谱 BigModel 的措辞（`AccountQuotaExceeded` / "exceeded the monthly
 * usage quota"），所以这里在它之前先跑一层本地配额名单（见
 * `QUOTA_EXHAUSTED_ERROR_PATTERN`），配额耗尽直接 fail-fast 不烧重试预算。
 */
import { isRetryableAssistantError } from "@earendil-works/pi-ai";
import type { Agent, AgentMessage } from "@earendil-works/pi-agent-core";

/** 只看这几个字段，便于单测喂普通对象。 */
type RoughMessage = {
  role?: string;
  content?: unknown;
  stopReason?: string;
  errorMessage?: string;
};

/** 自动重试的次数上限（设置 `AGENT_RETRY_MAX`，0 = 关掉全部自愈）。 */
export const DEFAULT_RETRY_ATTEMPTS = 2;
/** 空回合最多提醒几次：本地小模型偶尔会把"我该说什么"也省掉，提醒一次多半能接着干。 */
export const MAX_EMPTY_TURN_NUDGES = 2;

/** 退避：800ms 起，翻倍，8s 封顶（与内核的传输层退避同一个量级）。 */
export function retryBackoffMs(attempt: number): number {
  const n = Math.max(1, Math.floor(attempt));
  return Math.min(8_000, 800 * 2 ** (n - 1));
}

/**
 * 配额 / 计费耗尽错误（确定性错误：重试多少次都是同一个 429）。
 *
 * 为什么不直接信任 pi-ai 的名单：它的不可重试名单匹配的是 "quota exceeded"
 * （quota 在前 exceeded 在后），而智谱 BigModel 的报错是
 * `429: {"code":"AccountQuotaExceeded","message":"You have exceeded the monthly
 * usage quota. It will reset at ..."}` —— 驼峰无空格的 code 匹配不上，
 * 语序是 "exceeded ... quota" 也匹配不上；但它的可重试名单里 "429" /
 * "TooManyRequests" / "rate.?limit" 全都命中。结果：配额耗尽被当成瞬时
 * 错误烧掉全部重试预算（每次重试还各打一次上游），用户点"继续"也立刻再断。
 * 这层本地名单在 `isRetryableTurnFailure` 里**先于** pi-ai 判定执行，fail-fast。
 */
const QUOTA_EXHAUSTED_ERROR_PATTERN =
  /accountquotaexceeded|usage\s+quota|quota.{0,24}(exceeded|exhausted|reached)|(?:exceeded|exhausted|reached).{0,24}quota|insufficient.?quota|out of budget|订阅.{0,8}(配额|额度).{0,8}(用完|超|耗尽)|配额.{0,8}(用完|耗尽)/i;

/** 配额 / 计费耗尽：重试没有意义，应提示用户升级套餐、等待重置或切换渠道。 */
export function isQuotaExhaustedFailure(message: RoughMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  if (message.stopReason !== "error") return false;
  return QUOTA_EXHAUSTED_ERROR_PATTERN.test(message.errorMessage ?? "");
}

/** 能不能重试：只有"错误形态 + 判据认为可恢复"才算，被中断的轮次永远不重试。 */
export function isRetryableTurnFailure(message: RoughMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  if (message.stopReason !== "error") return false;
  // 配额 / 计费耗尽是确定性错误，先于 pi-ai 判定（见 QUOTA_EXHAUSTED_ERROR_PATTERN）。
  if (isQuotaExhaustedFailure(message)) return false;
  return isRetryableAssistantError(message as never);
}

/**
 * 本地推理服务不可用（连接被拒 / fetch failed）。
 *
 * 典型成因：内存看门狗把模型卸了、服务崩溃、端口上的进程挂了。与一般瞬时错误
 * 的区别是 —— 单纯重发 HTTP 永远撞在同一个死端口上，必须先重载模型才有意义
 * （见 agent.ts 的 runTurnWithRecovery：识别到该类错误会先尝试 startServer 再重试）。
 * 故意不把 5xx / 429 算进来：那些是服务活着时的瞬时状态，重发就能好。
 */
const SERVER_UNAVAILABLE_PATTERN =
  /ECONNREFUSED|fetch failed|connect ECONNREFUSED|ECONNRESET|socket hang up|网络不可达|connection refused|connection error/i;

export function isServerUnavailableFailure(message: RoughMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  if (message.stopReason !== "error") return false;
  return SERVER_UNAVAILABLE_PATTERN.test(message.errorMessage ?? "");
}

/**
 * 意外中断：回合以 aborted 收尾，但**用户没有按停止**。
 *
 * 典型成因：内存看门狗在生成中途卸载 / 崩溃了正在服务的模型 → SSE 流突然断开 →
 * 内核把回合收成 stopReason="aborted"（2026-12-05 实机现场：空闲内存 0.8 GiB 触底，
 * llama.cpp OOM 死进程带走流，界面只落了一句裸「（已停止）」，自愈全程没触发 ——
 * 下面的两个判定都要求 stopReason="error"，aborted 被当成"用户主动停止"放行了）。
 *
 * 与被中断轮次「永远不重试」的老规则并不冲突：老规则保护的是**用户意图**
 * （按了停止就别再发请求）；这里 stopped()=false 已经证明没有用户意图，
 * 模型崩溃和连接被拒是同一类可恢复故障 —— 先重载模型再续跑。
 */
export function isUnexpectedAbortFailure(
  message: RoughMessage | undefined,
  stopped: boolean,
): boolean {
  if (!message || message.role !== "assistant" || stopped) return false;
  if (message.stopReason === "aborted") return true;
  // 内核的另一种编码：流被 abort 时若 signal.aborted=false（非用户停止的 abort），
  // handleRunFailure 走 **error** 分支，异常消息是字面 "aborted" —— 2026-12-05
  // 实机 dispatch_diag 取证：stopReason=error errMsg=aborted（守卫卸载模型 → 流断）。
  // 与连接被拒同一类可恢复故障（先重载模型再续跑），不能因为形态是 error 就放行裸停。
  return message.stopReason === "error" && /^aborted\b/i.test(message.errorMessage ?? "");
}

/**
 * 上下文超窗错误：服务端把请求整个拒掉（400），没有任何输出。
 *
 * pi-ai 的 `isRetryableAssistantError` **故意不**把它当瞬时错误 —— 原样重发只会
 * 再被拒一次；但那边的契约同时把处理责任交回调用方："Callers should first
 * handle context overflow separately"。超窗是唯一一种「重试前必须先改上下文」
 * 的错误：记下溢出压力让压缩预算收紧（见 agent-context.ts），压掉历史再发才有
 * 意义 —— 这也是 Claude Code 对 prompt-too-long 的处理方式。
 *
 * 措辞覆盖（不区分大小写）：OpenAI / vLLM「maximum context length」、
 * Anthropic「prompt is too long」、llama.cpp「exceeds the available context
 * size / n_ctx」、Ollama「input length exceeds context length」等。
 */
const CONTEXT_OVERFLOW_ERROR_PATTERN =
  /context (length|window|size)|maximum context|prompt (is )?too long|input length exceeds|exceeds? (the )?available context|n_ctx|超出(模型)?上下文|上下文.{0,8}(超限|超出|过长|已满)|超过.{0,8}上下文|token.{0,8}(超限|超出)|上下文长度.{0,8}(限制|上限)|任务.{0,8}超出/i;

export function isContextOverflowFailure(message: RoughMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  if (message.stopReason !== "error") return false;
  return CONTEXT_OVERFLOW_ERROR_PATTERN.test(message.errorMessage ?? "");
}

/**
 * 从超窗报错里解析服务端**真实**的上下文窗口。
 *
 * 网关/自定义模型 ID 的窗口常与应用假设不同（本地 32k、远端默认 256k，而网关
 * 实际只给 48k）。服务端报错时会把「请求 token > 窗口」一起带出来，例如：
 *   - 中文：`当前任务超出模型上下文（50528 > 49152）`
 *   - OpenAI：`This model's maximum context length is 16384 tokens. However, you requested 20000 tokens`
 *   - vLLM：`prompt is too long: 220000 tokens > 200000 maximum`
 *   - llama.cpp：`exceeds the available context size (n_ctx=8192)`
 *
 * 取「>」或 n_ctx 后面那个较大的数（窗口），而不是请求 token 数。返回 null 表示
 * 没解析出可信窗口 —— 调用方保留原设置，不擅自改。
 */
export function parseOverflowWindow(errorMessage: string | undefined): number | null {
  if (!errorMessage) return null;
  const sane = (n: number): number | null =>
    Number.isFinite(n) && n >= 1024 && n <= 100_000_000 ? n : null;
  // 有序优先级：先认最明确的，命中即返回。绝不取「所有数字的最大值」——
  // 中文报错「上下文（50528 > 49152）」里 50528 是请求量，取最大就错了。
  // 1) 「A > B」/「A 超出 B」/「A exceeds B」—— B（右侧）是窗口。
  const cmp = errorMessage.match(/(\d[\d,]*)\s*(?:>|＞|exceeds?|超过|超出)\s*(\d[\d,]*)/i);
  if (cmp?.[2]) {
    const v = sane(Number(cmp[2].replace(/,/g, "")));
    if (v) return v;
  }
  // 2) 明确的窗口声明。
  for (const re of [
    /n_ctx\s*=\s*(\d+)/i,
    /(?:maximum|max)\s+context\s+(?:length|size|window)\s+is\s*(\d+)/i,
    /(\d[\d,]*)\s+(?:token\s+)?maximum/i,
  ]) {
    const m = errorMessage.match(re);
    if (m?.[1]) {
      const v = sane(Number(m[1].replace(/,/g, "")));
      if (v) return v;
    }
  }
  return null;
}

/**
 * 从超窗报错里解析服务端**真实**的请求 token 数（prompt 实际占用）。
 *
 * 与 `parseOverflowWindow`（取窗口/上限）互补：这里取的是「这次请求有多大」。
 * 本地估算（token-estimate.ts：英文 1 token/4 字符、CJK 1 字/token、且不含
 * system 提示与工具定义）对源码密集文本会系统性低估 ~2 倍。超窗报错是唯一
 * 能拿到服务端真实占用的地方（`requests are never truncated`，错误里带数），
 * 把它当实测写回 `rememberPromptTokens`，下一次压缩的 scale 校准才有证据 ——
 * 否则超窗响应没有 usage，实测永远为 0，scale 恒 1，压缩按低估的估算算预算，
 * 压完照样超窗，形成死锁。
 *
 * 覆盖格式：
 *   - llama.cpp：`prompt (33822 tokens) leaves no room ... (32768)` → 33822
 *   - 中文：`当前任务超出模型上下文（50528 > 49152）` → 50528（左值 = 请求量）
 *   - vLLM：`prompt is too long: 220000 tokens > 200000 maximum` → 220000
 *   - OpenAI：`requested 20000 tokens ... maximum context length is 16384` → 20000
 *
 * 取「请求量」而不是窗口：中文与 vLLM 格式都带「A > B」，A 才是请求量。
 * 返回 null 表示没解析出可信值 —— 调用方保留现有实测，不覆盖。
 */
export function parseOverflowRequestTokens(errorMessage: string | undefined): number | null {
  if (!errorMessage) return null;
  const sane = (raw: string | undefined): number | null => {
    if (!raw) return null;
    const n = Number(raw.replace(/,/g, ""));
    return Number.isFinite(n) && n >= 1 && n <= 100_000_000 ? n : null;
  };
  // 1) llama.cpp / vLLM / OpenAI 兼容：prompt (N tokens) / request (N tokens) /
  //    requested N tokens / input N tokens。
  //    必须带 token(s) 字样，避免把窗口数误当请求量。
  //    llama.cpp 新版超窗报错形如：
  //    {"code":400,"message":"request (16533 tokens) exceeds the available context size (16384 tokens)"}
  //    漏掉 `request` 会让实测校准永远拿不到值，scale 恒 2.5、窗口被人为砍掉 2/3。
  const withWord = errorMessage.match(
    /(?:prompt|request|requested|input)\D{0,24}?(\d[\d,]*)\s*tokens?/i,
  );
  if (withWord?.[1]) {
    const v = sane(withWord[1]);
    if (v) return v;
  }
  // 2) 中文「A > B」/ vLLM「A tokens > B maximum」—— 左值 A 是请求量。
  //    兼容 `16533 tokens) exceeds ... (16384 tokens)` 这种带括号后缀的写法。
  const cmp = errorMessage.match(
    /(\d[\d,]*)\s*(?:tokens?\s*\)?\s*)?(?:>|＞|exceeds?|超过|超出)\s*(\d[\d,]*)/i,
  );
  if (cmp?.[1]) {
    const v = sane(cmp[1]);
    if (v) return v;
  }
  return null;
}

/**
 * 超窗的死局判定：服务端报出的真实窗口小到「压缩救不回来」时，第一次超窗就放弃，
 * 不再白跑 MAX_OVERFLOW_RETRIES 轮。
 *
 * 两种死局形态（实测 2026-12-24：应用按 32768 记账、服务器实际 n_ctx=1024，
 * 11597 tokens 的请求原样重发 7 次全部同样 400）：
 * 1. 窗口低于绝对下限 2048（应用的 CTX_SIZE_MIN —— 正常配置不可能小于它，
 *    只会来自服务器命令行被注入了极小 --ctx-size 或网关配置错误）；
 * 2. 窗口装不下系统提示本身 —— 工具全裁掉、历史压到零也无济于事。
 *
 * 返回 false 表示还有救（窗口 ≥ 2048 且装得下系统提示），走正常的压缩收紧重试。
 */
export function overflowWindowHopeless(input: {
  parsedWindow: number | null;
  systemPromptTokens: number;
}): boolean {
  const w = input.parsedWindow;
  if (!w || !Number.isFinite(w) || w <= 0) return false;
  if (w < 2048) return true;
  return w <= Math.max(0, Math.floor(input.systemPromptTokens));
}

/**
 * 重试预算决策：超窗与瞬时错误**各自独立计数**，互不消耗对方的额度。
 *
 * 为什么独立：超窗是确定性错误，每次重试前 `transformContext` 都在收紧压缩预算
 * （pressure = pressureDecay ** overflow），是有意义的工作；而瞬时错误（503/网络
 * 中断）靠退避重试。若共用同一个 retryLimit，连续超窗 retryLimit 次之后 attempt
 * 就已到顶，紧接着一次 503 会因 `attempt >= retryLimit` 直接放弃整轮——超窗白压了。
 *
 * 返回：
 * - `"retry"`：继续循环，`overflowRetries` / `attempt` 为更新后的计数；
 * - `"give_up"`：预算耗尽或用户已停止，整轮放弃（调用方负责落"已用尽"日志）；
 * - `"stop"`：不可重试的失败（如配额/计费错误），正常停止。
 */
export function decideRetryBudget(opts: {
  overflowHit: boolean;
  overflowRetries: number;
  maxOverflowRetries: number;
  attempt: number;
  retryLimit: number;
  retryable: boolean;
  stopped: boolean;
  /** 服务端报出的真实窗口已小到压缩救不回来（overflowWindowHopeless）——第一次就放弃。 */
  hopelessOverflow?: boolean;
}): { action: "retry" | "give_up" | "stop"; overflowRetries: number; attempt: number } {
  if (opts.overflowHit) {
    if (
      opts.overflowRetries >= opts.maxOverflowRetries ||
      opts.hopelessOverflow ||
      opts.stopped
    ) {
      return { action: "give_up", overflowRetries: opts.overflowRetries, attempt: opts.attempt };
    }
    // 超窗只消耗自己的预算，不动 attempt——瞬时错误的重试额度保持完整。
    return { action: "retry", overflowRetries: opts.overflowRetries + 1, attempt: opts.attempt };
  }
  if (opts.attempt >= opts.retryLimit || opts.stopped) {
    return { action: "give_up", overflowRetries: opts.overflowRetries, attempt: opts.attempt };
  }
  if (!opts.retryable)
    return { action: "stop", overflowRetries: opts.overflowRetries, attempt: opts.attempt };
  return { action: "retry", overflowRetries: opts.overflowRetries, attempt: opts.attempt + 1 };
}

/**
 * 空回合：助手消息既没有正文，也没有工具调用就结束了。
 *
 * 出错 / 被中断的轮次不算空回合（那是另一条路径，见 `isRetryableTurnFailure`），
 * 也不该被当成"它说完了"—— 界面上就是一个空白气泡。
 */
export function isEmptyAssistantTurn(message: RoughMessage | undefined): boolean {
  if (!message || message.role !== "assistant") return false;
  const stop = message.stopReason;
  if (stop === "error" || stop === "aborted") return false;
  const content = Array.isArray(message.content) ? message.content : [];
  return !content.some((block) => {
    const part = block as { type?: string; text?: string };
    if (part?.type === "toolCall") return true;
    if (part?.type === "text") return typeof part.text === "string" && part.text.trim().length > 0;
    return false;
  });
}

/** 消息数组里最后一条助手消息（没有则 undefined）。 */
export function lastAssistantMessage<T extends RoughMessage>(messages: T[]): T | undefined {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    const message = messages[index];
    if (message?.role === "assistant") return message;
  }
  return undefined;
}

/**
 * 重试前把末尾那条失败的空壳助手消息摘掉。
 *
 * 必须摘：`agent.continue()` 要求最后一条是 user / toolResult（内核会直接抛
 * "Cannot continue from message role: assistant"），而且线上协议里带着一条
 * 空助手消息重发也没有意义 —— 模型会把它当成"我说过话"。
 *
 * 保守起见只在末尾连续出现时摘，且只摘 error / aborted 形态的：正常答完的
 * 助手消息永远不动（那可能是这一轮的结论）。
 */
export function dropTrailingFailures<T extends RoughMessage>(messages: T[]): T[] {
  let end = messages.length;
  while (end > 0) {
    const message = messages[end - 1];
    if (!message || message.role !== "assistant") break;
    if (message.stopReason !== "error" && message.stopReason !== "aborted") break;
    end -= 1;
  }
  return end === messages.length ? messages : messages.slice(0, end);
}

/** 失败原因（给轨迹与日志看的一行，太长截断）。 */
export function failureReasonOf(message: RoughMessage | undefined, max = 300): string {
  const raw = message?.errorMessage?.trim();
  if (!raw) return "未给出原因";
  return raw.length > max ? `${raw.slice(0, max)}…` : raw;
}

/** 轨迹里那条"自动重试"的说明（用户滚回去要看得懂它为什么又发了一次）。 */
export function retryNoticeText(opts: { attempt: number; max: number; reason: string }): string {
  return (
    `第 ${opts.attempt}/${opts.max} 次自动重试：上一轮请求失败（${opts.reason}）。` +
    "这是瞬时错误，已按同一段上下文重新发起；如果反复出现，请在控制台确认推理服务是否正常。"
  );
}

/** 空回合提醒的那条消息（标明是 harness 消息，见 `emptyTurnNudgeText`）。 */
export function nudgeMessage(attempt: number): AgentMessage {
  return {
    role: "user",
    content: [{ type: "text" as const, text: emptyTurnNudgeText(attempt) }],
    timestamp: Date.now(),
  } as AgentMessage;
}

/**
 * 空回合自愈（对齐 OMP 的 empty-stop-retry）：
 * 助手既没给正文、也没调工具就停下来时，注入一条 harness 提醒让它重新决定，
 * 而不是直接把这轮交出去（界面上那会是一个空白气泡）。
 *
 * 用内核的 followUp 队列实现，**没有另起一轮**：`finishTurn` 里对空回合不返回
 * decision（保持默认调度）并在队列里放一条消息，循环会在"本来要停"的那一刻把它
 * 取出来接着跑 —— 提醒只活在这次运行里，不会在会话里多出一条用户消息，也不会
 * 再走一遍落库。
 *
 * 步数到顶时返回 `{ action: "end" }`：立即结束运行、连队列都不再排空（pi 1.x 用
 * `finishTurn` 取代了旧的 `shouldStopAfterTurn` 布尔钩子，end 分支语义更明确）。
 *
 * 提醒次数受自愈预算约束（`AGENT_RETRY_MAX`）：模型要是一路空到底，提醒几次就放手，
 * 免得把窗口和推理时间浪费在"求它说话"上。
 *
 * 这条实现依赖的内核契约（`agent-retry.loop.test.ts` 用假模型流钉住了）：
 * `finishTurn` 不返回 decision 时，内层循环结束前会 drain followUp 队列，
 * 队列非空就继续下一轮。
 */
export function attachTurnRecovery(
  agent: Agent,
  opts: {
    steps: () => number;
    maxSteps: number;
    budget: number;
    onNudge: (attempt: number) => void;
  },
): void {
  let nudges = 0;
  const prev = agent.finishTurn;
  agent.finishTurn = async (turn) => {
    if (prev) {
      const result = await prev(turn);
      if (result) return result;
    }
    if (opts.steps() >= opts.maxSteps) return { action: "end" };
    if (nudges >= opts.budget) return;
    if (!isEmptyAssistantTurn(turn.message as never)) return;
    nudges += 1;
    opts.onNudge(nudges);
    agent.followUp(nudgeMessage(nudges));
  };
}

/**
 * 空回合的提醒文案。
 *
 * 明确标注是**harness 消息**而不是用户发言 —— 否则模型容易把它当成新需求去理解，
 * 或者在正文里回答"好的我继续"然后又不干活（OMP 的 empty-stop-retry 同样标注）。
 */
export function emptyTurnNudgeText(attempt: number): string {
  const lines = [
    "（系统消息，不是用户发言）你上一回合既没有给出正文，也没有调用任何工具就结束了，用户那边看到的是一个空白气泡。",
  ];
  if (attempt <= 1) {
    lines.push(
      "现在重新决定一次：任务还没做完就先做一个**实际动作**（读文件 / 搜代码 / 跑命令），不要只在脑子里想；",
      "任务已经做完就直接把结论写出来（做了什么、结果如何、还剩什么没做）。",
      "本轮请把输出预算留给正文/工具调用：不要长时间思考，**直接给出简短结论或直接调工具**，不要只输出隐藏的思考过程。",
      "不要复述这条消息，也不要回复「好的」这类空话。",
    );
  } else {
    lines.push(
      "这是最后一次提醒：要么现在调一个工具，要么用一两句话把结论说清楚（哪怕只是「这一步做不了，因为…」）。",
      "跳过冗长思考，直接用一两句话给出正文或调一个工具；空着结束会被判定为失败。",
      "如果确实无事可做，就直接说明原因。",
    );
  }
  return lines.join("\n");
}
