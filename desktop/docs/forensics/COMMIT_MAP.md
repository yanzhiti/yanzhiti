---
AIGC:
  Label: "1"
  ContentProducer: 001191340100MA8QP9WJ5400000
  ProduceID: 1c8207d0-d8c8-4aeb-8ef4-35f42720acf3:eea06de1-83f0-4209-9e79-36dc8fa2f215
  ReservedCode1: ""
  ContentPropagator: 001191340100MA8QP9WJ5400000
  PropagateID: 1c8207d0-d8c8-4aeb-8ef4-35f42720acf3:eea06de1-83f0-4209-9e79-36dc8fa2f215
  ReservedCode2: ""
---
# COMMIT_MAP — Doom-loop 修复提交归属图

> **约定（2026-12-05 立，以后照此办理）**：本文件不记录最新一条 commit 的 hash——文档 amend 会改写自身 hash，导致表内自引用过期。凡需同步 hash 收口（如 amend 后 255fa9f→bbc9647），**用独立 commit 处理**，表中只写倒数第二条及之前的稳定 hash；最新一条以 `git log` 为准。

生成时间：2026-12-05 22:30 GMT+0800（2c-①② + 文档修正后更新）
基准 tag：`doom-loop-fix-baseline-20261205`（指向 c1bfd27，阶段 0 固定现场；祖先与内容未变，hash 不变）
备份：`wip/pre-rebase`（指向原链顶 c903c69）+ 仓库外 `D:/loomy-backup/pre-rebase-c903c69.bundle`（50M，含全部 refs，校验完整）

## 0. rebase 收尾（阶段 ④）结果摘要

12 commit（rebase 前）→ **18 commit**（拆 60529e2 为 12a/12b、拆 21d28ce 为 (a)/(b)，各 +1）。`git diff wip/pre-rebase` = **EMPTY**（纯历史重排，内容零变化）。红集合 **3 → 2**：历史红 61c777c / 7858d2d 保留（缺常量 / 缺 connect-card），60529e2 的红经拆分消灭。全量复跑 5442 pass / 2 fail / 5492 例（较③列 5441/5491 恰 +1 例 +1 pass，来自 c903c69 尾巴新增的"仅 goal 无 todo"测试，与重排无关；fail 集合逐字一致）。

## 0.5 阶段 2a（检测器正确性，发布闸门前置）— 已完成

- `318c680`（docs）：修正重排措辞（hash 必变）+ 钉死两个既有失败的唯一叫法（门禁 `proc-gate.test.ts` / 知识分组 `skills-navigation.test.ts`）。
- `a6f0710`（fix）：三条判据一起做（共享状态机与接线）——① 工具结果变化=进展（合法轮询零误杀）；② 连续 todo 无状态变化判循环（不看措辞，堵换词抖动）；③ 最近 20 次 distinct loopKey≤2 abort（周期 2/3 + 换词抖动）；progressBaseline 高水位（仅 hfp 判真前滚）+ status 震荡测试；断言⑥①健康会话 doom=0、⑥②交接卡真实落库 messages.content 含文本。
  - **原子 commit 例外（有意，勿当先例）**：三判据共享同一状态机字段（streak/consecutiveTodoNoChange/stepsSinceProgress/detectorReported）与 observe() 接线，拆成多个 commit 会产生不可编译中间态（后一判据引用前一判据的字段/方法未定义），故一次提交。**允许条件：仅当拆分会产生不可编译中间态时才可合并**；已由后续纯重构 commit `9f5a7e8` 把五条判据拆成独立方法、恢复 bisect 能力（行为不变，探针核对）。
- **实测数字（a6f0710 端；相邻 commit 实测，非历史报告数字）**：805 段真实序列三判据全触发——**系统级首次 abort=idx37**（判据②）；**判据③首次触发 idx47（兜底位）**；整体首次 abort=idx37（不晚于 37）。合法轮询 + 健康会话两个负向 fixture **零误杀**。doom-loop 5 文件 **68→81 pass**：父 commit `318c680` 实测 68（4 文件），a6f0710 实测 69（4 文件，handoff +1）+ 12（新增 2a 文件）=81；增量 +13 = 2a 新增 12 + handoff 1。全量 5442→5455 pass / 5492→5505 例，fail 恒 2（门禁+知识分组），零新增回归；typecheck 干净。
  - **幻数更正**：旧报告写「68→89」，89 从未在任何实测/日志中出现（`full-2A.log` doom 5 文件分解 = 12+9+7+10+43 = 81），系笔误幻数。68 是父 commit 准确实测值，不是旧数。**权威口径以 68→81 为准。**
