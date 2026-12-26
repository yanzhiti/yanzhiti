---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: 73f66eb3-ed36-4bc4-b57a-550c72391886:70581a15-9fbd-4471-9feb-00615224cd20
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: 73f66eb3-ed36-4bc4-b57a-550c72391886:70581a15-9fbd-4471-9feb-00615224cd20
  ReservedCode2: ""
---
# 阶段 1 增量状态机设计说明（marks 生命周期 / hfp 语义 / 接线）

对应实现：`apps/studio/src/bun/agent-doom-loop.ts`；测试：`agent-doom-loop.real-fixture.test.ts`。

## 1. 病根回顾（为什么要换）

旧实现每步 `check()` 调 `countTrailingSameLoop(calls, winLoop, this.streakFloor)` 从尾部回头重数，`floor` 是**绝对索引**，会被 `this.streakFloor = this.calls.length` 顶到窗口满值 20；而 `calls` 满 20 后索引 0..19，循环起点 19 < floor 20 → 不执行 → streak 恒 0 → 闸门从未触发（conversation 9：1093 次调用、0 doom 事件、805 连续重写 todo）。

## 2. 三字段会话级增量状态机

| 字段 | 含义 | 窗口/会话 |
|---|---|---|
| `lastLoopKey` | 上一次观察的循环主键 | 会话级 |
| `streak` | 当前连续同 key 成功的次数 | **会话级，跨 turn 不归零** |
| `lastProgressSeq` | 上次真进展时的 stepCount（诊断） | 会话级 |

另有 `progressBaseline`（hfp 比较基线，见 §4）、`recentKeys`（仅 A-B-A-B 检测用，固定 4 个）、`stageReported`（每级只上报一次）、`ledger`（受保护段常驻账本）。

**计数规则（用户拍板）**：同 key → `streak+1`；不同 key → `streak=1`；hfp 判真 → `streak=0`；阈值 `>=9` abort（warn5/block7/abort9）。

## 3. marks 的生命周期：窗口 20 vs 全会话（关键区分）

- **`calls[]` 仍是窗口 20**（`PENDING_DOOM_LOOP_WINDOW_SIZE=20`，满则 shift）。但它现在**只服务两件事**：
  1. 路径 1「失败重试」的 signature 精确匹配（旧逻辑，不动）；
  2. `softGoalInWindow()` 取最近 N 条找卡住的软目标文案。
- **`streak` 不再是窗口函数**：它在 `observe()` 里边走边记，是会话级标量。窗口 shift、messages 重排、自动续跑都**不影响**它。
- **turn 边界**：`onTurnBoundary()` 只重置 turn 级字段（stepCount/tokenCount/startTime），**不动 streak/lastLoopKey/progressBaseline/ledger**。只有用户发新消息走 `reset()` 才硬重置全部。
- 一句话：`calls` 保留短窗口用于「取最近上下文」，计数完全交给会话级 `streak`。

## 4. 新状态机里 hfp 的语义（用户要求写明）

旧实现：`hasForwardProgress(marks)` 比较**窗口内 known marks 的首与尾**（first vs last）。

新实现（`observe()` 内）：
- 只在**同一循环内**（`loopKey === lastLoopKey`）才判 hfp：`hasForwardProgress([progressBaseline, currentMark])`；
- `progressBaseline` 在首个有效 mark 建立，真进展后滚动更新为当前 mark；
- 换到不同 loopKey = 换策略，把基线滚到新循环首个 mark、`streak=1`，**不判 hfp**（否则「甲→乙→丙全新 content→回到旧任务」会被反复判成新 content 而永远归零 —— 这是实测发现的坑，见回归测试「边界4」）。

判真依据（源码 `hasForwardProgress`，未改）：completed 数上升 / 某 content 变 completed / 出现全新 content；删字段、重排、同名重写都不算。

## 5. loopKey 归一化（阶段 1 增强）

`canonicalContent()`：去首尾空白、去标点（`\p{P}\p{S}`）、统一大小写、压缩空白，再对 content 集合排序拼接取 hash。目的：弱模型改标点/大小写也落到同一循环。**已知限制**：换词（phraseA→phraseB）仍会生成不同 key → 绕过，见 §8。

