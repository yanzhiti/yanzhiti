---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: 00000000-0000-0000-0000-000000000000:release-decisions-20261205
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: 00000000-0000-0000-0000-000000000000:release-decisions-20261205
  ReservedCode2: ""
---
# RELEASE-DECISIONS.md — 闸门模式取值、发布标准与默认值决定（2b 后冻结）

记录时间：2026-12-05（2b 完成后）。
目的：把已拍板的关键决定写死，防止将来重新辩论或写入代码里不存在的配置值。
**术语纪律**：一切模式取值以代码字面量为准，文档不发明配置值。

---

## 1. `AGENT_DOOM_LOOP_MODE` 模式三值（代码字面量）

权威实现：`agent-doom-loop.ts` 的 `doomLoopMode()`：

```
raw = getSetting("AGENT_DOOM_LOOP_MODE")
  raw === "off"     → "off"      // 显式关闭
  raw === "shadow"  → "shadow"   // 只记录不动作
  其余（on / auto / 空 / 未知值） → "on"  // 恒开
```

| 代码字面量 | 语义 | 是否动作中止 |
|---|---|---|
| `off` | 显式关闭闸门 | 否 |
| `shadow` | 只记录不动作（检测信号可见、不拦截） | 否 |
| `on` | 开闸，命中即分级拦截 / 中止 | 是 |

**代码里只有这三个值，没有 `"enforce"`。**

- `"auto"` 不是存储值语义：`settings.ts:1323` 默认值是 `"auto"`，经 `doomLoopMode()` 映射为 `"on"`（dev/stable db 均未显式设置该键，走 DEFAULTS）。即**出厂默认 = on**。
- **"enforce" 是发布口径的别名，不是代码配置值**：对外说"发布 enforce / 开 enforce"时，指的就是代码里的 `on`。文档与沟通可用该别名，但**不得**把它写成 `AGENT_DOOM_LOOP_MODE` 的合法取值——写进 db 也是走"未知值→on"映射，但那属误配，不是设计。
- **shadow 不能当出厂默认**："检测到但只记录不动作"作为开箱行为，正是"安全机制失效四形态"第 2 类（只 log 不动作）。若临时需要提前发布而未完成发布标准，可临时显式设 `shadow` 作为过渡，但默认必须回到 `auto`→`on`。

---

## 2. 发布标准 N=10（已裁决，真阳性已满足）

- **N = 10**：连续 10 个真实会话，满足零误杀 + 至少 1 次真阳性。
- **会话** = 一次任务运行。
- **误杀** = 中止后同目标重试能正常推进且日志无真实循环；按 P1 处理。
- **真阳性** = 中止点日志可见连续重复且结果无语义变化。
- **当前账目**：用户真实环境软目标实测——第 9 次连续 `todo_write` 即由判据②中止（loopKey `todo_write:contents:115afc7b`，stage=abort），交接卡完整，浪费调用 1059→9。**这是首个真实环境真阳性，已计入 N 账目第 1 个会话。**

N 账目按 reason 单独归类：doom abort（`stage=abort`，判据①②③）与 2b 工具硬顶（`reasonCode=max_tool_calls`）分别计数，不混账。

---

## 3. 默认值决定：`AGENT_TURN_MAX_TOOL_CALLS` 保持默认 200（禁止重提改回 0 / shadow）

**决定（2b，2026-12-05）**：`settings.ts` DEFAULTS 从 `"0"` 改为 `"200"`。

**理由（逐条写死，防止将来重开辩论）**：

1. **它是唯一不信任任何检测器信号的保险**：判据①的结果指纹是可伪造信号，实测可连带废掉①②③（连主 streak 也被 `resultProgress` 清零、闸门恒开）。工具调用计数不可伪造，是最后一道网。默认关闭（0）等于把最后一道网默认撤掉。
2. **与闸门默认 on 的决定一致**：真战果就是在 `auto`→`on` 默认值上打出来的；把兜底设为 0、把闸门设为 shadow，都是"把病设成默认"，属失效形态第 2 类。
3. **2b 是资源上限，不是循环检测器**：失败调用同样花钱，所有调用都计数；200 次/用户消息之间的自主权上界，人类消息即断路器，不牺牲合法长对话（对比 conversation 级会让长对话必死 = 标准误杀）。
4. **默认开启上限 = 默认开启提醒**：60%/80%（120/160）提醒此前因默认 0 全关，改 200 后首次默认开启——这是**有意变化**，写进 commit message，不是副作用。
5. **0 保留为逃生门**：需要完全关闭仍可显式设 0；逃生门存在 ≠ 应当默认。