- **发布闸门**：2a 有条件通过（尾巴 2 曾为发布阻塞项，已修，见 §0.6）；未提前发布，故无需临时 shadow。

## 0.6 阶段 2a 六条尾巴（全部闭合）

- **尾巴 1 数字重测**：见上，68→81（相邻 commit 父/子实测 + 全量日志分解交叉核对），89 幻数已更正。
- **尾巴 2 发布阻塞项（已修）**：判据①的 `resultFingerprint` 曾被「固定参数 + nonce/时间戳返回」伪造进展，因 `resultProgress` 为真会清零 streak / consecutiveTodoNoChange / stepsSinceProgress（`agent-doom-loop.ts:511-513` 已查证），三个判据可被单一工具同时废掉、闸门恒开——**严重度加一档**（连唯一的 loopKey 主 streak 也被清，固定参数 + nonce 返回可永久逃逸全部判据）。三处修复：① `normalizeResultText()` 黑名单式剥离具名易变字段（nonce/request-id/trace-id/uuid/token/elapsed/duration/timestamp/ISO8601/13位epoch/裸耗时/UUID/长hex），**绝不剥离任意短数字**（「3 个文件」→「4 个文件」是语义进展，有单测钉住）；② nonce 反向测试在场；③ 805 段重放断言判据① progress=0。证据升级：`conv9_real_sequence.json` 回填 `resultText`（1093/1093，tool_call_id 关联 tool_end.output 直接取证），805 段恒 `Todo list updated (2/3 done).`、distinct=1、零易变字段。
- **尾巴 3 判据③如实记录**：权威口径写「判据③首次触发 idx47（兜底位）」，不笼统写「三判据均 ≤ idx37」；系统级首次 abort=idx37 达标即可。
- **尾巴 4 数据来源三级标注**：①直接取证（conv9 全部字段含 resultText）/ ②确定性推导（todo_write 模板，单测钉同参数同输出）/ ③纯构造（legal_polling_session.json、healthy_session.json，头部 meta 已标「非 app.log 重建」；真实轮询会话误杀率尚未验证）。
- **尾巴 5 原子例外 + 重构**：见 §0.5 例外说明与 commit `9f5a7e8`（纯重构拆方法 + Q3 双 Set 断言，行为逐字不变）。
- **尾巴 6 stageReported 去重键**：见 §0.7。

## 0.7 双 Set 去重机制语义（Q3 裁决：行为正确，不合并、不重构）

- `detectorReported = Set<"consecutive_todo"|"distinct_keys">`：**按判据独立上报**，判据②③各用自己的 key 去重、互不抢占 abort 事件；在真进展/换策略/段间被 `clear()`，故同一会话两段打转可各上报一次。
- `stageReported = Set<LoopStage>`：**有意共享 abort 级去重**，只吞路径 2（streak 分级 warn/block/abort）的重复上报；判据②③虽然也 `add("abort")`，但其上报守卫是 `detectorReported`，不受 stageReported 影响——取证信息不丢。
- 真实序列 replay 信号分布（1093 条，重构前后逐字一致已探针核对）：streak=4 / consecutive_todo=2 / distinct_keys=3，其中 stage=abort 共 5 条。Q3 断言（commit `9f5a7e8`）钉死②③各自发 abort、detector 不同、互不吞没。

## 1. 提交链（当前 main，57 个，从旧到新；以实测 `git log --oneline origin/main..HEAD` 为准）

