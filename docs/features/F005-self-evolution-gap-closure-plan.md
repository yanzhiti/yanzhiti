---
feature_ids: [F005]
related_features: []
topics: [self-evolution, verification, mutation-testing, knowledge-reuse, roadmap]
doc_kind: spec
created: 2027-01-02
---

# F005: 自进化缺口收敛方案（验证器自检 · 门禁前置 · 知识复用）

> Status: proposed | Owner: WorkBuddy
> 来源：2026-12 至 2027-01-02 多轮真实长跑观测（Qwen4 / Cascade-3 对照）、fast gate 1279 例伪改进案例复盘、OpenAI 19,125 页数学手稿案例调研。

## 1. 摘要

当前自进化循环能产出真实采纳（2027-01-02 窗口 72 轮 / 3 个有效采纳），但也暴露出系统性的质量与效率缺口：**验证器不自检、门禁后置空烧算力、frozen 复核门无判别力、知识只写不读、能力只堆不用**。本方案把已确认的 8 类缺口收敛为 10 个可独立验收的改造项，按「阻断伪改进 → 门禁与预算前置 → 知识复用复利 → 探索上限提升」分四阶段推进。

核心原则：

1. **验证器必须比生成器更严格**：测试全绿不等于行为正确，需独立审计与变异充分性证明。
2. **先预检、再花算力**：确定性门禁（限速、冷却、黑名单）在调用 LLM 前短路。
3. **被采纳的成果必须可复用**：写入知识库要能被下一轮读回，能力产出要带消费者与测试。
4. **只认有效采纳**：会计口径以「采纳且 7 天内未被回滚 / 未被判空洞」为准，不再把门禁放水的通过量当产出。

## 2. 现状基线与外部参照

### 2.1 本地实测基线（2027-01-02）

| 窗口 | 模型 | 轮次 | 每轮耗时 | 外科尝试 | 有效采纳 | 门禁/回滚 |
|---|---|---|---|---|---|---|
| 11:22–12:51（90min） | Qwen4-35B-A3B + MTP | 72（664→737） | ~75s | 20 | **3**（cost_tracker、meta_learning_loop、vulkan_server） | 12 门禁拒绝（M-RATE-LIMIT 9 为主）+ 5 fitness 回滚 |
| Cascade-3 40min 窗口 | Cascade-3-30B-A3B | 23（642→664） | 103s | 6 | **0 有效**（唯一「采纳」复核为伪改进并回滚） | 5 门禁拒绝 |

关键样本：

- **伪改进漏检（Cascade-3）**：`feature_proposal.py` 删除 98 行 `_apply_consumer_capabilities` 能力接线函数，替换为带 `self` 的错位方法；调用点传入 `(tasks, digest, targets)` 触发 `AttributeError: 'list' object has no attribute '_consumer_capabilities'`，被外层 `except` 吞掉，`_synthesized_intents` 恒返回 `[]`。但 fast gate 1279 用例、frozen 13/13、heldout 790/790 全绿。已备份 `.trash/2027-01-02/feature_proposal.cascade_adopted.py` 并从 HEAD 还原。
- **瞬时门空烧**：Qwen4 窗口 20 次外科尝试中 9 次被 `M-RATE-LIMIT` 拒绝；`_surgical_improve_file` 先调 LLM 生成完整新文件，再进入 `SourceEvolution._modify_source` → `MetaEvolutionGate.evaluate` 才检查限速，整轮 LLM 算力白烧。
- **frozen 复核无判别力**：`tests/unit/frozen_holdout/test_frozen_contracts.py` 仅 1 个文件、13 个用例（184 行），本轮 3 次采纳与回滚记录里 frozen 裁决均为 NEUTRAL。
- **孤儿能力堆积**：一次 `sweep_orphan_tests` 触发把约 1700 个历史能力/测试文件移入 `features/_quarantine/` 与 `_quarantine_tests/`（11 项跟踪文件显示为删除）；现存 `features/*.py` 94 个、`evolved_features/*.py` 78 个。
- **存储/环境支撑项（已处理，不作为本方案主体）**：`.git/info/exclude` 忽略 `.trash/`、隔离区、运行期目录后 `git add -A` 干跑 27s→0.16s；C 盘 Temp 清理释放 5.19GB；Cascade-3 权重删除释放 18.16GB。