**术语**：环境变量名 `AGENT_TURN_MAX_TOOL_CALLS` 不改。本仓库里 turn = `runAgentTurn`（含自动续跑），对"任务运行级"语义是准确的；说谎的是前端旧标签"单轮预算"，2b 已改为"单次任务工具调用上限"并同步 i18n。

---

## 4. 2b 交付记录（相邻 commit 实测）

| 项 | 2b 前（6185e2a） | 2b 后（ed3f412） | 查证项修复后（ce45b6c） |
|---|---|---|---|
| doom-loop 相关单跑 | 93（旧 6 文件） | 103（+新 10 例） | 100（7 文件，重构测试集合） |
| 全量用例 | 5510 | 5520 | 5524（+4=查证项测试）→ 5526（+2=确认项②无豁免补测） |
| 全量 pass | 5460 | 5470 | 5474 → 5476 |
| 全量 skip / fail | 48 / 2 | 48 / 2 | 48 / 2 |
| typecheck | 干净 | 干净 | 干净 |

补测说明（验收后）：确认项②要求"指出无豁免规则的对应测试"，原实现正确但测试未专门钉住，补 2 例接线断言（record 无条件调用 + 无参数）+ 行为断言（exempt/失败调用无差别 +1）。单跑 budget 12/12，全量 5526/5476/48/2。budget 测试从 10 例增至 12 例，故 §8.1 的 103/100 是补测前口径。

2 个既有失败恒为"门禁 + 知识分组"（`proc-gate.test.ts` / `skills-navigation.test.ts`），单跑复核与本次改动无关。

---

## 5. 跨续跑 reset 漏洞（2b 查证项，已修）

- **查证结论**：`agent.ts` 的 `runAgentTurn` 开头无条件 `session.doomLoop.reset()`；续跑 `maybeContinueGoal` 经 `runAgentTurn({goalContinuation:true})` 进入，每轮续跑把会话级 streak 清零 → 2a 三判据跨续跑失效。
- **修复**（commit `ce45b6c`）：续跑分支改调 `onTurnBoundary()`（只重置 turn 级字段、保 streak），只有真·新用户消息才 `reset()`。设计意图本就如此（`STAGE1-DESIGN.md` §3 + `onTurnBoundary()` 注释 + 既有负向单测）。
- **2b 计数器的 reset 刻意与之分离**：`toolBudget.reset()` 只在 `!goalContinuation` 守卫内，续跑绝不重置——与 doom 修复方向一致，两条计数都不被续跑打断。

---

## 6. 安全机制失效形态清单（权威，五形态）

贯穿本次修复全局的模式。设计新安全装置时逐一对照，确认不落入任一形态。

| 形态 | 描述 | 案例 | 现状 |
|---|---|---|---|
| 1 | 检测器输出没被消费 | doom loop 原始 bug（`countTrailingSameLoop` floor=len 致 streak 恒 0，闸门从未触发） | 已修（阶段1 增量状态机） |
| 2 | 只 log 不动作 | shadow 模式"检测到但只记录不动作"（设计上保留为可选值，不做出厂默认） | **当前代码无活例**。注：`detectStagnation` 曾在交接文档被当作本形态活例，经 2c 复核为**当初判错**——它返回值被消费到 recommendations 且内部有 `pauseEvolution()` 动作，从来不是"只 log 不动作"；无对应修复 commit，仅为记录更正 |
| 3 | 上游恒非空 → 下游守卫失效 | `renderDeterministicTaskSummary()` 恒返回模板，使内容门控守卫永不命中 | 已修（阶段③ Q4 内容门控） |
| 4 | 安全机制门控在可伪造信号上 | 2a 判据①把"结果变化"当进展，带 nonce/时间戳的工具可伪造进展，实测连主 streak 也被清零、闸门恒开 | 已修（2a 尾巴2 黑名单指纹归一化 + nonce 反向测试）；未知易变格式仍是残余风险 → 2b 因此成为必需品 |
| **5** | **检测器的记忆被它要监控的路径擦掉** | **本次查证项：`runAgentTurn` 开头无条件 `reset()`，续跑（它要监控的自主路径）每轮清零 streak，2a 三判据只能看见单轮内循环，805 段跨续跑打转被切碎到永远到不了 9** | **已修（ce45b6c：续跑走 onTurnBoundary 保 streak）** |

