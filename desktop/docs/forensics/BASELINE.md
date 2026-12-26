---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: cb743456-34fc-4a90-8c15-fff3484fe08c:4f56d6f5-c5cc-4d68-b26e-524dd73ebbbe
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: cb743456-34fc-4a90-8c15-fff3484fe08c:4f56d6f5-c5cc-4d68-b26e-524dd73ebbbe
  ReservedCode2: ""
---
# BASELINE.md — Doom-loop 闸门修复前基线（阶段 0 固定现场）

- 固定时间：2026-12-05 15:45 GMT+0800
- 会话：`conversation_id=9`「学习源码」，dev 渠道 `yanzhiti-desk.db`
- 时间窗：2026-12-05 11:27:35 → 15:23:39（会话已停止增长，数据稳定）
- 回滚点：git tag `doom-loop-fix-baseline-20261205`（HEAD `c1bfd27`）+ `docs/forensics/rollback-snapshot-20261205/` 字节快照
- 数据来源：app.log + agent_events 表实取；取证脚本口径见 `docs/forensics/stage0_forensics.py` 说明
- **本文件数字为修复前基线，修复后用同样口径重算比对，不得覆盖。**

---

## 1. 核心基线数字（用户指定必录）

| 指标 | 修复前值 | 取证口径 |
|---|---|---|
| 总工具调用数（tool_start） | **1093** | agent_events conversation_id=9 kind=tool_start |
| 进 tracker 调用数（非豁免） | **1086** | 扣除 checkpoint/rewind 等 EXEMPT 7 次 |
| todo_write 次数 | **1059** | 占总量 96.9% |
| 其他工具 | 27 | list_dir 16 / read_file 8 / glob 2 / codemode 1 |
| 豁免工具 | 7 | checkpoint 5 / rewind 2 |
| doom 事件数 | **0** | app.log 全文 grep `doom_loop` 零命中；`check()` 恒返回 null |
| 最长连续相同 loopKey run | **805** | idx 29–833，11:32:38→14:28:08 |
| 第二长连续 run | **249** | idx 837–1085，14:29:16→15:23:19（同一 loopKey，中间夹 3 次 list_dir） |
| 单次消息/回合 | 1 user + 1 assistant（message_id=40） | 无跨 turn、无自动续跑、无 reset 触发 |

## 2. 增量状态机 streak 基线预期值（修复目标，用真实序列算得）

按源码 `hasForwardProgress` 语义（hfp 全程判真 0 次）重建的**期望** streak：

| 位置 | idx34 | idx40 | idx100 | idx500 | idx832 |
|---|---|---|---|---|---|
| streak（hfp 参与） | **6** | **12** | **72** | **472** | **804** |
| 首次应 abort | **idx37，streak=9** | | | | |

修复前实际 streak：**恒 0**（`streakFloor` 顶到 20 → `countTrailingSameLoop` 循环不执行）。

## 3. 当前（坏）实现的关键常量

| 项 | 值 | 来源 |
|---|---|---|
| AGENT_DOOM_LOOP_MODE | 默认 `auto` → 判 weak → **on** | DB 无该键，走 DEFAULTS |
| repeat/noProgress/warn/block/abort 阈值 | 3 / 5 / 5 / 7 / 9 | agent-scaffold-params.ts |
| WINDOW_SIZE | 20（满后 shift） | agent-scaffold-params.ts |
| 预算硬顶（步/token/时间） | 0 / 0 / 0（不限制） | agent-scaffold-params.ts |
| AGENT_TURN_MAX_TOOL_CALLS | 默认 `"0"`（关闭），DB 无该键 | db/settings.ts DEFAULTS |
| todo_write loopKey 语义 | content 集合 hash，**status 不进主键** | loopIdentityOf() |
| detectModelTier | `"a3b"` 被 weak 名单 `"3b"` 命中（误匹配，本例方向恰好对） | agent-model-tier.ts |
| 摘要熔断 | 阈值 3 + 半开探针（冷却 3），**非永久** | agent-summary-circuit.ts |

## 4. 上下文压缩基线

| 指标 | 修复前值 |
|---|---|
| compact.trim（确定性裁剪）次数 | **1028** |
| compact.prune 次数 | 约 249 |
| summary_failed 次数 | 3（空摘要，failCount 1/2/3）→ 触发熔断 |
| summary_circuit_open | 1 |
| token 峰值（裁剪前） | **134224**（"省略 2040 条 134224→14939，预算 16384"） |

---

## 5. 阶段 0 取证发现：一个不成立的假设（如实报告）