### 2.2 外部参照（已核实，2027-01-02）

- `openai/math` 于 2026-12-31 提交 55 篇手稿；family 389「The arithmetic tensor curve」39 篇 = 29 篇编号 + 10 篇配套，合计 **19,125 页**。MIT 的 Andrew Sutherland 于 2027-01-01 用 Lean v4.34.1 + Mathlib 跑通 11 个 comparator challenges，**88/88 通过**（仅用 `propext / Classical.choice / Quot.sound` 三条公理）。
- **边界**：手稿未经同行评审，OpenAI 自称 raw research data；全库 821 篇 / 386 family，约 **42%** 主结果有 Lean 形式化；Lean 检查的是 **OpenAI 自己写的挑战命题文件**，命题陈述本身未经审计。**「RLVR + 测试时间定律 + 多智能体科研院所」是中文媒体事后归纳**；官方披露的是约 3 小时 ChatGPT Pro 等效算力 / 题（共试约 4000 题）、单模型 + Lean；约 1 万个并发的智能体出自 2026-09 的 Navier–Stokes 项目，并非这批手稿的产线。
- **对我们的启发**：①「检查器通过」的前提是「命题没被偷换」；②验证器必须比生成器更严格（中间门不能最松）；③算力随难度弹性分配；④价值在「前期成果被后期复用」的复利，而不在堆量。

## 3. 缺口清单

| ID | 缺口 | 证据 | 影响 | 对应改造 |
|---|---|---|---|---|
| G1 | 验证器不自检：测试通过 ≠ 语义正确；删函数、换签名、异常被 `except` 吞掉仍全绿 | Cascade `feature_proposal.py` 伪改进通过 1279 + 790 用例 | 伪改进可被当作净采纳，污染进化方向 | F005-1 |
| G2 | 缺测试充分性度量：不知道测试是否真在检查改动语义 | 伪改进的调用点从未被测试覆盖 | 空心化不可见 | F005-2 |
| G3 | frozen 复核门形同虚设：13 用例 / 1 文件，恒 NEUTRAL | `fitness_judge.py:222` 指向 `tests/unit/frozen_holdout`，仅 13 用例 | fast 与 heldout 之间缺少有效中门 | F005-4 |
| G4 | 确定性门禁后置：限速等拒绝发生在 LLM 生成之后 | 窗口内 9 次 `M-RATE-LIMIT` 白跑整轮；`_surgical_improve_file`（`llm_rsi.py:4608`）先生成后 `_modify_source` → `source_evolution.py:1408` 才 `meta_gate.evaluate` | 算力浪费约 45% 尝试；瞬态失败污染目标失败计数 | F005-3 |
| G5 | 算力不随难度分配：固定预算、固定重试节奏 | 失败账本已有 `target_count` / `should_escalate` / `strategy_counts`，但未与提案尝试次数、上下文预算、策略切换联动 | 难目标反复低质重试，简单目标过度消耗 | F005-5 |
| G6 | 缺统一且诚实的效率度量 | 历史报告只数轮次与采纳次数；Cascade「1/1 采纳」实为伪改进；此前优化测的是缓存命中的速度 | 决策基于失真数据 | F005-6 |
| G7 | 知识只写不读、能力只堆不用 | 1708 个孤儿被隔离；94 个能力文件 / 78 个测试；`KnowledgeInjector` 有预置论文知识但缺「采纳→沉淀→召回→归因」闭环 | 前期成果无法复利，仓库膨胀 | F005-7、F005-8 |
| G8 | 探索串行、缺抽象沉淀 | 生产 `LLAMA_ARG_N_PARALLEL=1`；4 并发总吞吐实测 30.39 vs 单路 25.70 t/s（+18%）未被利用；能力平铺无 family/抽象层 | 探索上限受限，重复模式无法提炼 | F005-8、F005-9、F005-10 |

