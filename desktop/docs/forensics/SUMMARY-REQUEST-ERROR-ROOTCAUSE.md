# 摘要请求 `stopReason:error` / 0 token 根因取证

- 取证时间：2026-12-10 09:38（本机时间）
- 对象：YANZHITIDESK10 上下文压缩链路的摘要（summary）请求
- 渠道 / 日志：`dev` 渠道 `C:\Users\Admin\AppData\Local\com.xze.yanzhitidesk\dev\logs\app.log`（当日 09:12 仍在写，活跃渠道）
- 开工状态：HEAD `ffd0796`；工作区有非本轮改动（`README.md`、`agent-handoff.*` 等），本轮全程只读、未改动源码、未 commit、未写用户 db
- 性质：**只读取证 + 结论落盘**，不含代码修改

---

## 0. 一句话结论

摘要请求**根本没发到模型**：pi-ai 在 `setup()` 阶段（鉴权/provider/signal 解析）就抛了异常，被包装成一个 `stopReason:"error"`、`content:[]`、usage 全 0、`errorMessage` 带真实原因的**假 reply**（耗时 1–3ms）。项目摘要代码只看"正文是否为空"，把这个假 reply 误判成"模型返回了空摘要"，再按 1.5× 放大预算重试、计入熔断、退回裸裁剪。

所以"弱模型不会写摘要"是**错误归因**——真相是"摘要请求在发出前就 error 了"。

---

## 1. 决定性证据（日志原文，随结论存档）

### 1.1 `summary_empty_raw`：请求层 error、0 token、1ms 内完成

dev app.log，conversationId=34，2026-12-10 09:00:06 附近，连续两轮压缩：

```
ts 1796864406269 seq 74 agent.compact.summary_empty_raw
  message: 摘要空正文原始响应：stop=error，content 0 字 / thinking 0 字，refusal=false toolCall=false，请求 maxTokens=18022，usage in/out/reasoning=0/0/0
  detail: {"attempt":0,"maxTokens":18022,"stopReason":"error","contentChars":0,"reasoningChars":0,"hasRefusal":false,"hasToolCall":false,"inputTokens":0,"outputTokens":0,"reasoningTokens":0}

ts 1796864406269 seq 75 agent.compact.summary_retry
  detail.reason: "模型返回了空摘要"  factor 1.5×

ts 1796864406270 seq 76 agent.compact.summary_empty_raw
  detail: {"attempt":1,"maxTokens":27033,"stopReason":"error", ... "inputTokens":0,"outputTokens":0,"reasoningTokens":0}

ts 1796864406270 seq 77 agent.compact.summary_retry

ts 1796864406271 seq 78 agent.compact.summary_failed
  detail.reason: "模型返回了空摘要"（连续失败 1 次）

ts 1796864406272 seq 79 compaction.fallback
  被压缩历史兜底写入 .loomy/compaction/conv34-1.md（0 条工具结果，4 条消息）

ts 1796864406274 seq 80 agent.compact.trim
  确定性裁剪：省略 13 条（10985 → 7154 tokens，预算 6863）
```

另外两组同形态（ts 1796826347978/979、1796861880680）共 18 条 `summary_empty_raw`，**全部**是 `stopReason:"error"`、content/thinking 0 字、usage 全 0，无一条例外。

### 1.2 `summary_failed` 的 `durationMs` 坐实"1–3ms 就失败"

```
ts 1796826347980 seq 83 agent.compact.summary_failed
  detail: {"conversationId":34,"failCount":1,"reason":"模型返回了空摘要","rawSummary":"","isProbe":false,"durationMs":3}

ts 1796826376086 seq 99 agent.compact.summary_failed
  detail: {...,"failCount":2,"reason":"模型返回了空摘要","rawSummary":"","durationMs":2}
```

- 两次重试分别在同一毫秒（6269 / 6270）内 error，`durationMs` 仅 2–3ms。
- `rawSummary:""`、`reason:"模型返回了空摘要"` 就是那句**误判归类**的落库证据。
- 本地 35B 模型哪怕只输出 1 个 token 也不可能 2ms 完成 → 只能是请求在发出前就失败。

### 1.3 同刻主对话正常（排除 model / auth / 服务整体故障）