**形态 5 的关键洞察（用户裁定，写死）**：
- 原始事故形态（805 段）正是**跨续跑**打转；修复前检测器在生产环境只看得见单轮内循环，跨续跑形态永远到不了阈值 9。
- 平坦 fixture（conv9_real_sequence.json）没有轮次边界，所以这个洞在 2a 全部测试中都暴露不了；用户软目标实测成功，是因为那次循环恰好**没跨续跑**——**是运气不是设计**。
- 两个安全装置修复后第一次共享同一信任边界：**人类消息是共同断路器**（doom streak 与 toolBudget 都在新用户消息重置、续跑都不重置）。设计自洽。
- 此类 bug 通常成簇（安全状态 reset 落在自主路径上），已立 F 类普查第四类逐点核对；本次核对结论见 §7。

---

## 7. F 类普查（安全检测器系统排查）

范围：`bun/` 下所有 `detect*/check*/should*` 函数（120+，多数为纯参数计算非安全装置）+ 空响应/自动重试路径 + 第四类（reset 归属）。

### 7.1 四类问题逐项结论

- **类1 返回值没被消费**：核心候选 `detectStagnation`（`agent-evolution-health.ts:260`）返回值被消费到 recommendations，且内部有 `pauseEvolution()` 动作 → **非活例**。`doomLoop.check()` 返回值由 `beforeToolCall` 消费（阶段1 已修）。无新增。
- **类2 恒真生产者 + 永不命中守卫**：`renderDeterministicTaskSummary` 已在阶段③修（内容门控）。无新增。
- **类3 门控在可伪造信号（形态4）**：2a 尾巴2 已修指纹归一化；`verifyGate.detectHandoffStop/UnparsedToolCall` 是基于文本结构的正常检测，非安全门控伪造面。无新增活例。
- **类4（本轮新增）安全状态 reset 是否落在自主路径**：`agent.ts` 5 个安全状态 reset 调用点逐一核对——
  - `doomLoop.reset()` → 已在 `else`（新用户消息）分支，续跑走 `onTurnBoundary()`（**ce45b6c 已修**）
  - `toolBudget.reset()` → 在 `!goalContinuation` 守卫内（2b 正确）
  - `goalAnchor.reset()` → 在 `!goalContinuation` 守卫内（正确）
  - `verifyGate.reset()` / `comparator.reset()` → 无条件，但二者是 **turn 级**门控（blockedCount/bypassed，reset 防"门永久敞开"；会话级 verifyCalled/verifyFailCount 本就不在 reset 内），续跑重置是设计意图，**非形态5**
  - `agent-agentic-tasks.ts` 的 `tl.reset()` 是脚本字符串内测试代码，非生产调用
  - **结论：本次形态5为孤例，未成簇**（其余均 turn 级或已在守卫内）。诚实负面结论，不为凑数改 verifyGate/comparator。**核对范围 = `agent.ts` 内 5 个安全状态 reset 点；其他文件未穷举**（`bun/` 下 120+ detect/check/should 未逐一追踪其 reset 归属，结论不外推到全库）。

### 7.2 空响应/自动重试路径（用户新增项）

- 空回合（既无正文也无工具调用）确实是**闸门不可见的零调用空转**——它不消耗工具预算，也不触发任何 detector。
- **但已有独立结构化事件**（给 P3 攒证据）：`onNudge` 时 `recordEvent(toolName:"retry")` + `logEvent`（`agent.ts:5485`）；终态 `outcome.kind==="empty"` 时 `recordEvent` + `logEvent(event:"agent.turn.empty")`（`agent.ts:5957`），文案含"模型空回合、已提醒 N 次、多半是模型/推理服务问题"。
- nudge 通过 `steer` 注入**同一 runAgentTurn**，不是新一轮 → 不触发 reset、不绕过 session 计数。**无绕过路径。**
- 用户实测的 iq2_xxs 空响应正是此路径的可观测事件，P3 模型对照可直接查 `agent.turn.empty` 事件取证。

---

## 8. 测试口径与待办

### 8.1 "103→100→102"口径钉死（相邻 commit 实测，均无删除无损坏）