## 4. 目标闭环设计

```
             ┌──────────────────────────── 预检前置（P0-3）──────────────────────────┐
             │  target 选择 → precheck（限速/冷却/黑名单/饱和）→ 通过才调 LLM            │
             └───────────────────────────────────────────────────────────────────────┘
                                          ↓
  反思/选目标 → 提案生成 → 候选 diff
                                ↓
                 ┌── 声明-契约审计（P0-1）: 删符号/签名/调用点/异常吞咽/空壳 ──┐
                 │            ↓ 通过才进入测试门                                │
                 │   变异充分性（P0-2）: 改动函数注入变异，测试须杀死 ≥50%       │
                 └───────────────────────────────────────────────────────────┘
                                ↓
            fast gate（现有）→ frozen 复核（P1-4，扩容后应有判别力）→ heldout（现有）
                                ↓ 采纳
             难点自适应预算反馈（P1-5） + 经验沉淀（P2-8） + 复用/抽象（P2-7）
                                ↓
              统一评分卡（P1-6）：effective adoptions/h、门禁分布、WL 浪费率、复用率
```

设计约束（硬性）：
- 上述新增门全部 **纯本地、确定性优先**（AST / 子进程 pytest / 文件系统），失败直接降级为拒绝并写入 `FailureLedger`，不抛异常外泄。
- 不改变现有 12 门与三级裁决的基本语义；新增门作为 **fast 之前的预门** 或 **采纳裁决的附加条件**，默认开启可用开关回退（`YZT_STATEMENT_AUDIT=1`、`YZT_MUTATION_ADEQUACY=1`）。
- 保持「裁判不可自改」：新增门本身、frozen 契约集、变异算子清单加入 `_SELF_MODIFY_BLOCKLIST` 与宪法门保护。

## 5. 分阶段实施

### P0 — 阻断伪改进（先止血，优先做）

#### F005-1 声明-契约审计门（`statement_audit`）

- **新增文件**：`backend/auto_evolve/engine/statement_audit.py`
- **接口**：`audit_candidate(rel_path, old_src, new_src, description, project_root=".") -> AuditReport`
  - `AuditReport(violations: list[Violation], passed: bool)`，`Violation(rule_id, detail, evidence)`。
- **规则**（AST 级，不依赖 LLM 自述）：
  1. `M-DELETED-SYMBOL`: 删除/重命名顶层函数或方法后，全仓 AST 搜索到残留调用点（排除 `__pycache__`、tests 中的定向用例）。
  2. `M-CALLSITE-MISMATCH`: 函数签名（参数名/个数/默认值差异，含 `self` 有无）变化，与全仓调用点不兼容。
  3. `M-EXCEPT-SWALLOW`: 新增/修改 `try/except` 捕获范围含 `AttributeError`、`TypeError`、`NameError` 等实现错误，且 except 体无 `raise`、无日志、无显式失败返回值。
  4. `M-HOLLOWING`（加强）: 被改函数所有路径恒返回常量/空容器/None，或删除原返回值后补一个常量。
  5. `M-CLAIM-UNFULFILLED`（补强）：`description` 中「新增/支持/返回/校验/重试/缓存」等承诺，diff 新增 AST 节点中必须存在对应结构；否则拒绝。
- **接线**：`source_evolution._modify_source` 在 fast gate 之前调用（或由 `rsi_loop` 对外科候选统一调用）；同类门在 `AgentSourceEvolutionExecutor` 的架构编辑路径同样生效。失败写入失败账本并直接返回拒绝原因，不进入 pytest 阶段。
- **验收**：
  - `tests/unit/auto_evolve/test_statement_audit.py` 覆盖 5 条规则各 1 正 1 反。
  - 回归样例：以 `.trash/2027-01-02/feature_proposal.cascade_adopted.py` 与 HEAD 的 diff 作为输入，必须报 `M-DELETED-SYMBOL` 或 `M-CALLSITE-MISMATCH`（红）。
  - 当轮 3 个真采纳（`cost_tracker.py`、`meta_learning_loop.py`、`vulkan_server.py`）的历史 diff 必须 0 违规（绿）。

