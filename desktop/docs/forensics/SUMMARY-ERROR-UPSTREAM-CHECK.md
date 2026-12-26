# 摘要 stopReason:error —— 上游 pi 源码查证与解决方案

- 查证时间：2026-12-10 09:50（本机时间）
- 对象：pi-ai / pi-agent-core 上游开源仓库，核实"setup 抛异常被包装成 stopReason:error 假 reply"是否已修复
- 上游仓库：https://github.com/earendil-works/pi （`@earendil-works/pi-ai`、`@earendil-works/pi-agent-core` 的发布源）
- 本地版本：`@earendil-works/pi-ai@1.3.0` + `pi-agent-core@1.3.0`（8ab9cdd3230a41d7）
- 上游取证方式：`git clone --depth 1` 到 `.tmp/pi-upstream`（临时目录，非交付物），逐字对比源码
- 性质：只读取证 + 方案落盘

---

## 0. 一句话结论

**上游没修，也不会修——这不是 pi 的 bug，是它的有意设计。** `createSetupErrorMessage()` 在最新版与本地 1.3.0 **一字不差**：setup 抛异常时故意产出 `stopReason:error` + 空 content + 0 usage 的假 reply，当正常结果返回（让推理永不以异常形式冒出）。所以**升级 pi 包解决不了**，误判的修复点在**调用方（YANZHITI 自己的 agent-summary.ts）**和**触发 setup 抛异常的 root（signal 生命周期）**。

---

## 1. 上游查证证据（逐字对比）

### 1.1 仓库与版本
- npm registry `@earendil-works/pi-ai` repository → `github.com/earendil-works/pi`
- 本地锁 `1.3.0`；上游 main 分支 `packages/ai/package.json` 最新版 `1.3.x`（近 2 个月仍在发布，22 个版本）

### 1.2 createSetupErrorMessage 逐字对比（本地 1.3.0 dist vs 上游 main src）
两边完全一致（核心字段）：
```js
function createSetupErrorMessage(model, error, timestamp) {
  return {
    role: "assistant", content: [], api: model.api, provider: model.provider, model: model.id,
    usage: { input:0, output:0, cacheRead:0, cacheWrite:0, totalTokens:0, cost:{...} },
    stopReason: "error",
    errorMessage: error instanceof Error ? error.message : String(error),
    timestamp,
  };
}
```
- `stopReason:"error"`、`content:[]`、usage 全 0、`errorMessage` 带真实错误 —— **四项逐字一致，行为无变化**。
- lazyStream 的 `.catch()` → `createSetupErrorMessage()` → `outer.end(message)`（当正常结果返回）—— **未变**。

### 1.3 谁在误判
- `summary_empty_raw` / `summary_failed` / `reason:"模型返回了空摘要"` 这些字符串在**上游仓库 grep 不到**，是 YANZHITI 项目自己加的诊断（`apps/studio/src/bun/agent-summary.ts`）。
- 即：pi 提供假 reply（设计如此），YANZHITI 调用方只看 content 空不空 → 误判成模型空摘要。上游没有、也不会替 YANZHITI 修这个误判。

---

## 2. 为什么上游不改（判断依据）

`createSetupErrorMessage` 的设计意图是**让任何推理故障都不以 JS 异常形式冲出 stream**（否则整个 agent loop 会被一个网络抖动带崩）。代价是错误信息藏在 `errorMessage` 字段里，调用方必须主动读 `stopReason`/`errorMessage` 才能识别。这是 SDK 层的通用契约，不是缺陷——所以近 2 个月多个版本都没动它。

---

## 3. 解决方案（按优先级，均在本地调用方/root，不依赖上游）

### P0 —— 诊断可见性：日志补记 `errorMessage` + `stopReason`
- 改动点：`agent-summary.ts` 的 `buildEmptySummaryRawLog()` / `completeSummaryCall()`，把 `reply.errorMessage` 和 `reply.stopReason` 记进 `summary_empty_raw` detail。
- 收益：下次能一眼看出 setup 抛的是哪一种（aborted / provider 未配 / model 非法），不用再靠 timing 反证。
- 风险：无（纯日志）。这是后续所有修复的前提，先做。**状态：已实施并验证，见第 6 节。**

### P1 —— 判定正确性：按 stopReason 区分"请求层失败"与"模型空摘要"
- 改动点：`completeSummaryCall` 判定处：`if (reply.stopReason === "error")` → 归类为 `request_error`（带 errorMessage），**不放大预算重试、不计入"模型返回了空摘要"熔断**。
- 收益：省掉对请求层 error 完全无效的 1.5× 放大重试（当前每次压缩白等 2 次 1ms 失败）；熔断不再误伤。
- 风险：低。需补单测：stopReason=error 不放大预算、不进空摘要熔断。