三个数字都是"7 文件"，但**集合 / 时点不同**（这正是标签需精确的原因）：

| 口径 | 时点 | 7 文件构成 | 用例数 |
|---|---|---|---|
| 103 | ed3f412（2b） | 6 doom 文件（test/2a/safety/handoff/real-fixture/budget）+ `caps-tab.jev.test.tsx` | 43+17+7+9+10+10+7=103 |
| 100（旧口径） | ce45b6c（查证项修复） | 7 doom/budget 文件（上述6 去掉 caps-tab，加 `agent-doom-loop-continuation.test.ts`） | 43+17+7+9+10+10+4=100 |
| **102（当前权威）** | 2026-12-05 2c 收口复核（同一 7 文件集合） | 同上 7 doom/budget 文件，`agent-tool-budget.test.ts` 补测至 12 例 | 43+17+7+9+10+12+4=102 |

共同基数 96（6 doom/budget 文件），差 7−4=3 → 103−100=3，算术闭合。全量端 +10（2b）/ +4（查证项）独立证明无测试被删或损坏。

**当前权威口径 = 102（doom 7 文件套件单跑 102/0，2026-12-05 2c 收口复核）**：归因——`3f34c9c` 补 2 例无豁免断言，`agent-tool-budget.test.ts` 10→12；**100 为 `3f34c9c` 之前旧口径**（ce45b6c 时点实测，历史保留不覆盖）。两口径同一 7 文件集合、共同基数 96，仅 budget 10→12 使 100→102，无测试被删或削弱。"8 文件 73/73"是另一集合，不可替代此项。

### 8.2 待办（不阻塞，登记备查）

- **真实轮次边界 fixture（确认项⑤，用户建议）**：从 db 原始会话派生带轮次边界的真实 fixture，验证 streak 跨续跑累积，把 `ce45b6c` 的"仅构造验证"补成真实数据验证；并把"平坦 fixture ≠ 轮次结构"固化为回归测试。当前 ce45b6c 的证据是确定性推导+构造状态机，真实 E2E 未回放（依赖推理服务）。成本：中等；优先级：P2 后。
  - **2026-12-06 探查结论（已落档，见 §10「已知限制」小节）**：db 只读七层排查确认无可派生跨续跑序列（决定性判据：跨 message_id 的 loopKey 数=0；conv9 2118 次全挂 message_id=40）；`turn_id` 仅 B2 collector 唯一写入点、本机从未触发。本轮空手报告不构造。后续路线：先 turn_id 落库（拆解待拍板）→ 真实会话 + enforce 第2次重测自然发生 → 再派生 fixture。
- **N 账目第2会话**：用户将在最新代码重测同一软目标，单回合/跨续跑/正常干活三种结果均计为有效数据。

---

## 9. 空响应 nudge 上限取证（形态 6 候选评估，2c 第一份报告作答）

**问题**：空响应不产生工具调用 → 200 硬顶、三判据、主 streak 对它全部失明。若 nudge 无上限，则"所有守卫都门控在工具调用信号上"= 形态 6 候选；用户实测 iq2_xxs 已在生产产生空响应。

**取证结论：有上限，形态 6 不成立。**

- `agent.ts:5483` `budget: Math.min(getMaxEmptyTurnNudges(), retryLimit)`；
- `getMaxEmptyTurnNudges()`（`empty-turn-nudge-detector.ts`）根据能力/趋势/工具成功率自适应，**钳位 [1,3]，默认 2**；
- `attachTurnRecovery`（`agent-retry.ts:270`）里 `if (nudges >= opts.budget) return;` —— 达到上限后**不再 followUp**，空转被切断；上限用尽走 `outcome.kind==="empty"` 收尾（agent.ts:5957），有 `recordEvent` + `logEvent(event:"agent.turn.empty")` 结构化事件。
- 因此空响应空转**有界**（≤3 次提醒后停），且有独立可观测事件，**不构成无限空转、不需补上限 commit**。
- **但按用户裁决"有上限 → 写进文档 + 加一条测试钉住"**：文档侧即本节；**测试侧已有** `agent-retry.loop.test.ts:110`「一路空到底：提醒用完就放手（不会无限要它说话）」钉住——`nudges=[1,2]`、`calls.count=3`（首轮+2 提醒），证明 budget 用尽后不再 followUp、空转有界。2c-③ 清单核对确认该测试在场，无需新增。