seq 56–73（同一会话、error 前后几秒）全是 `web_search` / `web_fetch` 的正常 `doom_loop.step` 与 `tool_output.spilled`，即同一个 `bundle.model` / `bundle.models` 的主对话请求正常执行。→ 若 model 不是 chat model、provider 未配置，主对话会一起 error，不会只有摘要请求 error。差异必定在**摘要调用特有的参数/路径**上。

### 1.4 旁证：系统里反复出现 "The operation was aborted."

```
ts 1796863147123 seq 402 agent.turn.dispatch_diag
  回合请求返回：hasAttempted=true stopReason=error errMsg=The operation was aborted. {"conversationId":34,"stopped":false}
```
conv42/43/44/34 多次出现同一句。`The operation was aborted.` 是 Windows `.NET`/AbortSignal 的标准文案，说明 abort 信号在这套链路里被频繁触发——与"摘要 signal 已 aborted"的推断方向一致（但见 §4 的诚实边界）。

---

## 2. 完整因果链（源码级，逐环附文件:行号 + 原文）

### 第 1 环：pi-ai `completeSimple` = `streamSimple().result()`，异常不抛、转成假 reply

`node_modules/.bun/@earendil-works+pi-ai@1.3.0+.../pi-ai/dist/models.js:463-465`
```js
async completeSimple(model, context, options) {
    return this.streamSimple(model, context, options).result();
}
```

`dist/api/lazy.js:36-44`（`streamSimple` 走 `lazyStream`）:
```js
export function lazyStream(model, setup) {
    const startedAt = Date.now();
    const outer = new AssistantMessageEventStream();
    setup()
        .then((inner) => forwardStream(outer, inner))
        .catch((error) => {
            const message = createSetupErrorMessage(model, error, startedAt);
            outer.push({ type: "error", reason: "error", error: message });
            outer.end(message);
        });
    return outer;
}
```

`dist/api/lazy.js:2-20`——**`stopReason:"error"` / 0 token / `errorMessage` 的产出点**:
```js
function createSetupErrorMessage(model, error, timestamp) {
    return {
        role: "assistant",
        content: [],                         // ← content 0 字
        ...
        usage: { input: 0, output: 0, ..., totalTokens: 0, cost: {...total:0} }, // ← usage 全 0
        stopReason: "error",                  // ← stop=error
        errorMessage: error instanceof Error ? error.message : String(error), // ← 真实原因只在这里
        timestamp,
    };
}
```

`setup()` 定义（`models.js:446-450` `streamSimple`）：
```js
return lazyStream(model, async () => {
    const provider = this.requireChatProvider(model);              // ① 可能抛：非 chat model / 未知 provider
    const { requestModel, requestOptions } = await this.applyAuth(model, options); // ② 可能抛：provider 未配置
    return provider.streamSimple(requestModel, transcript, requestOptions);       // ③ 可能抛：signal 已 aborted 等
});
```
- `requireChatProvider` → `assertChatModel`（`dist/utils/model-operations.js:10`）抛 "is not a chat model"，或 `requireProvider`（`models.js:414`）抛 "Unknown provider"
- `applyAuth`（`models.js:422-440`）→ `getAuth` 返回空时抛 `ModelsError("auth", "Provider is not configured: ...")`
- `provider.streamSimple`（`dist/api/openai-completions.js:476`）→ `signal.aborted` 时抛 `Error("Request was aborted")`

`AssistantMessageEventStream.result()`（`dist/utils/event-stream.js:78`）返回 `finalResultPromise`——`createSetupErrorMessage` 的那个假 reply 被 **`end(message)` 当作正常结果返回**，`completeSimple` 不抛异常。这正是"请求层 error 被当成一次正常空返回"的机制根源。

### 第 2 环：摘要代码只读正文，丢掉 `errorMessage`，误判为"模型返回空摘要"

`apps/studio/src/bun/agent-summary.ts:537-573` `completeSummaryCall`:
```ts
const reply = await models.completeSimple(
    model,
    { systemPrompt: SUMMARY_SYSTEM_PROMPT, messages: [{ role:"user", content:[{type:"text",text:prompt}], timestamp: Date.now() }] },
    { maxTokens, maxRetries: 0, signal },
);
recordTokenUsage({ channel: "agent", model: model.name, usage: reply.usage });
if (usageOut) usageOut.usage = reply.usage;
if (rawOut) {
    rawOut.stopReason = (reply as { stopReason?: string }).stopReason;
    rawOut.content   = (reply as { content?: unknown }).content;
    rawOut.usage     = reply.usage;
}
return textOfAssistant(reply.content).trim();   // ← content=[] → 空串 → 上层判"空摘要"
```
- **侧带字段只有 `stopReason / content / usage`，没有 `errorMessage`** → 假 reply 里唯一的真实错误原因被丢弃。
- `textOfAssistant([])` = 空串，于是"error 假 reply"和"模型真吐空正文"在这一层**不可区分**。

