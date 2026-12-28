---
topics: [architecture, adr, dispatch, ai-build]
doc_kind: adr
created: 2026-12-28
---

# ADR-0001: 只移植任务门禁层，不回搬 AgenticCompany2 的流水与编排器

- 状态：accepted
- 关联：F001 任务派单/验收门禁

## 背景

`D:\GIT\AgenticCompany2` 是从 YANZHITI 交接出去的小型 Node.js 实践沙盒，实现了 F001 AI 施工闭环与 F002 数字员工编排（JSONL 作业流水 + 顺序推进 + 重启恢复）。评估哪些机制应回流主仓时，需要先划清「最小治理层」与「已有更强实现」的边界。

## 备选方案

1. 整套回搬 `job_store.js` / `orchestrator.js` / `agent_worker.js` 到 YANZHITI。
2. 只移植 YANZHITI 尚缺的 `checkOverlaps` / `checkScope` 与轻量文档治理骨架（ADR / AC / lessons）。
3. 不改任何代码，仅在 `HANDOFF.md` 记录经验。

## 决策

采用方案 2，新增独立模块 `backend/auto_evolve/engine/task_dispatch_gate.py`，不改动 `RealTaskQueue` 状态机与 daemon 主路径。

理由：
- YANZHITI 的 `backend/auto_evolve/engine/store.py` 已有线程锁、64MB 载入护栏、16MB 滚动归档（源自 `evolution_state.jsonl` 膨胀到 16GB 打死 uvicorn 的真实事故），`orchestrator.py`(848 行)、`agent_dev.py`(2070 行)、`git_checkpoint.py`、`paired_verification.py`、`real_task_queue.py` 覆盖度远超沙盒；沙盒的 `job_store.js` 无锁、无大小护栏、无滚动，回搬是能力倒退。
- 沙盒真正的最小增量是「任务声明 + 派单/验收范围校验」：`checkOverlaps` 防并行施工踩踏，`checkScope` 提供客观验收范围判定，而 YANZHITI 现有队列只有单任务 `check_targets` 白名单。
- 独立模块可单独验收集成风险为零，未来需要并行执行器时可直接接入。

## 后果

- 门禁先以被动调用形态存在，不阻断现有 RSI 循环；
- 路径口径统一为相对 `backend/`（与白名单一致），新增模块需遵守该约定；
- 经验日志与 ADR 目录启用，后续架构取舍按 `docs/features/TEMPLATE.md` 的 AC 格式记录。

## 实测：2026-12-28 真实任务冲突率

用生产入队函数 `feature_foundry._enqueue_wiring_task` + `backend/auto_evolve/benchmark/datasets/group_a_tasks.jsonl` 的 24 条真实基准任务，在临时队列（`YZT_REAL_TASK_QUEUE` 覆盖）重建同构样本：

- 入队 24 条，白名单不通过 **0/24**，目标重叠冲突 **24/24 = 100%**，可直接放行 **0/24**；
- 根因不是任务真冲突：`_wiring_candidate_targets` 无法从 `consumer_hint` 解析出 `.py` 路径，24 条全部退化为同一 fallback `auto_evolve/engine/feature_registry.py`；
- 对照实验：把同一批任务映射到真实存在的 `auto_evolve/engine/features/feat_*.py`（7 条可映射），重叠冲突 **0/7 = 0%**，但白名单不通过 **7/7**（`_self_modifiable_files_for_prompt` 只开放 `engine/*.py` 与 `local_models/*.py`，不含 `features/` 子目录）——这解释了 fallback 的由来；
- 当前工作区 `accept_gate` 检出 12 处越界，全部为本次新增文件与原有未跟踪构建目录，说明范围校验对「全局脏工作树」敏感。

**当时的结论**：维持「独立模块、不接 daemon 主路径」；若未来接入派单链，须先解决 fallback 伪冲突与白名单口径不一致。

## 后续落地：2026-12-28 双通道 + fallback 豁免 + 基线校验

复盘发现「把 `_wiring_candidate_targets` 强改成白名单交集」会破坏 P3-F 契约：`test_p3f_wiring_proposal_contract.py` 明确要求保留 `core/processor.py` 这类白名单外的真实目标并标 `whitelist_ok=False`，交由外部 `wiring_worker` 处理。因此改为**显式建模双通道**，而非改写目标推导：

1. `dispatch_channel(row)` 区分 `llm` 与 `external_wiring`；后者不套通用 LLM 白名单（`whitelist_ok=None` + `whitelist_deferred=True`），只做同通道重叠与范围校验。
2. `feature_foundry._wiring_targets_with_fallback` 在入队行写 `target_fallback=True`；`check_overlaps` 默认豁免带标记的 fallback 占位目标 `auto_evolve/engine/feature_registry.py`，未标记的真实同目标仍判冲突。
3. `check_scope` / `dispatch_gate` / `accept_gate` 支持 `baseline_files` 快照，只检查派单后新增的越界改动。
4. `rsi_loop.py` 派单前接入 `daemon_dispatch_check`：默认 `advisory` 只记录，`YZT_DISPATCH_GATE_MODE=enforce` 才阻断；不检查工作树。

**复测结果**（同 24 条真实基准任务、临时队列）：重叠冲突 **24/24 → 0/24**，通用 LLM 白名单不通过 **0/24**，可直接放行 **24/24**；同通道真实目标重叠检测仍正常报出。

**修订后的决策**：门禁以 `advisory` 模式接入 daemon 派单链观察；确认真冲突率稳定后再考虑切换 `enforce`。仍不回搬沙盒的流水与编排器。