**用户/清言要求的 fixture 内容含"73 次措辞变体"——本次核实该假设不成立：**

| 口径 | distinct 数 | 明细 |
|---|---|---|
| todo_write content 文本序列 | **1** | 1059 次一字未改 |
| loopKey（content 集合 hash） | **1** | `nts:948a0d55` 覆盖全部 1059 次 |
| signature（含 status 全参数） | 4 | `d1f518a2`×1056，另 3 种各 1 次 |
| status 组合 | 3 | 仅开头一次性爬升：`[ip,pend,pend]`→`[c,ip,pend]`→`[c,c,ip]`（11:27:35→11:28:22），其后 1057 次恒定 `[completed,completed,in_progress]` |
| 原始 args 字符串 | 4 | 同上，仅 status 字段差异 |

- "73" 来自 `1059−986`，但 986 是**另一时间窗**的局部计数，两口径相减得到伪数。
- **影响**：对阶段 1 修法是利好——loopKey 恒定 → 增量状态机 streak 必然累加到 abort；fixture 用真实序列即可，无需臆造措辞变体。
- **已知限制仍成立**：纯措辞改动（改 content 文本）能绕过 content-hash 主键，阶段 4 处理，阶段 1 测试里需记录该限制。

## 6. 交付物索引

| 文件 | 内容 |
|---|---|
| `docs/forensics/BASELINE.md`（本文件） | 修复前基线数字 |
| `docs/forensics/BASELINE_SOURCE.md` | 4 处源码原文说明 + bug 注释 |
| `docs/forensics/source/*.lineno` | 3 个源文件逐字原文（带行号，字节校验 OK） |
| `docs/forensics/rollback-snapshot-20261205/` | 18 文件字节快照 + MANIFEST.sha256 |
| `docs/forensics/fixtures/conv9_real_sequence.json` | 真实调用序列 fixture（1093 条，阶段 1 测试唯一输入源） |

---

## 7. 【权威】全量测试对照表（两端同环境同命令实测）

**这是唯一的红测试判定依据。历史记录中的“2 / 3 / 5 / 6 个失败”全部作废**——它们来自不同环境 / 不同命令（单跑 vs 全量、worktree 是否 prepare Electrobun devkit），不可比。最关键活证据是 `translate-model`：同一份代码，单跑与全量结果相反——**单跑与全量不一致，根因为测试间 settings 污染。全量是聚合口径，不是真理；任何失败必须单跑复核，任何关键通过也应单跑复核。**（注：早期版本曾把单跑结果写成“作废”，这是错的——单跑恰恰是暴露测试缺陷的那一个，不应被抹掉。）

采集口径（严格遵守“同一环境、同一命令”）：

- 命令：仓库根 `bun run test`（= apps/studio 的 `bun test --isolate`），两端原样执行。
- baseline 端：git worktree 检出 tag `c1bfd27`（`doom-loop-fix-baseline-20261205`），junction 链接同一份 `node_modules`。
- HEAD 端：main `2770447`（工作区干净，①清理后）。
- 原始日志：`D:/loomy-test-logs/full-BASELINE.log`、`full-HEAD.log`、`single-HEAD-translate.log`（仓库外留存，不入库）。
- 采集时间：2026-12-05 17:42（HEAD）/ 17:48（BASELINE）/ 17:57（HEAD 单跑），同一台机器、同一 bun v1.4.5。

汇总数字：

| 端 | pass | skip | fail | error | 用例总数 | 文件数 |
|---|---|---|---|---|---|---|
| baseline `c1bfd27` | 5319 | 40 | 4（2 具名 fail + 2 环境 error） | 2 | 5363 | 568 |
| HEAD `2770447` | 5435 | 48 | 6（均具名 fail） | 0 | 5489 | 574 |

用例级对照（**判定**列是本表核心；“阶段③后”列由阶段③追加，不覆盖历史两列）：