**retryLimit=0 → nudge 全关是有意的显式开关语义（非碰巧，2c 收口钉住）**：`AGENT_RETRY_MAX` 显式配 0 时，`retryAttempts()`（`agent.ts:1266`）返回 0，`budget=Math.min(getMaxEmptyTurnNudges(),0)=0`，`agent-retry.ts:287` 的 `if (nudges >= opts.budget) return` 在 nudges=0 时即成立 → nudge 整体不触发。这是**明示的开关语义**：`agent.ts:1261-1263` 注释写死"重试预算（设置 AGENT_RETRY_MAX，默认 2，**0 = 全关**）……一处开关管三件事：传输层 maxRetries、回合层的失败重发、空回合提醒"——即失败重发与空回合提醒共用同一显式关闭开关，0=全关属设计而非巧合。测试侧 `agent-retry.loop.test.ts:131` 以 `budget:0` 钉住"budget=0 不 nudge"，故本次选**文档钉住**（一条说明，不加测试、报送数不变）。

**诚实边界**：nudge 是"提醒"不是"中止+交接卡+独立 reason code"。它防的是无限空转（资源），不是像 doom/2b 那样产出结构化交接卡。空响应最终仍以 `outcome.kind==="empty"` 软收尾（给用户说明文字），不进闸门账目。这是设计取舍，非漏洞。

---

## 10. 2c-③ 测试清理结论（清单）

**结论：本轮未删除任何既有测试；关键断言零丢失。** 逐文件核对清单：

| 核对项 | 状态 | 证据 |
|---|---|---|
| nonce 反向测试 | 保留 | `agent-doom-loop-2a.test.ts:153`，11 处 nonce 引用 |
| idx37 首次 abort | 保留 | `agent-doom-loop.real-fixture.test.ts:89` `toBe(37)` |
| Q3 双 Set 断言 | 保留 | `agent-doom-loop-2a.test.ts:272` |
| continuation 续跑 | 保留 | `agent-doom-loop-continuation.test.ts` 8 处 onTurnBoundary |
| budget 边界 | 保留 | `agent-tool-budget.test.ts` 199/200 断言在场 |
| 既有 6 doom 文件 | 零删除 | 用例数 43/17/7/9/10/12 与清理前一致 |

**未找到明确的待删对象**（无 TODO/deprecated/空测试/重复用例标记）——为凑数删测试违反"关键断言零丢失"，故不动。唯一修正：2c-① 新测试里一处断言消息 typo（`${goal}}`→`${goal}`），已在提交前改正。

**清理前后全量对账**：
- 清理前（2c-①② 全部改动后）`bun run test`：5536 例 / 5485 pass / 48 skip / **3 fail**；
- 3 fail = 门禁 + 知识分组 + **translate-model（云翻译 vs 聊天模型）**；
- translate 失败单跑复核呈概率性红绿（3 次 2 红 1 绿），A/B 对照（stash 掉 2c 改动 → 6/6 PASS；移走新测试文件 → 6/6 PASS）证明与本次代码改动**无因果**，属 BASELINE §7 + `test-settings-pollution` 记录的已知共享 settings 污染（判"未定/非产品回归"）。
- **fail 恒 2 的偏离如实记录为第 3 个不稳定失败，不凑数掩盖**；产品回归为零。skip 恒 48 ✓。

**2c-followup `597db07` 全量快照（本收口包基线）**：`36e10d2`（5536/5486/48/2）→ `597db07` **5539/5488/48/3**（5539−5488−48−3=0；+3 = softgoal 用户实测 goal 逐字原文 1 例 + nudge 上限两条边界 2 例；skip 恒 48）。**translate 概率红：2 fail / 3 fail 均为合法口径**——同一份代码 translate-model 单跑 5 次呈 3 绿 2 红，该例翻红即 3 fail、翻绿即 2 fail；故 2 fail 与 3 fail 是同一代码在概率红绿下的两个合法快照，不是新问题、不是回归。固定 2 fail 恒为"门禁 + 知识分组"。**下个会话勿把本快照（3 fail）与任务书基线（2 fail）的差异当新问题再报一遍。**

---

### 测试卫生债清单（概率红绿，P3 后处理；不得改测试凑绿）

两例均属共享 settings 污染 / 随机样本导致的**已知概率红**，与产品改动无因果；累计统计供下个会话识别，勿当新问题重新归因。