### P2 —— 治根：查 signal 生命周期（高置信推断：transformContext 的 signal 已 aborted）
- 证据：主对话同 model 正常跑工具；两次摘要重试同毫秒 error；全库多处 `errMsg="The operation was aborted."`。
- 改动点：`transformContext` 摘要调用**不要用已 aborted 的 sig**，改为独立 `AbortSignal.timeout()`（不带 input.signal），或确认 pi-agent-core 传入 signal 的时机。
- 收益：从根上让摘要请求真正发出去 → 摘要链路可用 → 才能谈 Codex 式纯摘要。
- 风险：中（涉及 signal 语义），P0 落地拿到 errorMessage 原文后再定具体改法。

### P3 —— 目标态（可选）：切 Codex 式纯摘要
- 项目已支持 `summary` / `summary-strict` 模式。P2 修好后才谈得上；先实测弱模型能否产出合格摘要，不预设。

---

## 4. 已知限制（诚实边界）
- 上游 `createSetupErrorMessage` 逐字一致只证明**机制未变**；不能据此断言上游没有任何相关 issue/PR（GitHub issue 搜索未命中明确条目）。
- setup 抛异常的**确切类型**仍未坐实（errorMessage 没被记进任何日志），P0 落地后复现一次才能 100% 定性。当前 signal-aborted 是高置信推断，非铁证。

---

## 5. 建议动作
先做 P0（纯日志、零风险）→ 复现拿 errorMessage 原文 → 再定 P1/P2 具体改法。

---

## 6. P0 实施记录（2026-12-10 09:50 后）

用户拍板「按建议继续」→ 落地 P0（纯日志补记 errorMessage，零风险）。

### 6.1 改动文件（2 个，均只加日志字段，不改判定/重试/熔断）
- `apps/studio/src/bun/agent-summary.ts`：
  - `buildEmptySummaryRawLog()` 入参新增 `errorMessage?: string`；message 末尾追加 `errorMsg=<原文>`；detail 新增 `errorMessage` 字段。
  - `rawOut`（调用方 + `completeSummaryCall` 形参）新增 `errorMessage?: string` 侧带字段；回填处读 `(reply as {errorMessage?:string}).errorMessage`。
- `apps/studio/src/bun/agent-summary-empty-raw.test.ts`：新增 1 条用例，mock `stop=error / 0 token / errorMessage="The operation was aborted."`，断言如实落进 message 与 detail。

### 6.2 验证结果（实测输出）
- `bun test --cwd apps/studio src/bun/agent-summary-empty-raw.test.ts`：**4 pass / 0 fail**（含新增 P0 用例）。
- `bun test --cwd apps/studio src/bun/agent-summary.test.ts src/bun/agent-compaction-fallback.test.ts`：**34 pass / 0 fail**。
- `bun run --cwd apps/studio typecheck`（tsc --noEmit）：**EXIT=0**。
- 护栏：HEAD 仍 `ffd0796`，未被平行会话移动；改动前目标文件 git status 干净；diff 仅日志字段追加，无逻辑变更。

### 6.3 预期收益 / 下一步
- 下一次真实压缩若再触发 `summary_empty_raw`，日志 detail 将直接给出 `errorMessage` 原文 → 可 100% 定性 setup 抛的是 aborted / provider 未配 / model 非法中的哪一种，不必再靠 timing 反证。
- **P0 已验证完成，停车等拍板**：是否复现一次拿 errorMessage 原文 → 再定 P1（按 stopReason 区分请求层失败、不放大预算/不计熔断）与 P2（signal 生命周期治根）。

### 6.4 已知限制
- P0 只在下次真实触发时产生新日志；当前 app.log 里的历史 `summary_empty_raw` 因当时代码没记 errorMessage，仍无法回溯原文。


---

## 7. A 方案复现取证（2026-12-10 09:53，拿 errorMessage 原文）

用户拍板 A（复现取证）→ 用**真实 pi-ai**（项目同源 `createModels()` + `setProvider(createProvider({...}))` + `openAICompletionsApi()`，非 mock）跑对照实验，脚本 `apps/studio/.tmp/repro-summary-error.ts`（临时，不进交付、不 commit）。

### 7.1 复现原始输出（逐字）
```
{"label":"1-pre-aborted","ms":"2.4","stopReason":"error","errorMessage":"The operation was aborted.","contentLen":0,"usageTotal":0}
{"label":"2-unreachable-endpoint","ms":"98.4","stopReason":"error","errorMessage":"undefined is not an object (evaluating 'baseUrl.includes')","contentLen":0,"usageTotal":0}
```