| # | commit | 说明 | 归属 |
|---|---|---|---|
| 1-7 | d5233ee … c1bfd27 | 内置 Qwen4 / 上下文治理 / 端口 / 工具调用 / 外部实例 / 白屏自愈 / 成功重复熔断 | 阶段 0 及之前（基础设施，全绿） |
| 8 | `40a1ef1` | 阶段1.5取证材料 fixture+docs+.gitignore（9 文件 29022 行） | **12a**（原 60529e2 前半，前移到绿区） |
| 9 | `9bab109` | 补依赖模块 agent-task-summary/lm-studio（4 文件 780 行） | **(a)**（原 21d28ce 前半，前移到绿区） |
| 10 | `31e4275` | 阶段1 闸门增量状态机替换滑动窗口索引 bug | **阶段1**（原 61c777c，红：缺 3 常量） |
| 11 | `72a2ab6` | 阶段0前既有未提交改动（压缩/摘要/软目标等） | **旧改动**（原 7858d2d，红：缺 connect-card） |
| 12 | `23455cf` | 补 lm-studio-connect-card（2 文件 543 行） | **(b)**（原 21d28ce 后半，留在 7858d2d 后） |
| 13 | `fb580de` | 阶段1.5 交接卡强制落库 + hfp 死代码修正（4 文件 279 行） | **12b**（原 60529e2 后半） |
| 14 | `8931388` | 加 COMMIT_MAP 与 stage1-only 正反 patch | 取证文档 |
| 15 | `a240d04` | 补 COMMIT_MAP AIGC frontmatter + ignore agent 运行时目录 | ① 清理 |
| 16 | `10fdff6` | 全量测试权威对照表 + 方法论限制 | ② 取证 |
| 17 | `762f14f` | 常驻台账按内容门控注入，压缩 3 红转绿 | ③ Q4 修复 |
| 18 | `22cc705` | 补③三条尾巴 | 尾巴 |
| 19 | `97a492a` | rebase 收尾——提交链更新 + typecheck 前后对照表 + 历史红记录 | 取证文档（第 6 节链序曾漏记此条，已补） |
| 20 | `318c680` | 修正重排措辞 + 钉死两个失败唯一叫法 | 措辞清理 |
| 21 | `a6f0710` | 2a 检测器三判据 + 交接卡落库断言 | **阶段 2a**（发布闸门前置，有条件通过） |
| 22 | `3e6d791` | docs 记录 2a 完成 | 取证文档（第 6 节链尾方向曾写反，以此表为准） |
| 23 | `b8f455c` | 尾巴 2 主体：指纹归一化 + 真实结果取证 + 三级证据 | **2a 尾巴 2**（发布阻塞项已修） |
| 24 | `75bddcc` | step 日志记 resultFingerprint 哈希 | 可观测性小 commit |
| 25 | `9f5a7e8` | 纯重构拆判据方法 + Q3 双 Set 断言 | 纯重构（行为不变） |
| 26 | `6185e2a` | 尾巴闭合文档批：89→81 + 三级证据 + COMMIT_MAP 补齐 + 双 Set 语义 | 取证文档 |
| 27 | `ed3f412` | **2b**：任务运行级工具硬顶 200（唯一不依赖检测器信号的兜底）+ 独立 reason code + 交接卡双落库 + 前端任务级措辞 | **阶段 2b**（计数器/提醒/落库/四测） |
| 28 | `ce45b6c` | 查证项：续跑改走 onTurnBoundary 保 streak（不再 reset doom 状态） | 查证项独立修复 |
| 29 | `979e432` | 2b 决策批文档：模式三值 + N=10 + 默认值决定 + COMMIT_MAP 同步 | 取证文档 |
| 30 | `3f34c9c` | 确认项②补测：无豁免断言（exempt/is_error 都计数）2 例 | 测试补强 |
| 31 | `bbc9647`（amend 后，此前 255fa9f） | 形态5入册五形态清单 + F类普查 + 确认项①口径⑤待办 | 取证文档（hash 以 git log 为准） |
| 32 | `3491f7a` | COMMIT_MAP #31 hash 收口（独立 commit，见开头约定） | 元数据修正 |
| 33 | `2aac555` | **2c-①**：软目标词表补梳理/分析/理解等 + 三类验收测试（4 例） | **阶段 2c-①** |
| 34 | `8381098` | **2c-②**：摘要熔断半开探针可观测性（rawSummary 截断 + 探针事件 + 时序陷阱，6 例） | **阶段 2c-②** |
| 35 | `36e10d2` | 2c-③测试清理结论 + COMMIT_MAP 开头约定写入 + 形态2记录更正 + 空响应上限取证 | 取证文档（2c-③） |
| 36 | `597db07` | 2c-followup 补证据：用户实测 goal 逐字原文入软目标测试 + nudge 上限两条边界（+3 例） | 2c 补证据 |
| 37 | `acca1f4` | 用户 goal 断言补证据级别注释 + 两条真实 goal 断言强度统一 | 2c 收口测试 |
| 38 | `68590db` | 2c 收口文档：§8.1 口径 100→102 + §10 快照 + retryLimit=0 钉住 | 取证文档（2c 收口） |
| 39 | `5578d06` | P2 设计稿：软目标判据 / todo 外部证据 / 摘要熔断后策略（待拍板） | **P2 设计** |
| 40 | `fe2c395` | 归一化期望值旁补 canonicalContent 规则注释 | 2c 测试注释 |
| 41 | `cc9f3fe` | P2 设计稿补六条拍板约束 + D1–D8 拍板取值入表 | **P2 设计** |
| 42 | `90bf864` | **P2 IMPL-1**：完成证据门核心判定（纯函数 + 构造测试 12 例） | **P2 实现** |
| 43 | `681be94` | **P2 IMPL-2**：证据门接线 + UI 待确认派生 + 一次打断（9 例） | **P2 实现** |
| 44 | `67340ae` | **P2 IMPL-3**：D3 降级无应答状态机 + 独立 reason code（10 例） | **P2 实现** |
| 45 | `3873cee` | **P2 IMPL-4**：熔断后结构化摘要供给 + 空串回退（6 例） | **P2 实现** |
| 46 | `fe816de` | **P2 IMPL-5**：跨续跑形态5反向测试（必过，5 例） | **P2 实现** |
| 47 | `8c629cc` | P2 阶段收口文档：COMMIT_MAP 补 11 条链 + D9/D10 拍板 + 卫生债清单 + 权威数字 | 取证文档 |
| 48 | `3dd4686` | fixture 空手报告落档：七层判据 + turn_id 代码核实 + translate 计数 + 标题 47 | 取证文档 |
| 49 | `4ffdb14` | **P2 turn_id 落库第一步**：主轨迹按 assistant message 记轮次边界（实现 +18 测试） | **turn_id 第一步实现** |
| 50 | `46ecf94` | `.gitignore` 忽略用户本地量化工具目录 tools/（绝不并入 commit） | 元数据修正 |
| 51 | `d5f6fdd` | 接入 Strata q4_lite 为第 5 个本地推理引擎（9 文件，Qwen4 高吞吐；接入会话提交） | **接入会话**（非本助手） |
| 52 | `0818659` | turn_id 第一步收口：translate 第18次绿 + COMMIT_MAP 补至51 + 新旧数据分界 + 三端点口径 + C.4 基线 | 取证文档 |
| 53 | `378de1d` | P3 结论与 Strata 接入落档：P3 取消 / 接入摘要 / 概率红转 E / 注入案例待议 / reasoning 待议 / 补 #52 | 取证文档（平行会话） |
| 54 | `6eefaec` | `.gitignore` 收窄 `tools/` 为 `/tools/`（只锚定仓库根，不误伤子目录） | 元数据修正（平行会话） |
| 55 | `c22c664` | translate 概率红修复①：beforeEach 补齐 runTranslation 读取的全部 settings 键 | 测试修复（平行会话） |
| 56 | `988f7f6` | silence-detector 概率红修复：mulberry32 固定种子 PRNG + 每测试重置 | 测试修复（平行会话） |
| 57 | `74336fe` | translate 修复③：全量连跑「云端专用模型」记录残留污染收编（内容同主会话已核验的认领改动，blob 前缀 b404c0b） | 测试修复（平行会话创建，用户裁决收编） |
| — | `d5b217e` | 备份分支 wip/pre-split（不在 main 链上） | 阶段1.5 全量安全网 |
| — | `53241bf` | 保全分支 wip/2b-unreviewed（保全未审 2b 半成品，不在 main 链上） | 保全快照（内容已被 ed3f412 取代） |
| — | `37d6849` | 备份分支 wip/tail2-unreviewed（保全未审尾巴2半成品，不在 main 链上） | 保全快照 |