| 条目 | 机制 | 实测 | 判定 |
|---|---|---|---|
| translate-model「翻译专用模型」（云翻译 vs 聊天模型） | 测试共享 settings、`--isolate` 不覆盖磁盘状态（`test-settings-pollution` 已录）+ 记录残留（磁盘临时库同进程共享） | 累计约 **18 次单跑 7 红 11 绿**；第 18 次 = 另一会话在 `d5f6fdd` 上修复前全量，绿；**台账终止于 `74336fe`（#57），此后不再计数** | **已修复收口**：E1 `c22c664` 补 settings 键 + 修复③ `74336fe` 清 `translation_records`；E-d 5 次验收全 6/6 绿；详见 COMMIT_MAP §10 |
| silence-detector「模型优于单一 RMS 阈值基线（含边界样本）」 | 大量 `Math.random()` 生成语音样本，本质是**统计断言** | P2 IMPL-1 首次全量偶然红；修复脚本放开种子 300 轮复现 1 红（`modelCorrect=189<190`） | **已修复收口**：`988f7f6`（#56）换 mulberry32 固定种子（seed=42）+ 每测试重置，断言未动；E-d 5 次验收全 8/8 绿；详见 COMMIT_MAP §10 |

**关于「4 fail」口径（明确，勿混）**：silence-detector 那次全量是 **5551/5499/48/4**——「4 fail」指**全量 fail 总数到 4**（门禁 1 + 知识分组 1 + translate 1 + silence-detector 1，各 1 例），**不是**该文件 4 例红（该文件单跑 8/8 全绿）。固定 2 fail 恒为门禁+知识分组。

### P2 收口权威数字快照（2026-12-06，HEAD `fe816de`）

- **全量**：**5581 / 5531 pass / 48 skip / 2 fail**（`5581−5531−48−2=0`；+42 = P2 五个 IMPL commit 新增测试 12+9+10+6+5；skip 恒 48）。
- fail 2 = 门禁 + 知识分组（translate 本次绿）；translate 翻红时 3 fail 亦合法。
- **doom 7 文件套件**：**102/0**（43+17+7+9+10+12+4），每 IMPL commit 均复测 102/0；固定 102 例作稳定回归预言机。
- **提交链**：main 领先 origin/main **46** commit（P2 实现 5 commit：`90bf864`/`681be94`/`67340ae`/`3873cee`/`fe816de`），未 push。
- 上方 `597db07`（5539）与 2c 各快照为历史演变链，**保留不删**；当前权威以本节 `fe816de`（5581）为准。

### 已知限制：真实轮次边界 fixture 缺数据源（2026-12-06 只读探查，确认项⑤ 结论）

用户 db（`dev/yanzhiti-desk.db`，全程 `mode=ro` 只读）**不存在可派生跨续跑序列的数据**，本轮按护栏2 空手报告、不构造、不 commit。七层判据（逐层排除）：

1. `agent_goals` 表 **0 行**（`continuations` 字段无任何记录）——无 Goal 模式续跑会话。
2. `tool_name='goal'` 的续跑 status 事件 **0 条**（源码 `agent.ts` 的「第 N 次续跑」事件从未落库）。
3. `agent_events.turn_id` **全库无非空值**（0 非空 / 总 6671+ 条）。
4. `messages.content` 中 `goalContinuationText` 特征文案（「目标未完成」「自动继续推进」）**0 命中**。
5. `usage_turns` 表 **0 行**。
6. `agent_outcomes` 20 条 `turn_id` 是消息级偶数序列（2,4…44），mode 全 `local`/`remote`，**无 goal 续跑标记**；output 含「续跑」字样的 9 条全是 `read_file` 读到的源码文本，非续跑事件。
7. **决定性判据**：同一 loopKey 的 `todo_write` 是否跨多个 message_id → **跨 message_id 的 loopKey 数 = 0**；conv9 原始长跑 2118 次 todo_write **全部挂单一 message_id=40**，conv7=102 / conv10=64 / conv11=48 亦各挂单 message_id。历史「805 段跨续跑打转」在落库形态里**没有保留任何轮次边界**。

这与本节上方旧判断（`RELEASE-DECISIONS.md:110`：「平坦 fixture 没有轮次边界，用户软目标实测成功是因为那次循环恰好没跨续跑——是运气不是设计」）在数据层坐实。app.log 路线经评估**不采用**：即便有续跑标记也无法重建 `args` + `output` 序列，结构上不能替代 db 数据源。