### 7.2 与 app.log 历史特征对照
| 特征 | app.log 的 18 条 summary_empty_raw | 复现实验1（pre-aborted） | 是否吻合 |
|---|---|---|---|
| stopReason | error | error | ✅ |
| errorMessage（原文） | 当时未记录（P0 前） | **"The operation was aborted."** | 本次首次拿到 |
| 耗时 | 1–3ms（summary_failed durationMs=3/2） | 2.4ms | ✅ |
| content | 0 字 | contentLen=0 | ✅ |
| usage | in/out/reasoning 全 0 | usageTotal=0 | ✅ |

### 7.3 结论（100% 定性）
- 摘要请求 setup 阶段 signal 已 aborted → pi-ai `createSetupErrorMessage` 产出假 reply → `errorMessage` 原文 = **"The operation was aborted."**（Windows/AbortSignal 标准文案）。
- 实验2（非 aborted 故障）耗时 98.4ms、errorMessage 完全不同 → 证明"1–3ms error"是 signal-aborted 专属指纹，不是端点/网络/model 配置问题。
- **推翻的旧猜测**：provider 未配（会是 "Provider is not configured: ..."）、model 非 chat（会是 "... is not a chat model"）、reasoning 烧预算（本次 reasoning=0）——全部排除。
- 至此"模型返回了空摘要"确认为**误判**：真相是摘要请求因 signal aborted 在发出前就失败。

### 7.4 P1/P2 定性依据
- P2（治根）方向确定：摘要调用必须**不复用已 aborted 的 sig**，改用独立 `AbortSignal.timeout()`；signal 来自 `transformContext` 拿到的 pi-agent-core 流 signal，流结束后即被 abort。
- P1（判定）方向确定：`stopReason:"error"` + `errorMessage:"The operation was aborted."` 应归类为请求层失败（request_error），不放大预算、不计入空摘要熔断。

### 7.5 诚实边界
- 实验2 的 errorMessage 是脚本 provider 配置（baseUrl 传法）所致，`app.log` 真实历史里没有这类文案；它只用于证明"不同故障 → 不同文案 → 1–3ms aborted 可区分"，不代表生产环境真实错误。
- 复现是**独立脚本**触发（不启动 GUI、不碰 serve/设置/会话，符合环境约束），不是通过真实 GUI 会话复现；但用的是与生产同源的真实 pi-ai 对象，errorMessage 原文可信。
- 受管脚本放 `apps/studio/.tmp/`，未 commit、未进入交付物。


---

## 9. P1 重做 + P2 实施（2026-12-10 10:00，分支 sync/merge-20261208）

### 9.0 分支事件（如实记录）
- 前一轮 P1 汇报称"三文件改动完成、测试全绿"，但本轮开工核对发现：**当前 checkout 分支是 `sync/merge-20261208`（HEAD `ffd0796`），不是 main（`5731f3f`）**；P1 的 `requestError`/`isRequestError`/P1 测试在工作区 grep 全为 0，`agent.ts`/`agent-summary.test.ts` 文件时间戳早于 P1 操作时间。即 **P1 改动从未落到当前分支**（工具返回 Successfully 与实际文件系统不一致）。P0 改动确认完好（09:47 时间戳 + diff 在）。
- 按并行会话护栏停下报告，用户拍板"A：在当前分支补全 P1 再 P2"。本轮已用实际 grep 逐步核验，P1 真实落地。

### 9.1 P1（判定修复）——本轮重做落地
- `agent-summary.ts`：`summarizeHistory` 空摘要分支先判 `rawOut.stopReason === "error"` → 立即 break（不放大预算）、跳过分块/极简救援、返回独立 reason `"摘要请求失败（请求层错误）"` + `requestError:{stopReason,errorMessage}`；`SummarizeOutcome` 加 `requestError?`。
- `agent.ts`：`isRequestError` → 不调 `recordSummaryFailure`（不计空摘要熔断），仍记 `summary_failed` 日志、仍退回裁剪。
- `agent-summary.test.ts`：2 条反例（请求层 error 只调 1 次/独立 reason/带 requestError；开 minimalFallback 也不救援）。
- 验证：`agent-summary.test.ts` 30 pass（重做后）/ 后续 33 pass（加 P2 测试后）、P0 4 pass、typecheck EXIT=0。grep 确认标记在文件中（requestError 9、isRequestError 2）。