`agent-summary.ts:449-472`（判定与重试）:
```ts
summary = await completeSummaryCall(..., attemptTokens, signal, usageOut, rawOut);
if (summary) break;
logEvent(buildEmptySummaryRawLog({ attempt, maxTokens: attemptTokens,
    stopReason: rawOut.stopReason, ..., usage: rawOut.usage }));   // stop=error 被记录，但无 errorMessage
const exhausted = isReasoningExhausted(usageOut.usage, attemptTokens);
const factor = exhausted ? 2 : 1.5;                                // usage 全 0 → exhausted=false → 1.5×
...
```
`agent-summary.ts:518-521`（最终失败返回）:
```ts
if (!summary)
    return { ok: false, reason: "模型返回了空摘要", rawSummary: String(summary ?? "").slice(...) };
```
→ 这就是日志里 `reason:"模型返回了空摘要"`、`rawSummary:""` 的来源。

`agent-summary.ts:421`（`summarizeHistory` 入口）:
```ts
const signal = input.signal ? AbortSignal.any([input.signal, timeout]) : timeout;
```
→ 摘要把调用方 signal 与一个超时 signal 合并；`input.signal` 若已 aborted，`AbortSignal.any` 立即 aborted → setup 阶段 `provider.streamSimple` 抛 "Request was aborted"。

### 第 3 环：signal 的来源与调用时机

`apps/studio/src/bun/agent.ts:3894-3899` `makeContextTransform(host, conversationId, bundle)` 返回 `(messages, signal) => ...`，摘要在 `:4186-4196` 调用：
```ts
const outcome = await summarizeHistory({
    messages: current, from: covered, cut,
    models: bundle.models, model: bundle.model,
    ...
    signal,                                    // ← 直接透传 transformContext 收到的 signal
    maxTokens: Math.min(16384, Math.max(512, Math.floor(contextWindow * compactionStrategy.summaryRatio))),
    reasoningReserve: Number(getSetting("AGENT_SUMMARY_REASONING_RESERVE")),
});
```
`agent.ts:5061` `transformContext: async (messages, sig) => {` → `:5235` `makeContextTransform(session, conversationId, {...})(workingMessages, sig)`。

`node_modules/.../pi-agent-core@1.3.0/.../dist/agent-loop.js:262-265`:
```js
if (config.transformContext) {
    messages = await config.transformContext(messages, signal);   // ← signal 是本轮 stream 的 signal
}
```
`transformContext` 发生在 `streamAssistantResponse` 内、**用同一轮 signal**、且在下一次真正发请求之前。该 signal 若在压缩调用时已被 abort（轮次切换 / 流已关闭 / 超时），摘要 setup 就会立即抛错。

### 第 4 环：误判的下游后果

`summary_failed` 累积 → 熔断（阈值 3）→ `agent.compact.summary_circuit_open` → 之后压缩只走确定性裁剪（seq 80 `compact.trim` 省略 13 条），配合 BM25/语义预筛（seq 72/73 等）与复核守卫（`guard_recovered`）。表现为"压缩很慢、上下文越压越乱、任务老断"。

---

## 3. 与既有结论的关系（纠正）

- **推翻"弱模型把输出预算烧在 reasoning 上导致空摘要"在此场景的适用性**：本次 `reasoningTokens=0`、`thinkingChars=0`、`usage` 全 0，根本没有任何模型推理发生。技能里 glm-5.3-flash 的"reasoning 8192/8187 烧光预算"是另一种机制，不适用于这条 `stopReason:error` 路径。
- **坐实上一轮的"归类错误"判断**：上一轮推断"摘要请求发出前就 error、被笼统归类成空摘要"——本轮用 `stopReason:error`+`inputTokens:0`+`durationMs:2-3`+`createSetupErrorMessage` 源码把它从推断升级为**确定性取证**。
- **回答原始三问的落点**：问题 3"能不能像 Codex 一样生成交接摘要、抛弃旧上下文"——项目摘要模式（`AGENT_COMPACT_MODE=summary` / `summary-strict`）本来就开着，卡点不在"想不想做"，而在**摘要请求在 setup 阶段就 error，从未在这台机器上真正跑通过**；必须先修好这个请求 bug，才谈得上"纯摘要 + 抛弃旧上下文"能否成立。