#### F005-2 变异充分性门（`mutation_adequacy`）

- **新增文件**：`backend/auto_evolve/engine/mutation_adequacy.py`
- **接口**：`assess(changed_files, test_targets, max_mutants=3, per_mutant_timeout=60) -> MutationReport(killed, survived, score, details)`
- **变异算子**（最小集，AST）：① 条件取反（`==`↔`!=`、`<`↔`<=`、`and`↔`or`）；② `return expr` → `return None`；③ 删除一次函数调用（语句级，仅限有副作用或返回值被使用的调用）；④ 边界常量 +1/-1。仅对本次 diff 触及的函数/方法生成变异体。
- **成本护栏**：只跑与改动文件对应的测试文件（`tests/unit/auto_evolve/` 及 `evolved_features/` 中按文件名/引用匹配），单候选总预算 ≤ 90s；超时记 `survived` 并降级为 `score=0`。纯注释/文档/字符串常量改动豁免。
- **门规则**：`killed == 0` 且存在可测变异 → 拒绝 `M-MUTATION-SURVIVED`；含控制流改动的候选 `score < 0.5` → 拒绝；否则记录指标放行。
- **接线**：在 F005-1 之后、fast gate 之前执行；结果写入 `evolution_log` 便于仪表盘统计 kill rate。
- **验收**：
  - 单元测试使用一个已知「测试全绿但语义空心」的玩具模块，必须被拒。
  - Cascade 伪改进样例的 `feature_proposal` 相关测试至少 1 个变异存活（红）。
  - 3 个真采纳样例 `score >= 0.5`（绿）；总耗时增量 ≤ 每候选 90s。

#### F005-3 门禁前置预检（`preproposal_preflight`）

- **改动文件**：`backend/auto_evolve/engine/meta_evolution_gate.py`、`llm_rsi.py`、`rsi_loop.py`（最小侵入）。
- **新增只读接口**：`MetaEvolutionGate.precheck(target, kind="modify_source") -> PrecheckResult(ok, rule_id, wait_sec, reason)`，**不消费配额、不写账本**。覆盖：最小间隔（`M-RATE-LIMIT`）、每日上限、`M-CONSTITUTION` 黑名单路径、目标饱和/冷却。
- **接线点**：
  - `_surgical_improve_file` 入口（`llm_rsi.py:4608`）调用 `precheck`，不通过直接返回 `skipped_precheck`（含 `wait_sec`），不调用 `agent_ex._surgical_edit_file`，不进入 `_modify_source`。
  - `rsi_loop` 的目标选择/提案队列生成阶段同样先过滤一轮，避免整轮反思为注定被拒绝的目标服务。
- **瞬态门不计失败**：`failure_signature.TRANSIENT_GATES`（含 `M-RATE-LIMIT`）的拒绝不写入 `FailureLedger.target_count`，仅记录 `transient_wait`；避免目标被错误抬升难度或冷却。
- **验收**：
  - 回放今日 Qwen4 日志：20 次尝试中 9 次 `M-RATE-LIMIT` 必须在预检阶段拦截（LLM 调用数减少 ≥ 9）。
  - 单测验证 `precheck` 调用前后 `meta_evolution_gate` 的配额/时间戳状态不变。
  - 长跑 2 小时内 `M-RATE-LIMIT` 到达 LLM 的比例 = 0。

### P0.5 — 二阶元自进化：让它自己发现缺口（v1.1 已接进 daemon）