| 测试文件 | 用例名 | baseline | HEAD | 阶段③后 | 判定 |
|---|---|---|---|---|---|
| `agent-compaction-pipeline.test.ts` | 压缩流水线 > 超窗压力：溢出过一轮后预算收紧 | PASS | FAIL（4642→4801） | **PASS** | 回归→**已修**（内容门控，单跑+全量双向验证） |
| `agent-overflow-retry.test.ts` | 超窗重试预算独立性 > 连续超窗 4 次后预算持续收紧 | PASS | FAIL | **PASS** | 回归→**已修** |
| `agent-overflow-retry.test.ts` | 超窗重试预算独立性 > 超窗压力解除后预算恢复（锯齿自愈） | PASS | FAIL | **PASS** | 回归→**已修** |
| `translate-model.test.ts` | 翻译专用模型 > 云端专用模型：走厂商接口 | 见下方 2×2 | 见下方 2×2 | 全量转绿（顺序变化所致），非修复 | **未定（非产品回归）**——不 skip、暂不修 |
| `proc-gate.test.ts` | 门禁：业务代码不许直接调 Bun.spawn / Bun.spawnSync | FAIL | FAIL | FAIL | 既有（两端一致） |
| `skills-navigation.test.ts` | 知识分组不再暴露技能管理入口 | FAIL（ENOENT app-rail.tsx） | FAIL（ENOENT app-rail.tsx） | FAIL | 既有（两端一致） |
| `island-native-cursor.test.ts` / `island-native-filedrop.test.ts` | Electrobun 2.x devkit 未 prepare 的 unhandled error | ERROR（2，环境限制） | PASS（0） | PASS（0） | 环境限制，**不改 skip、不计入代码回归** |

阶段③全量数字：`5441 pass / 48 skip / 2 fail / 0 error`，5491 例 / 574 文件（较 HEAD +2 例=新增的两条门控测试）；原始日志 `D:/loomy-test-logs/full-STAGE3.log`。**压缩 3 个与 translate-model 1 个在本轮全量均绿，仅剩 2 个既有失败。** translate-model 全量由红转绿并非产品改动（本阶段未碰它），而是新增用例改变执行顺序/共享 settings 所致——再次坐实其“未定/非产品回归”判定。

`translate-model` 2×2（补齐第四格后仍不能贴“回归”标签）：

| | 单跑 | 全量 |
|---|---|---|
| baseline `c1bfd27` | FAIL | PASS（6/6） |
| HEAD `2770447` | PASS（6/6，干净环境） | FAIL（云翻译→聊天模型） |

- 四格呈对角分布，两种“非回归”解释都排除不了：HEAD 单跑 PASS 说明是全量里的污染方向变了（其他测试写了 settings），不是产品代码把“云翻译”改坏了。
- 按拍板：判「未定」，不贴回归、不 skip、暂不修。后续若确认是测试缺 setup → 只改测试补 setup（单独 commit），但补 setup 只让它确定化，**不等于确认“云翻译”是正确期望**（那是产品问题，单独记录）；若确认污染方向问题 → 记测试基础设施待办，不碰产品代码。

### 7.1 补数据（四项，随表冻结）

① **两端失败用例逐条清单 + “4→6”解释**（全部具名，含被 bun 汇总重列的行）：

| 用例 | baseline `c1bfd27` | HEAD `2770447` |
|---|---|---|
| 门禁：不许直接调 Bun.spawn（`proc-gate.test.ts`） | FAIL | FAIL |
| 知识分组不再暴露技能管理入口（`skills-navigation.test.ts`，ENOENT app-rail.tsx） | FAIL | FAIL |
| Electrobun devkit 未 prepare（cursor/filedrop，环境限制） | ERROR ×2 | — (PASS) |
| 压缩流水线 > 超窗压力 | — (PASS) | FAIL |
| 超窗重试 > 连续超窗 4 次后预算收紧 | — (PASS) | FAIL |
| 超窗重试 > 超窗压力解除后预算恢复 | — (PASS) | FAIL |
| 翻译专用模型 > 云端专用模型 | PASS（全量） | FAIL（见 2×2） |

- baseline 的 2 个非环境失败（门禁、知识分组）**在 HEAD 并未消失，全部仍在**，也延续到阶段③（全量/单跑均确定性 fail，已复核）——没有任何 commit 修掉它们，不是顺序依赖。它们**不是**环境失败；环境失败是另外那 2 个 Electrobun error。
- “4→6”的算术：baseline 4 = 2 具名 fail（门禁、知识分组）+ 2 环境 error；HEAD 6 = 6 具名 fail（门禁、知识分组 + 压缩 3 + 翻译 1）。净变化 = +4 具名（压缩 3 + 翻译 1）− 2 环境 error = +2。环境 error 的消失是取证环境差异（worktree junction 到未 prepare 的 node_modules），非代码修复。
- **澄清**：阶段③后全量剩 2 个 fail，正是这 2 个**非环境**既有失败（门禁、知识分组），不是“2 个环境失败”；环境失败在 HEAD 已经是 0。二者不可混。
- **统一命名（钉死，勿再漂移）**：这 2 个持续存在的失败此后一律称“门禁 + 知识分组”，确切身份为——① `proc-gate.test.ts` —「门禁：业务代码不许直接调 Bun.spawn / Bun.spawnSync（走 bun/proc.ts）」；② `skills-navigation.test.ts` —「知识分组不再暴露技能管理入口」（ENOENT `app-rail.tsx`）。“环境失败”仅指 baseline 独有的 2 个 Electrobun devkit error（HEAD 已为 0），绝不用来指这两个；“罗生门数字”正源于这种叫法漂移，故自此固定。