### 旧 hash → 新 hash 映射（rebase 重排）

| 旧 commit | 拆分/去向 | 新 commit |
|---|---|---|
| `60529e2`（13 文件 29301 行） | 拆 12a（9 文件 29022）+ 12b（4 文件 279） | `40a1ef1` + `fb580de` |
| `21d28ce`（6 文件 1323 行） | 拆 (a)（4 文件 780）+ (b)（2 文件 543） | `9bab109` + `23455cf` |
| `61c777c` | 内容与顺序原样（位置后移），hash 已更新 | `31e4275` |
| `7858d2d` | 内容与顺序原样（位置后移），hash 已更新 | `72a2ab6` |
| `5c4350f` | 内容与顺序原样，hash 已更新 | `8931388` |
| `2770447` ① | 内容与顺序原样，hash 已更新 | `a240d04` |
| `af015e1` ② | 内容与顺序原样，hash 已更新 | `10fdff6` |
| `068eb49` ③ | 内容与顺序原样，hash 已更新 | `762f14f` |
| `c903c69` 尾巴 | 内容与顺序原样，hash 已更新 | `22cc705` |
| 前 7 个（d5233ee…c1bfd27） | 未动 | hash 不变（含 baseline tag） |

## 2. typecheck 前后对照表（commit | 重排前 | 重排后 | 红因）