> 2027-01-02 落地 v1：`backend/auto_evolve/engine/meta_finding_ledger.py`、`backend/auto_evolve/engine/self_audit.py`，测试 `backend/tests/unit/auto_evolve/test_self_audit.py`。只读审计，不改任何源码/测试/裁判。
> 2027-01-02 落地 v1.1（接入）：`rsi_loop.py` 每 N 轮（`YZT_SELF_AUDIT_EVERY`，默认 10）后台跑自审并写账本；`meta_proposal.py` 用确定性模板把元发现转成**待人工审批**的元提案（`meta_proposals.jsonl` / `meta_proposals_latest.json` / `meta_proposal_decisions.jsonl`，永不自动应用）；`llm_rsi.py` 反思提示词自动注入最近一次元发现并明确裁判红线（禁止对受保护文件生成修改建议）。测试 `test_self_audit_integration.py` + 原自审测试共 51 passed。

- **为什么**：一阶循环只从 `failure_ledger` 找目标，验证器漏检时它看到的是「全绿成功」；验证器本身又在 `_SELF_MODIFY_BLOCKLIST` / 宪法门保护下不可自改。所以缺口必须由**二阶自审**发现：把验证系统自身当被审计对象，产出 `MetaFinding`（元缺陷）进独立账本，而不是混进业务失败记录。
- **机制**：`run_self_audit(backend_root, log_path=…, since=…)` 解析 daemon 日志的一阶尝试与 frozen 裁决 + 静态扫描仓库，产出发现写入 `meta_findings.jsonl`（同 `finding_id` 去重）与 `meta_findings_latest.json` 快照；CLI：`python -m auto_evolve.engine.self_audit --backend-root … --log … --since … --data-dir …`。
- **v1 检测器**（阈值全部可配、单测覆盖）：`A-FROZEN-UNDERPOWERED`、`A-TRANSIENT-GATE-WASTE`、`A-PROTECTED-TARGET-WASTE`、`A-UNTESTED-CRITICAL-PATH`、`A-UNCONSUMED-CAPABILITIES`、`A-QUARANTINE-PILEUP`。
- **首轮实测**（2027-01-02 13:37，since 11:22:08，33 次尝试，0 检测器异常）：自产生 6 条发现——
  - frozen：1 文件 / 13 用例，近期 5 次裁决全 NEUTRAL、覆盖仅 13 用例；
  - 能力：64 个结晶能力仅 1 个被引擎引用（1.6%）；隔离区 2254 文件 / 20 测试；
  - 测试空白：4 个关键模块 137 个函数从未出现在测试中（含 `feature_proposal._apply_consumer_capabilities`）；
  - 宪法保护目标被反复选中：10/33 次尝试（30%）注定被拒（`meta_evolution_gate.py`、`patch_integrity_gate.py` 各 5 次）；
  - 瞬态门浪费：`M-RATE-LIMIT` 3/33（9%）在 LLM 生成后才拒绝。
- **v1.1 已接入实测**（2027-01-02 14:19，round 805）：daemon 在 round=805 触发 `[SelfAudit] findings=4`；随后反思日志出现 `[元发现] 注入 4 条: A-FROZEN-UNDERPOWERED:high | A-UNCONSUMED-CAPABILITIES:high | A-UNTESTED-CRITICAL-PATH:high | A-QUARANTINE-PILEUP:medium`，该轮产出的弱点直接包含元发现对应项（`capability_consumption_gap`、`critical_path_untested`、`evolution_loop_divergence`），首位为 `capability_consumption_gap`。元发现账本与 6 条待审批元提案写入 `backend/auto_evolve/engine/data/`（该目录被 `backend/.gitignore` 忽略）。
- **尚未闭环（后续）**：① 元提案的审批后实施与历史回放影子评估（当前仅生成+人工审批记录，不自动应用）；② 红队故障注入/回放标定（验证器变异、历史伪改进 diff 回放）；③ 外部论文/开源检索输入；④ 反思中把元发现转化为可落地提案时当前仍会被目标快筛短路（元提案通道是主路径）。

### P1 — 让复核门有判别力 + 弹性预算

#### F005-4 frozen 复核集扩容与保护