② **HEAD 多出的 8 个 skip**：全部在 `island-native-cursor.test.ts`，均为 darwin 平台用例（readCursorPoint ×3 / isMouseLeftDown ×3 / ensureWindowAboveMenuBar ×2）。源码 `const describeDarwin = process.platform === "darwin" ? describe : describe.skip`（该文件第 32 行）——Windows 上正常跳过，**不是用 skip 掩盖失败**。baseline 里这 8 条压根没出现，是因为该文件被 Electrobun error 中断、整个模块未加载；HEAD 里环境正常、模块加载成功才正确 skip。无新增 skip 掩盖任何失败。

③ **2 个环境错误**：均为 `error: Electrobun 2.x APIs come from the Hutch devkit, not node_modules`（`island-native-cursor.test.ts`、`island-native-filedrop.test.ts`），因 baseline worktree junction 到主 `node_modules`、该处未 `hutch electrobun prepare` 所致。**标注“环境限制”，不改 skip**，与产品代码无关。

④ **settings 污染落点**：`test-preload.ts` 用 `mkdtempSync(join(tmpdir(), "yanzhiti-test-<pid>-"))` 设 `YANZHITI_DATA_DIR` / `YANZHITI_DB_PATH`，`updateSettings()` 写盘到该**系统临时库**（非真实用户配置目录）——测试**没有**改开发者的真实配置。但 `--isolate` 只隔离 module registry、globalThis/process.env 共享（preload 源码注释明示），同一进程内多文件共享临时库，且全量跑留下 22436 个未清理的 `yanzhiti-test-*` 目录 → 跨文件 settings 污染成立。优先级：中等（测试基础设施），非用户数据事故。

### 7.2 方法论限制（必须随表阅读）

- **全量结果依赖执行顺序**：新增用例会改变其他用例结果；本次 baseline 5363 例 / HEAD 5489 例，差 **126 例**（HEAD 多出的测试文件如 doom-loop 系列本身改变执行序列与共享 settings 状态），跨版本全量对比**本身不是严格受控实验**。
- 因此“baseline 绿、HEAD 红”**不能直接当回归证据**——必须单跑复核（本表对 translate-model 正是这么做的，结果推翻了全量判定）。同理“全量绿”也不能直接当通过证据。
- 结论：本表的“判定”列是**当前最佳证据下的工作判定**，不是定论；任何据此的动作（转绿 / skip / 修产品）都需要单跑复核后再定。

判定小结：

- **3 个压缩回归**是本轮阶段③要转绿的目标（改完必须单跑 + 全量双向验证）。
- translate-model 判「未定、非产品回归」，不 skip、不修，登记两条待办（测试补 setup / 污染基础设施）。
- 2 个既有（Bun.spawn 门禁、app-rail.tsx 缺失）两端一致，不动。
- 1 组环境限制 error 仅 baseline 出现，不计入代码回归。

---

## 8. 阶段③实施记录（内容门控 + 设计观察）

### 8.1 改动与验证