before = 重排前链实测；after = 重排后 18 commit 逐一实测（4 个新位置均实测，不采信预判）。

| commit（新） | 对应旧 | 重排前 typecheck | 重排后 typecheck | 红因（重排后） |
|---|---|---|---|---|
| d5233ee…c1bfd27（前 7） | 同 | 🟢 | 🟢 | — |
| `40a1ef1` 12a | 60529e2 前半 | 🔴（在原位，缺 3 模块） | **🟢** | 前移到 61c777c 前，绿区纯数据 |
| `9bab109` (a) | 21d28ce 前半 | 🟢 | **🟢** | 仅依赖 baseline 模块 |
| `31e4275` 61c777c | 61c777c | 🔴 | 🔴 | **缺 3 阈值常量** `PENDING_DOOM_LOOP_ABORT/WARN/BLOCK_THRESHOLD`（7858d2d 引入，在它之后）——历史红，与重排无关 |
| `72a2ab6` 7858d2d | 7858d2d | 🔴 | 🔴 | **缺 `./lm-studio-connect-card`**（(b) 在它之后）——历史红；缺口由 5 个锐化到 1 个 |
| `23455cf` (b) | 21d28ce 后半 | 🟢 | **🟢** | 7858d2d 之后，RPC 注册齐全 |
| `fb580de` 12b | 60529e2 后半 | 🔴（缺 a/b） | **🟢** | fixture(12a)+常量(7858d2d)+模块(a)(b) 全在前 |
| 8931388…22cc705（后 5） | 同 | 🟢 | 🟢 | — |

**结论**：红集合 3 → 2（消灭 60529e2）；触碰/新建的 4 个 commit（12a/(a)/(b)/12b）全部单独绿；无原绿 commit 转红；缺口种类未新增。

## 3. 历史红逐条记录（供 bisect 跳过，不要当重排失败）

| commit | 缺什么 | 为何与重排无关 |
|---|---|---|
| `31e4275`（阶段1） | 3 个阈值常量 `PENDING_DOOM_LOOP_ABORT/WARN/BLOCK_THRESHOLD` | 阶段1 提交时工作区是全的、commit 树是残的：它引用的常量由 7858d2d 引入，在它之后。这是提交时就存在的历史红，重排未改变其相对依赖（常量仍在它之后）。 |
| `72a2ab6`（旧改动） | `./lm-studio-connect-card` | 7858d2d 的 rpc/index.ts 引用 connect-card，而 connect-card 的模块在 21d28ce（拆后为 (b)），原本就在 7858d2d 之后。重排只是把缺口从 5 个锐化到 1 个，未新增缺口。 |

**将来可选（本轮不做）**：抽取那 3 个阈值常量为独立 commit 并放到 61c777c 之前，可让 61c777c 也转绿（红集合 2 → 1）。但要再拆 7858d2d，超出本次范围，记录备查。

## 4. 为什么绝对口径"每个 commit 单独绿"结构上不可能（记录在案）

曾考虑方案 (A)：让所有 18 个 commit 单独 typecheck 全绿。这**不是范围大小问题，是结构上的循环依赖**：7858d2d 要绿必须含 connect-card（rpc/index.ts 引用它），而 connect-card 要编译必须先有 7858d2d 的 rpc 注册（lmStudio* 方法）——二者成环。解开这个环只能**改写 7858d2d 的内容**（把 rpc 注册或 connect-card 挪进去），那会让"旧改动 = 7858d2d"这条审计记录失效。**记录在案的红优于标签说谎的绿**，故采用口径 (B)：最终 tip 绿 + 触碰的 4 个 commit 绿 + 不新增红 + 历史红逐条记录。

## 5. 61c777c（31e4275）的 hunk 归属（用户要求标注）

31e4275 整文件提交了 4 个文件，其中两个源码文件含**阶段 0 前的既有未提交改动**：