- **目标**：`tests/unit/frozen_holdout/` 从 1 文件 13 用例扩容到 ≥ 5 文件、≥ 50 条行为契约（覆盖：fast/frozen/heldout 合并裁决与回滚语义、`failure_ledger` 记录/计数/升级、`feature_registry` 发现与调用、`adoption_gate` fail-closed、`KnowledgeInjector` 注入边界、`statement_audit` 基础不变量）。每条契约是行为断言，不是 import smoke。
- **保护与标定**：
  - 核对 `tests/unit/frozen_holdout/**` 与 `fitness_judge.py` 的 frozen 路径是否在 `_SELF_MODIFY_BLOCKLIST` / 宪法门保护内；未覆盖则纳入。
  - 写回放标定脚本 `backend/scripts/frozen_replay_calibration.py`：输入历史候选 diff（Cascade 伪改进、3 个真采纳），输出 frozen 的 ACCEPT/NEUTRAL/REJECT；要求伪改进至少 1 REJECT、真采纳 0 误杀。
  - 若现有 13 例无法产生任何区分，先补测试再接入；不为凑数写「永远通过」的断言。
- **验收**：`pytest tests/unit/frozen_holdout` ≥ 50 passed；标定脚本 `discrimination >= 1`（伪改进被拒）且 `false_kill == 0`。

#### F005-5 难度自适应预算（`difficulty_budget`）

- **新增/扩展**：`backend/auto_evolve/engine/proposal_budget.py` 增加 `budget_for(target, ledger, history) -> Budget`。
- **难度分**：基于 `failure_ledger.target_count`（非瞬态失败次数）、失败类别权重（`category_counts`）、目标文件复杂度（行数/函数数）、近 N 轮是否被回滚、是否存在成功先例。
- **映射**（初始版本，可调）：
  - easy（0 次非瞬态失败、小文件）：1 候选，标准预算，禁止追加重试。
  - medium（1 次失败或中等复杂度）：最多 2 候选，允许换策略（`strategy_bandit`）。
  - hard（≥2 次非瞬态失败或历史回滚）：最多 3 候选 + 延长验证预算；连续 3 次非瞬态失败 → 冷却切目标（联动 `saturation` / `weakness_cooldown`）。
- **护栏**：全局每轮 token/墙钟硬上限不提高；难目标追加的候选必须来自其他目标的预算让渡（总预算守恒）。
- **验收**：单测覆盖三档映射与预算守恒；回放今日 5 个 fitness 回滚目标时进入 hard 档；窗口总 token 不高于改造前同轮次均值。

#### F005-6 统一评分卡（`evolution_scorecard`）

- **新增**：`backend/auto_evolve/engine/evolution_scorecard.py`（命令行可跑，输出 JSON + Markdown）。
- **指标**：
  - `effective_adoptions`：采纳且 7 天内未回滚、未触发新增质量门拒绝；
  - `effective_adoptions_per_hour`、`attempts`、`gate_reject_by_rule`；
  - `transient_waste_ratio`：被 `M-RATE-LIMIT` 等瞬态门拒绝的尝试占比（及对应 token 估算）；
  - `frozen_discrimination`、`mutation_kill_rate`、`reuse_rate`（提案引用既有能力/lesson 的比例）、`rollback_7d_rate`；
  - 按模型/窗口分组。
- **接线**：长跑结束时自动生成 `D:/tmp/rsi-<window>/scorecard.json`（或写入 `evolution_log` 旁）；不改变守护逻辑。
- **验收**：一条命令可复现今日两个窗口：Qwen4 窗口 72 轮 / 20 尝试 / 3 有效采纳；Cascade 窗口 23 轮 / 6 尝试 / 0 有效采纳（识别出唯一采纳为伪改进）。

### P2 — 知识复用与沉淀（从「堆能力」到「复利」）

#### F005-7 能力注册表、消费者清单与复用率

- **扩展**：`feature_registry.py` / `feature_foundry.py` / 新增 `feature_manifest.json`（可由脚本重新生成）。
- **字段**：`name, path, family, consumers（import/调用点列表）, tests, created_at, last_referenced_at, status(active/dormant/quarantined)`。
- **产出规则**：新能力结晶前强制提供 consumer 与测试（已有部分，补齐「真实调用点」校验，非仅文件存在）。
- **孤儿治理**：`sweep_orphans` 默认 **dry-run 出报表**，需显式 `--apply` 才移动；每周审计只报告不自动清；90 天无引用 → `dormant`（先不删）；1708 个已隔离能力按 family 归档，给出恢复/退役清单，不直接放回 import path。
- **验收**：仪表盘可见 `reuse_rate`；账号周期内孤儿数月增长 ≤ 5%；`sweep` 默认无实际移动且测试断言 `dry_run` 不改文件系统。