## 6. A-B-A-B 震荡检测（独立语义）

`recentKeys` 固定存最近 4 个 loopKey；若 `[a,b,a,b]`（a≠c 用 `a===c && b===d && a!==b`）命中，上报一次 warn（action=warn，不终止）。它**不进 streak**，与「同 key 连续」是两条独立路径，避免一个 hash 承担两种语义。真进展/换策略后由 `observe()` 复位 `oscillationReported`。

## 7. 每步日志（字段名固定，便于 grep）

`observe()` 每步写 `agent.doom_loop.step`，detail 含：`conversationId / toolName / streak / loopKey / hfp / isError`。测试用 `silent:true` 关闭以免刷屏。abort 时另有 `agent.doom_loop.interrupt`（`stage/streak/signature`）。

## 8. 安全开关与模型名解耦

- `doomLoopMode()`：仅显式 `off` 关闭；`auto`/空/未知 → 恒 `on`；`shadow` 保留。**不再**经 `resolveAutoMode` 因强模型自动 off。
- `detectModelTier()` 的 `inferParamTierFromLabel()`：剥离 MoE 激活标记 `a<数字>b`（如 `a3b`）后再匹配参数名单，修掉 `qwen4-35b-a3b` 被 `"3b"` 误判 weak。
- 模型档位今后只影响阈值，不影响开关（阈值分级为后续阶段接口，本阶段开关已解耦）。

## 9. 交接卡：现状与边界（如实标注）

- abort 走 beforeToolCall 返回 `{ block:true, reason: doomLoopBreakPrompt(signal), terminate:true }`；`terminate` 是 pi-agent-core 标准字段，会真正终止工具批处理循环（接线正确）。
- `doomLoopBreakPrompt(abort)` 生成三段式文本（做了什么/卡在哪/建议换模型或拆小任务），作为工具结果回传模型，**引导**它据实交接。
- **边界（需用户拍板）**：该交接文本依赖模型照做，不是「代码强制注入的结构化 assistant 消息」。要做到代码强制产出（不经模型生成直接落库一条交接卡 + 限制下一轮仅新动作/ask_user），需改 agent.ts 主循环落库流程，改动面较大，本阶段未擅自动。已作为未解决项列入交付汇报。

## 10. 已知限制（本阶段不修）

纯措辞改动（content 文本变化，phraseA→phraseB）会改变 loopKey → streak 归零，可绕过。回归测试中有一条明确记录该限制，留待阶段 4（模型/量化/采样）与 A-B-A-B 语义一并评估。

## 11. 阶段 1.5 增补（交接卡强制落库）

- `doomLoopBreakPrompt` 在 terminate 后无人读取（没有下一次模型调用），沦为死文本。
- 新增 `buildHandoffCard()` / `renderHandoffCard()` / `isTerminalDoomSignal()`（纯函数）。
- abort 分支：`isTerminalDoomSignal` 为真 → 构造 card → 存 `session.forcedHandoffCard` + `recordEvent({toolName:"doom_loop_handoff", output: JSON.stringify(card)})`（落 agent_events）。
- 收尾段：`db.update(messages).set({content: fullText})` 前把 `renderHandoffCard` 并入 `fullText` → 落库 messages.content + emitDone 推前端，UI 可见。
- 为什么用 session 字段而非局部变量：beforeToolCall 在 `getOrCreateSession()`（line ~4162）定义，落库在 `runAgentTurn()`（line ~4774），不同作用域；session 对象两处都可达（`currentMessageId()` 取 messageId 同理）。

## 12. ⚠️ 阶段 2 前必须处理的设计风险：合法轮询被误判

**问题**：当前 loopKey 只看**参数**、hfp 只看 **todo 的 completed**。若工具合法轮询——参数完全相同但**每次返回结果不同**（如轮询文件是否生成、轮询任务状态从 running→done、轮询队列长度递减）——会被判成「同 loopKey 连续成功无进展」，累积到 9 次 abort，属**误杀**。