### `agent-doom-loop.ts`（相对 baseline c1bfd27 共 14 个 hunk）
- **约 12 个 hunk = 旧改动**（阶段 0 前就在工作区）：ProgressMark 接口、loopIdentityOf 双键判据、hasForwardProgress、stageReported/ledger、软目标正则、doomLoopBreakPrompt/loopCorrectionPrompt 的 A/B/C1 增强等。
- **约 2 个 hunk = 阶段 1 本阶段**：DoomLoopTracker 增量状态机（三字段 + observe + checkPattern 路径2 改用 streak）、doomLoopMode 解耦模型名、canonicalContent 归一化。
- 注：旧改动与阶段1在同一文件、无法文件级拆分（史实如此，用户已确认整文件提交）。

### `agent-model-tier.ts`（相对 baseline 共 3 个 hunk）
- baseline 与阶段 0 快照 sha 完全相同（302a577c）→ **此文件无阶段0前旧改动**，全部 3 个 hunk 均为阶段 1（`inferParamTierFromLabel` + detectModelTier 调用 + 注释）。归属干净。

### 2 个新增测试文件
- `agent-doom-loop.real-fixture.test.ts`、`agent-doom-loop-safety.test.ts`：纯阶段 1，归属干净。

## 6. 纯阶段 1 patch（stage1-only）

由于 61c777c 里 agent-doom-loop.ts 夹带旧改动，提供从「阶段 0 快照（旧改动态）→ 61c777c（旧+阶段1）」提取的**纯阶段 1 增量**：

- `docs/forensics/patches/stage1-only.forward.patch`：459 行、12 hunks、2 文件（agent-doom-loop.ts + agent-model-tier.ts）。已验证可应用到阶段 0 快照态（git apply --check exit=0）。
- `docs/forensics/patches/stage1-only.reverse.patch`：同一份内容，配合 `git apply -R` 使用即可回退阶段 1（保留旧改动）。

**注**：patch 内 `index 61963ff..d8b87ba` 等是**文件 blob hash**（内容 hash），非 commit hash；rebase 未改变这些文件内容，patch 依旧有效，**不重新生成**。patch 基于的旧 commit 名（61c777c）仅为历史出处标注，对应新链 31e4275。

用法：
```bash
git apply docs/forensics/patches/stage1-only.forward.patch       # 应用纯阶段1
git apply -R docs/forensics/patches/stage1-only.forward.patch    # 回退纯阶段1（保留旧改动）
```

## 7. 验证记录

- **阶段1**（31e4275）：83/83 相关测试绿（含 idx37 abort、streak 6/12/72/472）；typecheck 因历史缺常量红（见 §3）。
- **阶段1.5**（12a `40a1ef1` + 12b `fb580de`）：93/93 相关测试绿（含交接卡持久化 8 项）。
- **红测试判定以 `BASELINE.md` §7 的【权威全量对照表】为唯一依据**，本文件不再重复记数字。旧记录中的"2 / 3 / 5 / 6 个失败"及归属全部作废（不同环境 / 命令，不可比）。
- **rebase 后全量复跑**：`D:/loomy-test-logs/full-STAGE4.log`，5442 pass / 48 skip / 2 fail / 5492 例；fail = 门禁 + 知识分组（2 个既有），与③列 fail 集合一致。

- **2b 阶段全量（相邻 commit 实测，本轮命令 `bun run test`）**：`6185e2a` 端 5510 例 / 5460 pass / 48 skip / 2 fail → `ed3f412`（2b）端 **5520 例 / 5470 pass / 48 skip / 2 fail**（+10 例 = 新增 `agent-tool-budget.test.ts` 10 例；fail 恒 2 = 门禁 + 知识分组，单跑复核与改动无关）→ `ce45b6c`（查证项修复）端 **5524 例 / 5474 pass / 48 skip / 2 fail**（+4 例 = `agent-doom-loop-continuation.test.ts`，doom-loop 7 文件单跑 100/100，typecheck 干净）。三个端点均为相邻 commit 实测、同命令 `bun run test`，fail 恒 2（门禁 + 知识分组）。详细决策见 `RELEASE-DECISIONS.md` §4。

## 8. 工作区状态（2b + 查证项修复 + 文档批后更新）