#### F005-8 经验沉淀与注入闭环

- **扩展**：`skill_memory.py` / `knowledge_injector.py` / 提案生成提示。
- **闭环**：采纳成功后写一条 `lesson`（问题 → 策略 → 证据：fast/frozen/heldout 结果、变异分、回滚记录）；下轮提案前按 `target + failure category` 召回 top-k 已验证 lesson 注入提示；记录 `injected_ids`，统计「被注入 lesson 的提案采纳率 vs 未注入」的对照。
- **抽象沉淀**：采纳后增加「重复模式」检查——同一修复模式（同类别/同文件族/同函数名模式）出现 ≥3 次 → 生成一个抽象提案（公共 helper / 契约 / 生成器），并衡量 `shared_helper_reuse`。参照「公共前置结果只算一次」的复利效应，而不是每次重新发明。
- **验收**：连续 20 轮中至少 30% 提案带 `injected_ids`；注入组 vs 对照组的采纳率/回滚率可对比；至少 1 次由重复模式触发的抽象提案被采纳或给出明确拒绝原因。

### P3 — 提升探索上限（在资源约束内）

#### F005-9 有界多候选 + 异步提案/验证

- **背景**：统一探针实测 Qwen4 4 并发总吞吐 30.39 t/s vs 单路 25.70 t/s（+18%）；当前生产 `LLAMA_ARG_N_PARALLEL=1` 且串行。
- **方案**：
  - 仅对 hard 档目标并行生成 ≤2 个候选（内存/显存安全上限内），经 F005-1/2 与 fast gate 筛选后择优进入裁决；
  - 或采用异步流水线：候选验证（pytest 子进程）与下一轮 LLM 提案重叠，需隔离测试工作目录与端口。
- **护栏**：并发上限 2；每候选独立 worktree/状态；回退开关；不得因并发引入新的 flakiness（需连续 20 轮零抖动）。
- **验收**：hard 档目标对照实验，多候选组 `effective_adoptions/hour` 相对单候选提升 ≥20%，token 成本增幅 ≤30%。

#### F005-10 独立对抗评审（可选）

- 生成者与评审者分离：仅向评审者提供 diff + 契约 + 验收标准，要求给出至少 1 个可执行反例（失败测试或调用场景），并明确「能否被反驳」。
- 仅对通过 P0 门的高价值候选启用，控制成本。
- **验收**：历史回放中评审对 Cascade 伪改进给出明确反例；对 3 个真采纳无误杀。

## 6. 总体验收指标（下一轮长跑目标）

| 指标 | 当前基线 | 目标 |
|---|---|---|
| 伪改进率（采纳后 7 天内回滚/判空洞） | Cascade 1/1（历史窗口 1/1 假采纳） | < 5% |
| 有效采纳/小时（effective adoptions/h） | 今日窗口 3/1.5h ≈ 2.0/h（单窗口偏高，需多窗口复核）；历史 10h 窗口 1 → 0.1/h | 相对同模型基线 +30%，且多窗口稳定 |
| 瞬时门（M-RATE-LIMIT）到达 LLM 的比例 | 9/20 尝试（45%） | 0（全部预检拦截） |
| frozen 判别力（历史样例回放） | 0 拒绝（恒 NEUTRAL） | ≥1 正确拒绝，0 误杀 |
| 变异杀伤率（采纳候选） | 未度量 | ≥0.5 |
| 提案复用率（引用既有能力/lesson） | 未度量 | ≥30% |
| 孤儿能力月增长 | 单次清扫 1708 个隔离 | ≤5% 且默认 dry-run |
| 空跑/异常 | 0 Traceback（近期窗口） | 保持 0 |