- **改动**：`renderDeterministicTaskSummary()` 顶部加内容门控——整个台账无实质内容（无目标/验收/待办/决策结论）时返回 `""`；`agent.ts` 的 `ledgerText` 拼接改 `[workingState, stickySummary].filter(Boolean).join("\n\n")`，两者皆空则不注入。
- **约束落实**：①实质内容判定只认 goal/验收/todos/snapshot/loopLedger，`droppedCount`/`hasModelSummary` 仅措辞不算内容；任一存在则五段形状与今天完全一致（不做省略空段落）。②动手前 grep 全部调用点：生产仅 `agent.ts:3876` 一处（组合逻辑，已适配）；函数注释与一条“空输入返回非空抬头”测试是“依赖非空”的契约表达，已分别改写。③新增两条测试：空台账→空串、空台账+无压力→transform 原样放行。
- **尾巴2 复核（空段过滤语义 = (a)）**：`agent.ts` 的 `[workingState, stickySummary].filter(Boolean).join("\n\n")` 只过滤**顶层两段**是否为空串，绝不逐段过滤 stickySummary 内部五段——非空台账输出形状完全不变。测试证据：`renderDeterministicTaskSummary({ objective: "修复白屏" })`（只有 goal、无 todo）单跑通过，输出仍含 `## 已完成` + `（会话尚无任务清单）` 占位段、`## 关键结论与决策` + `（本段历史没有可确认的结论或错误证据）` 占位段（`agent-task-summary.test.ts` “仅 goal 无 todo”用例，15/15 绿）。
- **调用点普查结果**：全仓 grep `renderDeterministicTaskSummary` 生产调用点唯一（`agent.ts:3876`），无“可追加容器”依赖非空的调用点；测试文件内的引用均为断言，已同步改写。
- **双向验证**：单跑（compaction-pipeline 5/5、overflow-retry 3/3、task-summary 14/14）+ 全量（5441p/2f）均绿。typecheck 通过。
- **修复前→后**：压缩 3 用例 全量 FAIL→PASS；全量 fail 6→2；pass 5435→5441。

### 8.2 阶段 1/1.5 抽查（确认绿灯可信）

**抽查覆盖的 4 个文件（各用例数）**，单跑与全量逐文件计数比对：

| 文件 | 单跑 | 全量（HEAD 日志逐文件计数） | 一致 |
|---|---|---|---|
| `agent-doom-loop.real-fixture.test.ts` | 10 pass | 10 | ✓ |
| `agent-doom-loop-safety.test.ts` | 7 pass | 7 | ✓ |
| `agent-doom-loop-handoff.test.ts` | 8 pass | 8 | ✓ |
| `agent-task-summary.test.ts` | 13 pass（改前） | 13 | ✓ |
| **合计** | **38** | **38** | ✓ |

**38 / 83 / 93 的关系**（历史口径来自 COMMIT_MAP.md，非同一文件集合，不能互相背书）：

| 口径 | 时点 | 覆盖文件数 | 当前 HEAD 实测 |
|---|---|---|---|
| 抽查 38 | 本次 | 4 个（见上表，是 93 文件集合的**子集**，漏了 4 个老文件） | 38/38 绿 |
| 阶段1 83 | `61c777c` | 6 个（baseline 4 + safety + real-fixture） | 86/86 绿 |
| 阶段1.5 93 | `60529e2` | 7 个（阶段1 6 + handoff） | 94/94 绿 |
| 当前全量 doom-loop 相关 | 阶段③后 | 8 个（阶段1.5 7 + task-summary） | 108/108 绿 |

- 历史 83/93 是**当时时点**的分片口径；文件增补后当前同集合实测为 86 / 94，均全绿。38 只是 93 集合的子集，不能拿它给“93/93”背书。
- 另：4 个未抽查的老文件（`agent-doom-loop` / `agent-handoff` / `agent-summary-circuit` / `agent-working-state`）在 6/7/8 文件集合实测中已全部覆盖且全绿。

**结论（据实修订）**：抽查覆盖 4 个文件 38 例，与全量逐文件计数一致；并按历史文件集合补跑 6/7/8 文件（86/94/108）全绿。阶段 1/1.5 的绿灯在单跑与全量下均一致，不是顺序依赖造成的假绿。（不写“93/93 可信”——38 与 93 不是同一集合。）

### 8.3 设计观察（记录，不改代码）

- **`pressureDecay^overflow` 是正反馈**：超窗次数越多 → 预算压得越低（`budget = base/scale × pressureDecay^overflow`）→ 裁剪越狠 → 模型看到的历史越少 → 越容易忘记进度、更容易打转。这是“压缩自愈”机制里一个潜在的恶化回路，需与 doom-loop 闸门一起观察；本阶段不动。
- **窗口边界可能留下“没有结果的 toolCall”**：`compactMessages` 保证尾部至少 4 条、且尾部不以 `toolResult` 开头（会 shift 掉），因此裁剪后可能留下一条 `tool_call` 而其 `tool_result` 已被裁掉。对弱模型是已知干扰源（看到发了调用却没结果），本阶段不动。

### 8.4 已知问题（不在本次范围）

- **translate-model “云翻译 vs 聊天模型”**：属模型路由行为问题（云端专用模型在测试污染下的表现），见 §7 2×2 判「未定」。不修、不 skip；单跑干净环境为 6/6 绿。“云翻译”是否为正确期望本身是产品问题，单独记录，不在本次 doom-loop 范围。