- rebase 收尾时：`git diff wip/pre-rebase` = EMPTY（纯历史重排证明）；main HEAD 当时与 wip/pre-rebase 内容字节级一致。backup bundle 在仓库外。
- 2a 尾巴阶段新增 4 个 commit：`b8f455c` / `75bddcc` / `9f5a7e8` / `6185e2a`（文档批）。未 push。
- **2b 阶段新增 3 个 commit**：`ed3f412`（2b 主体）/ `ce45b6c`（查证项：续跑改走 onTurnBoundary 保 streak）/ `979e432`（决策批文档）。
- **验收后新增 2 个 commit**：`3f34c9c`（确认项②补无豁免断言 2 例）/ 本批文档（形态5入册+F类普查+确认项口径，hash 经 amend 以 git log 为准）。合计 main 31 commit（26 旧 + 27~31），未 push。权威决策文本见 `RELEASE-DECISIONS.md`。
- 保全分支：`wip/tail2-unreviewed`（`37d6849`，尾巴2 半成品快照，已被 b8f455c 取代）；`wip/2b-unreviewed`（`53241bf`，2b 半成品快照，已被 ed3f412 取代）。均不在 main 链上，仅作历史快照。
- 模式取值 / 发布标准 / 默认值决定的权威文本见 `docs/forensics/RELEASE-DECISIONS.md`，本文件不重复。
- **不 force push**：当前全部 commit 未 push，如需整理仍在 rebase 允许范围；已 push 则只标注不强推。

## 9. turn_id 第一步收口（#49 `4ffdb14` / #50 `46ecf94`，接入 commit `d5f6fdd` 之后）

- **接入 commit `d5f6fdd`（#51）不属于本助手**：9 个源码文件（shared/engines.ts、bun/runtimes/strata.ts 新、runtimes/index.ts、db/settings.ts、setup-env.ts、benchmark.ts、local-models-screen.tsx、local-flow.tsx、shared/i18n.ts），端口 18011，Strata 第 5 引擎；`git show --stat` 恰 9 文件、无 tools//models 路径、无删除、无 .test 文件。不修改、不 revert、不 commit。
- **「三端点」口径发现（如实记）**：验收口径里的「typecheck 三端点」实为**同一份 tsconfig（`tsc --noEmit`）的三条命令入口**——根 `bun run typecheck`（turbo run typecheck）/ `bun run --cwd apps/studio typecheck` / `bunx tsc --noEmit -p apps/studio/tsconfig.json`。turbo 仅覆盖 `yanzhiti-desk05` 一包（`packages/*` 为空），三条解析到同一编译动作、结果等价（均 EXIT=0）；冗余但无害。口径保留三条命令不变，与历史「三个 commit 版本端点」用法区分——本轮按三条命令查。
- **C.4 全量基线（接入 commit `d5f6fdd` 端，干净环境、serve 已停）**：**5599 / 5549 pass / 48 skip / 2 fail**（5599−5549−48−2=0）；总数与 P2 收口 5581 差 +18 = `4ffdb14` 的 +18 测试，`46ecf94`/`d5f6fdd` 未新增测试。fail 恒 2（门禁 + 知识分组），translate 本次 6/6 绿，doom 7 文件套件 102/0（43+17+4+9+7+12+10，含 `agent-tool-budget.test.ts`）。接入 9 文件未引入新红。
- **旧 hash→新 hash 映射/历史红**：见 §「旧 hash → 新 hash 映射」与 §3，未随本批改动。

## 10. E 阶段概率红清理收口（#53–#57 + 本收口 #58）

### 10.1 E-d 验收表（基线 `74336fe`=#57，干净环境 serve 两层全停，每轮跑前核对 HEAD=74336fe 且 porcelain 空）

| 轮次 | 总数 | pass | skip | fail | translate-model | silence-detector | doom 7 文件 | clipboard（非两文件，观察项） |
|---|---|---|---|---|---|---|---|---|
| 1 | 5599 | 5549 | 48 | 2 | 6/6 绿 | 8/8 绿 | 102/0 | 无红 |
| 2 | 5599 | 5544 | 48 | 7 | 6/6 绿 | 8/8 绿 | 102/0 | 5 红（Set-Clipboard ExternalException，单跑×2 复核 10/10 绿） |
| 3 | 5599 | 5549 | 48 | 2 | 6/6 绿 | 8/8 绿 | 102/0 | 无红 |
| 4 | 5599 | 5549 | 48 | 2 | 6/6 绿 | 8/8 绿 | 102/0 | 无红 |
| 5 | 5599 | 5544 | 48 | 7 | 6/6 绿 | 8/8 绿 | 102/0 | 5 红（同上；单跑×2 复核 5/5 红、12.4s，疑系统剪贴板被持续占用） |