### 9.2 P2（治根）——signal 生命周期
- 根因链（静态取证）：pi-agent-core 内部不创建/不 abort signal；`transformContext` 的 `signal` = agent.ts 外层流 signal，压缩发生在两次模型调用之间时它已 aborted（A 复现坐实）。
- 方案：`agent-summary.ts` 新增纯函数 `summarySignalOrFresh(sig)` — 已 aborted 返回 undefined（摘要用独立纯 timeout，请求真正发出），未 aborted 原样返回（保留用户取消）。`agent.ts` 主会话压缩调用点（4183→4191）改为 `signal: summarySignalOrFresh(signal)`。第二处 `compressGoal`（目标压缩，4923）本就没传 signal，不受影响、不动。
- 测试：`agent-summary.test.ts` 新增 3 条（未 aborted 原样 / 已 aborted→undefined / 缺省→undefined）。
- 验证：`agent-summary.test.ts` **33 pass / 0 fail**（含 P1 2 条 + P2 3 条）、`agent-summary-empty-raw.test.ts` 4 pass、`agent-compaction-fallback.test.ts` 6 pass、typecheck EXIT=0。

### 9.3 三阶段汇总（本分支 sync/merge-20261208，均未 commit）
- P0：日志补记 errorMessage（agent-summary.ts + empty-raw.test）。
- P1：请求层失败与空摘要分流，不计熔断（agent-summary.ts + agent.ts + agent-summary.test.ts）。
- P2：摘要调用不复用已 aborted 流 signal（agent-summary.ts 纯函数 + agent.ts 调用点 + agent-summary.test.ts）。
- HEAD 始终 `ffd0796`，未 commit、未动服务/会话。

### 9.4 已知限制
- P2 是静态链路 + 单测验证，**未在真实 GUI 会话跑端到端**（环境约束不碰服务/会话）；真实生效需重建 bundle 重启应用后观察 summary_empty_raw 是否消失、摘要是否成功。
- P1 的"请求层失败不计熔断"用 `circuitState = "open"` 占位（不触发 just_opened），语义=不改变熔断状态；如后续要区分"探针"等边界需再细化。
- P1 请求层失败仍退回确定性裁剪（丢被压缩历史），F2 空正文落盘兜底不覆盖此场景（保守未动）。
- P0 的 errorMessage 日志只对下次真实压缩生效。


---

## 10. 端到端验证尝试与诚实结论（2026-12-10 10:09）

用户要求"继续"推进验证。按环境约束（不碰 serve/设置/会话）评估并尝试：

### 10.1 真实 GUI 端到端：被环境阻塞（未做，不编造）
- 三查确认：当前无本地推理服务监听（8080/18011/18081 全空；1234 端口 PID 7516 是别的程序、/v1/models 无响应）。
- 环境约束禁止我操作 serve/起服务；没有模型服务，启动 GUI 也会 fetch failed、到不了压缩那步。故**真实会话端到端验证未执行**。

### 10.2 集成脚本验证（mock 服务 + 真实对象）：部分成功
- 脚本用 Bun.serve 起 mock OpenAI 服务 + 真实 summarizeHistory + 真实 pi-ai，对比两条路径（临时脚本，跑完已删）。
- **A 路径（直接传已 aborted signal）实测**：`ms=2.2`、`reason="摘要请求失败（请求层错误）"`、`requestError={stopReason:"error", errorMessage:"The operation was aborted."}` —— 完美复现 bug 特征，并证明 P1 判定生效（独立 reason + 结构化 errorMessage）。
- **B 路径（summarySignalOrFresh(aborted)→undefined）实测**：请求确实发出（耗时 16ms，非 1ms aborted），但因我 mock 的 SSE 响应分块格式与 pi-ai 解析期望不符，报 `Unexpected token 'd', "data: ..." is not valid JSON` —— **这是 mock 脚本格式问题，非 P2 代码问题**；已从错误原文确认请求不再在 setup 阶段 aborted。
- 未继续修 mock（验证脚本细节，不影响被测代码），按快速失败+结构化交接收口。

### 10.3 P2 验证结论（诚实口径）
- ✅ A 复现（第 7 节）：真实 pi-ai 在 aborted signal 下产出 errorMessage "The operation was aborted."。
- ✅ P1（第 9 节）：请求层失败独立 reason、不计熔断，2 条反例单测 + 集成脚本 A 路径双证。
- ✅ P2 核心逻辑：`summarySignalOrFresh` 3 条单测（未 aborted 原样 / 已 aborted→undefined / 缺省→undefined）全绿。
- ⚠️ **真实 GUI 端到端（摘要请求在修复后能否成功产出摘要）未验证**——需在有本地模型服务的干净环境重建 bundle + 重启后观察。这是唯一未闭合的验证项，如实标注，不宣称通过。

### 10.4 本轮产物
- 无产品代码改动（本轮只做验证）。P0/P1/P2 源码改动仍是第 9 节那批，HEAD `ffd0796` 未动、未 commit、未动服务/会话。
- 所有临时验证脚本已清理（`integration-verify-p2.ts` / `probe-timeout.ts` / `repro-summary-error.ts`）。