**turn_id「从未写入」的代码核实（本轮 grep 写入路径，区分代码事实 vs db 观察）**：`agent_events` 共 4 个写入点——主写入 `recordEvent`（`agent.ts:576`）与 chat.ts 两处（`:424` / `:565`）的 `.values()` **都不含 turnId**；唯一写 turnId 的是 B2 可观测 collector（`observability-collector.ts:81`，`turnId: req.turnId`，同批写 `usage_turns`）。故准确措辞是：**schema 有 `turn_id` 列且有索引，代码里存在唯一写入点，但这条 collector 路径在本机 db 从未被调用**（`usage_turns` 亦 0 行佐证）——不是「代码从未写」，而是「该写入路径从未在本机触发」，主轨迹写入路径根本不填该字段。后续若要做真实 fixture，须先让 turn_id 在主轨迹写入路径落库（见 turn_id 落库路线拆解）。

**下一阶段**：P2（设计+实现）已收口，按序进 P3；translate + silence-detector 概率红仍列测试基础设施待办、P3 后处理、不修；真实轮次边界 fixture 待 turn_id 落库 + 真实会话就绪后派生。

---

## 11. turn_id 落库第一步收口（#49 `4ffdb14`；2026-12-06，接入 commit `d5f6fdd` 后）

### 11.1 新旧数据分界：旧行 turn_id 为 NULL 归未知桶是**设计行为，不是 bug**

- 语义（用户拍板 2026-12-06）：**按 assistant message 计轮**，每插一条 assistant message 分配一个新 turn_id；会话内单调递增，仅删除会话重置；自动续跑轮同样插新 message，天然可分轮。
- `agent_events.turn_id` 是 text 列，**历史行全为 NULL**（第一步之前的既有数据）。读取按 `normalizeTurnId()`：NULL / 空串 / NaN / 非正数 → `UNKNOWN_TURN_ID = -1`，归入「未知回合桶」，不参与轮次分组、不抛错。这是有意的 NULL-safe 兼容策略——**旧数据不会被误分到某个真实轮次，也不会让按轮查询崩掉**；不是缺陷、不需要回填。
- **fixture 派生方法论**：真实轮次边界 fixture 的派生前提是 turn_id 在主轨迹写入路径实际落库（第一步已实现：`recordEvent` 缺省取 `currentTurnId()`，续跑轮用 `turnIdOverride` 预分配）。派生时只消费**有值** turn_id 做分组边界；NULL/未知桶的历史行按上面的设计排除，不得当成「轮次 0」或「第 1 轮」。当前用户 db 仍无可派生的跨续跑序列（七层判据见 §已知限制），故 fixture 仍空手、不构造；待第二步真实 goal 续跑会话出现后再按此口径派生。

### 11.2 activeTurnIds 确认结论（F(1) 对齐；不补负向接线断言）

- **性质**：`activeTurnIds` 是**会话级内存态**（`Map<conversationId, turnId>`，`agent.ts:4749`），与 `activeMessageIds` 同步 set（`:5092`，插入 assistant message 时）/ 取（`:4752`，`recordEvent` 缺省）。不是「轮内缓存」——turn_id 在一条 assistant message 的整个生命周期内稳定，跨工具事件共享同一号。
- **清理点唯一**：`activeTurnIds.delete(conversationId)` 只在 `runAgentTurn` 的 `finally`（`agent.ts:6121`）出现，`finally` 随每轮 `runAgentTurn` 结束**无条件执行**（成功/中断/出错都走）。**不是**仅「删会话」才清——上一任报告「删会话清理」措辞不准确。测试名「删除会话时清理 activeTurnIds」也名不副实（断言只核 `toContain("activeTurnIds.delete(conversationId)")`），如实记录、不改测试。
- **重启/重载恢复不靠该 map**：内存态清空后由 `nextTurnId(conversationId)` 从 db `max(turn_id)+1` 恢复（`(iv-b)` 测试已断言：`nextTurnId(CONV_A,0)===8`）；fork/导入走 `(iv-a)` 从 max+1 续编。清理此 map 不会导致序号回退。
- **F(1) 裁决**：不补「某文件不调用某符号」的负向接线断言（无法有意义固化），无缺口；结论按本节措辞入档。