- **核心判据**：两文件（translate + silence-detector）**5 次全绿**；doom 恒 102/0；skip 恒 48；fail=2 为门禁+知识分组、fail=7 多出的 5 例全是 clipboard。未触发「两文件有红即停」条件。
- **自洽**：每轮 5599−pass−48−fail=0（5549+48+2 / 5544+48+7 均闭合）。
- **clipboard 观察（环境概率红，与 E 修复无因果、不在两文件范围）**：错误原文 `Set-Clipboard : 所请求的剪贴板操作失败 … ExternalException`；第 2 次单跑 ×2 全绿（10/10，1.62s）证明非确定性红；第 5 次单跑 ×2 转 5/5 红（12.4s）提示系统剪贴板资源被占用（并发/外部程序持锁），如实记录、不归因、不改测试。

### 10.2 修复前后对照

**translate-model「翻译专用模型」（云翻译 vs 聊天模型）**

- **修复前**：历史台账累计约 **18 次单跑 7 红 11 绿**（17 次 7 红 10 绿 + 第 18 次绿）；**台账终止点 = `74336fe`（#57）**，此后不再计数。
- **根因两层、修复分三次落地**：E1 `c22c664` 补 settings 键（`SERVER_CTX_SIZE`/`VLLM_API_KEY`）只解决「窗口不足 early-return」向量，**单独不完整**；修复③ `74336fe` 补齐「记录残留」向量（`--isolate` 只隔离 module registry、不隔离同进程共享磁盘库）。
- **复现记录（引用 `74336fe` commit message）**：「test(translate): 修复③——全量连跑「云端专用模型」记录残留污染收编」；注释原文：「修复②：清 translation_records 表——全量连跑复现「云端专用模型」用例的 records[0]?.model 期望「云翻译」实收「聊天模型」：前序用例写入的记录残留在磁盘临时库（--isolate 只隔离 module registry、不隔离同进程共享的磁盘库）。」
- **修复后**：E-d 5 次验收 translate 全部 6/6 绿。

**silence-detector「模型优于单一 RMS 阈值基线（含边界样本）」**

- **修复前**：`Math.random()` 生成语音样本、统计断言，概率红（既有复现脚本放开种子 300 轮 → 1 红 `modelCorrect=189<190` 阈值）。
- **修复后**：`988f7f6`（#56）换成 mulberry32 固定种子（seed=42）+ 每测试 `beforeEach` 重置 RAND，输入样本确定可复现；断言（`toBeGreaterThan` baseline / `>= total-10`）未动、不减语义。E-d 5 次验收全部 8/8 绿。

### 10.3 口径更正与时间线

- **第 18 次归属更正**：第 18 次 = 另一会话在 `d5f6fdd` 上的**修复前**全量（已入 D1 §9），非本轮；本助手 15:39 那次全量（5599/5549/48/2）实为**含修复②脏树预跑**（当时工作区有未提交改动，见 10.4），**不计入验收账**。
- **修复编号并存**：代码注释写「修复②」（文件内家族编号：①settings 键、②记录清理），commit 标题写「修复③」（E 线 commit 序号：#55 ①、#56 silence、#57 记录清理），两种编号并存、**以 commit 标题为准**，不改代码。

### 10.4 过程事件：平行会话三次干预（如实记）

1. **14:46–15:04**：五个 commit（`0818659`/`378de1d`/`6eefaec`/`c22c664`/`988f7f6`）由另一会话创建；主会话逐项核验内容后由用户裁决认可（不 reset / rebase / 重做）。
2. **15:24**：工作区出现未提交改动 `translate-model.test.ts`（修复②：两个 import + `db.delete(translationRecords).run()`），触发新增护栏，主会话停下报告、未碰该改动。
3. **16:05:40**：该改动被平行会话自行 commit 为 `74336fe`（并删除临时日志），HEAD 再次非主会话操作而移动、再次触发护栏；用户裁决收编为 #57（blob 前缀 `b404c0b` 与已核验改动一致即证）。
- **流程教训**：同一时间只允许一个驱动会话操作本仓库，避免 HEAD 异动与工作区竞态。

### 10.5 命名债（交叉引用，不改测试）

- 测试名「删除会话时清理 activeTurnIds」名不副实（断言仅核 `toContain("activeTurnIds.delete(conversationId)")`）；实际 `finally` 随每轮 `runAgentTurn` 无条件执行、非仅删会话。详见 `RELEASE-DECISIONS.md` §11.2，如实记录、不改测试。