---

## 4. 诚实边界（拿不到证据的地方不编造）

1. **`errorMessage` 原文未能取得**：`createSetupErrorMessage` 把真实错误写进 `reply.errorMessage`，但项目日志函数 `buildEmptySummaryRawLog`（`agent-summary.ts:45-82`）只记 `stopReason/content/usage`，`summary_failed` 也不带该字段；全库 grep 无 `errorMessage` / `ModelsError` / `Provider is not configured` 落盘。因此**无法从现有日志 100% 判定 setup 抛的是哪一种**：
   - **高置信推断**：`signal` 已 aborted（`provider.streamSimple` 抛 "Request was aborted"）。依据：① 同一 model 主对话正常，排除 `assertChatModel`/`applyAuth`；② 两次重试在同一毫秒 error、usage 全 0，符合 abort 立即抛；③ 系统多处 `errMsg=The operation was aborted.`。
   - **不能完全排除**：lazy provider 模块加载失败、或偶发 provider 配置错误（这类也会走同一 `createSetupErrorMessage` 分支）。要彻底坐实，需在 `buildEmptySummaryRawLog` / `summary_failed` 的 detail 增记 `reply.errorMessage` 后复现一次（**本次不改代码**）。
2. **`bun_stream_bug_ignored`（Controller is already closed）与 signal abort 的因果关系未坐实**：二者在时间上紧邻压缩，但技能既有结论把它记为 Bun 1.4.0 RPC 层误报、设计内忽略；本轮只记为旁证，不作为根因。
3. **未做端到端修复验证**：本轮纯诊断，不改代码、不重启服务、不动会话。任何"修法有效"的说法都需改后真机复现才算数。

---

## 5. 修复方向（仅方向，不动手，等拍板）

按"最小改动、先可观测后改判定"排序，供决策：

- **P0 可观测性（先做，几行）**：`buildEmptySummaryRawLog` 和 `summary_failed` 的 detail 增记 `reply.errorMessage`（以及 signal 是否 `aborted`）。这样下次能一眼区分"aborted / provider 未配置 / 非 chat model / lazy 加载失败"，不再靠推断。
- **P1 判定修正**：摘要在 `completeSummaryCall` 拿到 reply 后，先看 `stopReason`：
  - `stopReason === "error"` → 记为**请求层失败**（携带 `errorMessage`），**不计入"模型空摘要"、不触发 1.5× 预算放大**（放大预算对请求层 error 无效、纯浪费）；
  - 区分"aborted"与"provider/auth 错误"，前者可考虑用**不受本轮 turn signal 影响的独立 signal** 重试一次（压缩发生在轮次边界，复用 turn signal 本身可疑），后者直接告警配置问题。
- **P2 signal 生命周期**：核查 `transformContext` 收到的 turn signal 在压缩调用时为何已 aborted（流关闭 / 轮次切换 / 超时），评估给摘要调用传一个独立、干净、只受总超时约束的 signal。
- **P3 再谈 Codex 式纯摘要**：上述请求 bug 修好后，才具备讨论"summary-strict 纯摘要 + 抛弃旧上下文"的前提；弱模型能否产出合格摘要仍需修好后实测，不能预设。

---

## 6. 证据清单位置

- 日志：`C:\Users\Admin\AppData\Local\com.xze.yanzhitidesk\dev\logs\app.log`（seq 74/76/78/79/80/83/99、seq 56–73、seq 402；含上面逐字引用的 message/detail）
- 源码：`agent-summary.ts`（45-82 / 380-573 / 537-573）、`agent.ts`（3894-3899 / 4186-4196 / 5061 / 5235）、`agent-loop.js`（262-265）、pi-ai `models.js`（463-465 / 414-440）、`lazy.js`（2-20 / 36-44）、`event-stream.js`（78）、`model-operations.js`（10）、`openai-completions.js`（476）
- 本轮未改动这些源码；结论与证据一并存此文档，供独立复核。