## 7. 风险与缓解

| 风险 | 缓解 |
|---|---|
| 新增门使每轮耗时显著上升（本机 pytest 启动慢、D 盘曾满导致超时） | 变异检查仅跑改动对应的测试文件、单候选 ≤90s 总预算、超时降级；新增门在 LLM 之后、且失败短路；临时目录固定 D 盘并监控空间 |
| AST 审计误杀合法重构 | 规则先「报警告 + 录样本」跑 1-2 轮标定，再切为硬门；保留 `YZT_STATEMENT_AUDIT_MODE=warn` 回退 |
| frozen 扩量引入不稳定/与实现耦合 | 只写行为契约不写实现细节；冻结集自身受保护且不能在长跑中被改；标定脚本验证误杀率 |
| 难度预算复杂化拖慢循环 | 先静态三档（easy/medium/hard），用仪表盘数据再调；总预算守恒，不允许超支 |
| 多候选提高显存/内存压力（19GB 模型，D 盘 pagefile 曾扩到 26GB） | 并发 ≤2、上下文截断预检已有；上线前观察 pagefile 与 free 内存，不达标即回退单候选 |
| 孤儿清理再次误伤正在使用的能力 | `sweep_orphans` 默认 dry-run；移动前校验 consumer 引用；`--apply` 需显式确认 |
| 度量口径再次失真 | 明确「有效采纳」定义并写入 scorecard；任何优化前后用同一脚本、同窗口口径对比；先清空旧产物防误判 |

## 8. 不做清单（边界）

- 不引入外部 RL 训练或重训模型；只做推理侧闭环与门禁。
- 不迁移到多机/多卡集群；并行仅限本机有界并发。
- 不把 OpenAI 19,125 页手稿当作「已验证数学成果」引用；只借其「验证器 + 持久库 + 复用」的工程结构。
- 不改现有 12 门与三级裁决的基本语义，只做「前置」与「附加」；不降低现有门禁强度。

## 9. 开放问题

1. `M-RATE-LIMIT` 的根因是目标/轮次节奏与最小间隔不匹配：预检拦截后是「等待」还是「换目标」更优？建议：短期优先换目标，无候选时再等待。
2. 变异算子集是否需要针对本仓库的纯函数/状态机特点增补（如 `feature_registry` 的发现逻辑、`fitness_judge` 的合并语义）？建议先用最小 4 类跑一轮看 kill rate 分布。
3. 1708 个已隔离能力的去留需要一次专项审计（按 family/历史采纳记录/测试完整性分类），是否单独立项等待确认。
4. 多候选并行的收益是否足以抵消测试并发不稳定风险，需要在 P0-P2 完成后用对照实验决定。

## 10. 附录：证据与复现入口

- 今日窗口日志：`D:/tmp/rsi-10h/daemon_stdout.log`、`D:/tmp/rsi-10h/status.json`、`D:/tmp/rsi-10h/tmp/yzt_llama_65258.log`。
- Cascade 窗口：`D:/tmp/rsi-cascade/daemon_stdout.log`、`D:/tmp/rsi-cascade/run1_aborted/`；伪改进备份 `.trash/2027-01-02/feature_proposal.cascade_adopted.py`。
- 模型/探针：`D:/tmp/rsi_ab_bench.py`（单路/并发速度）、`D:/tmp/rsi_cascade3_pipeline_result.json`、`D:/tmp/rsi_window_stats.py`、`D:/tmp/rsi_cmp_windows.py`。
- 关键实现位置：`fitness_judge.py:222`（frozen 目录）、`source_evolution.py:1408`（`meta_gate.evaluate`）、`llm_rsi.py:4608`（`_surgical_improve_file`）、`meta_evolution_gate.py:351`（`M-RATE-LIMIT`）、`verifiable_reward.py`（FORMAL/BEHAVIORAL/STATISTICAL/HUMAN/ADVERSARIAL 五级）。
- 本次工作日志：`.workbuddy/memory/2027-01-02.md`。