**根因**：进展判据忽略了「工具返回结果的变化」。真实世界里「同样的调用、结果在变」正是进展，不是死循环。

**阶段 2 处理方向（用户拍板：把工具返回结果的变化纳入进展判据）**：
- `observe()`/tracker 需接收每次工具结果的内容指纹（或至少 isError + result hash / result 长度 / 关键状态字段）。
- 扩展 `ProgressMark` 或新增 `resultMark`：同 loopKey 但结果指纹变化 → 判为有进展、streak 归零（或至少不累加）。
- 只对「结果也完全相同」的调用才计入无进展 streak；参数同 + 结果同才是真 no-op。
- 需在阶段 2 增加负向 fixture：参数相同、结果逐次变化的合法轮询 → 0 事件。

**为何不在 1.5 修**：用户明确 1.5 范围锁死只做交接卡三件事，此风险单列为阶段 2 前置项。

---

## 13. 阶段 2a 尾巴 6：双 Set 去重语义（Q3 裁决：行为正确，不合并、不重构）

追踪器里有**两个独立 Set**，语义不同，不可合并成一个 (detector, stage) 复合键：

| Set | 类型 | 作用 | 去重键 | 何时 clear |
|---|---|---|---|---|
| `detectorReported` | `Set<"consecutive_todo"\|"distinct_keys">` | 判据②③**按判据独立上报** abort 事件，互不抢占 | 判据名 | 真进展 / 换策略 / 段间（`observe()` 的 hfp 真、换 key、resultProgress 分支） |
| `stageReported` | `Set<LoopStage>` | 路径 2（streak 分级 warn/block/abort）每级只上报一次；**有意共享 abort 级去重**，只吞路径 2 的重复上报 | 级别 | 真进展 / 换策略（`stageReported.clear()`） |

关键点：判据②③虽然也 `this.stageReported.add("abort")`（与路径 2 共享 abort 级别，避免同一级别被多判据各刷一次），但它们**自己的上报守卫是 `detectorReported.has(...)`**，不受 stageReported 影响。因此：

- 只按 stage 去重**不会**吞掉第二个判据的 abort 事件——判据②③走 detectorReported 独立上报，取证信息不丢。
- 被 stageReported 吞的只有路径 2（streak）在同一级别的重复上报，这是设计意图。
- 真进展/换策略后两个 Set 都 clear，故同一会话两段打转（805 段 + 249 段）可各自再上报一次。

真实序列 replay 分布（1093 条，纯重构 `9f5a7e8` 前后逐字一致，探针核对）：`streak=4 / consecutive_todo=2 / distinct_keys=3`，其中 `stage=abort` 共 5 条；Q3 断言钉死②③各自发 abort、detector 不同、互不吞没。

**裁决**：双 Set 行为正确，不合并、不在本次重构；纯重构 commit 只加断言固化行为。

## 14. 阶段 2a 尾巴 2：判据①可伪造进展漏洞（发布阻塞项，已修）

`resultProgress` 为真时会清零 **streak / consecutiveTodoNoChange / stepsSinceProgress**（`agent-doom-loop.ts` 的 `observe()`，`else if (hfpTrue || resultProgress) this.streak = 0`）。因此「工具固定参数、但返回带 nonce / 时间戳 / 请求 ID / 耗时」会让 `resultFingerprint` 每次都变 → `resultProgress` 恒真 → 三条判据的计数被同时清零 → 闸门恒开。**连唯一的 loopKey 主 streak 也被清**，固定参数 + nonce 返回可永久逃逸全部判据，严重度比预估高一档。

修复：`fingerprintToolResult()` 哈希前先 `normalizeResultText()` 做**黑名单式**归一化——只剥离具名易变字段（nonce/request-id/trace-id/uuid/token/elapsed/duration/timestamp/ISO8601/13位epoch/裸耗时/UUID/长hex），**绝不剥离任意短数字**（「3 个文件」→「4 个文件」「2/3 done」→「3/3 done」是语义进展，必须保留）。再加 nonce 反向测试（易变字段变化但语义不变 → 必须仍判循环）与 805 段真实结果重放断言。
