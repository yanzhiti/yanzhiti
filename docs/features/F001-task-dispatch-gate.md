---
feature_ids: [F001]
related_features: []
topics: [dispatch, acceptance, governance]
doc_kind: spec
created: 2026-12-28
---

# F001: 任务派单/验收门禁（跨任务重叠 + 范围合规）

> Status: done | Owner: WorkBuddy
> 来源：`D:\GIT\AgenticCompany2` 的 `tasks/<slug>.json` + `scripts/task-runner.mjs`

## Why

`RealTaskQueue` 已有目标白名单（`check_targets`）、租约回收与验收测试字段，但缺少两道防踩踏校验：
多个活跃任务声明同一源码目标时会在并行施工下互相覆盖；执行完成后也没有「工作区改动是否全部落在本任务允许范围内」的客观判定。AgenticCompany2 用 `checkOverlaps` + `checkScope` 以极小代价解决了同类问题。

## What

- `backend/auto_evolve/engine/task_dispatch_gate.py`：纯函数 `normalize_path` / `source_targets` / `dispatch_channel` / `is_fallback_target` / `effective_targets` / `check_overlaps` / `changed_files_from_porcelain` / `check_scope`，组合入口 `dispatch_gate` / `accept_gate` / `daemon_dispatch_check`。
- 双通道口径：`llm` 走 `RealTaskQueue.check_targets` 白名单；`external_wiring`（`kind=wiring` / `awaiting_external_executor` / `consumer=wiring_worker`）尊重 P3-F 契约，不套通用 LLM 白名单，只做同通道重叠与范围校验。
- fallback 豁免：`feature_foundry._wiring_targets_with_fallback` 在入队时写 `target_fallback=True`，门禁据此豁免占位目标的重叠，消除 24/24 伪冲突。
- 基线范围校验：`check_scope` / `dispatch_gate` / `accept_gate` 支持 `baseline_files`，只检查派单瞬间之后新增的越界改动，避免全局脏工作树误报。
- daemon 接入：`rsi_loop.py` 在 `next_pending → mark_in_progress` 之间调用 `daemon_dispatch_check`，默认 `advisory`（只记录判定），`YZT_DISPATCH_GATE_MODE=enforce` 才阻断；所有 IO 异常按本仓约定 no_raise。
- 不改 `RealTaskQueue` 状态机；统一 `backend/` 前缀口径，使队列相对 `backend/` 的目标与 git 相对仓库根的路径可直接比对。

## Acceptance Criteria

- [x] AC-1: `check_overlaps` 能检出活跃同通道任务间源码目标重叠，已 resolved/failed 任务不阻塞；支持 `active_only=False` 全量排查。
- [x] AC-2: `check_scope` 能检出越界改动，测试资产按只读验收口径豁免，支持 `baseline_files` 过滤既存改动。
- [x] AC-3: `changed_files_from_porcelain` 不 strip 状态首列，正确处理 `-z` 与重命名的新路径。
- [x] AC-4: `dispatch_gate` 组合白名单（仅 LLM 通道）+ 重叠 + 范围判定；`accept_gate` 组合范围判定。
- [x] AC-5: `backend/tests/unit/auto_evolve/test_task_dispatch_gate.py` 全绿（23 passed）。
- [x] AC-6: 24 条真实基准接线任务重建同构队列后，重叠冲突 **0/24**，同通道真实目标重叠检测仍有效。
- [x] AC-7: daemon 门禁默认 `advisory` 零阻断；`enforce` 下门禁不通过置 `blocked=True`。

## Dependencies

- `RealTaskQueue.check_targets`（复用现有白名单，未复制规则）。
- `feature_foundry._wiring_targets_with_fallback`（提供 `target_fallback` 标记，保留目标推导语义）。
- `git status --porcelain -z`（仅在工作区检查时调用）。

## Risk

- 基线过滤以「派单瞬间的路径集合」为准，不比较文件内容；若需严格检测基线文件被二次修改，应使用隔离工作区。
- `enforce` 模式阻断后 daemon 会继续走原合成遥测路径（不自动改队列状态），建议先以 `advisory` 观察若干轮再启用。
- `check_scope` 会豁免 `test_*.py` 与 `tests/`，与 `llm_rsi._self_modifiable_files_for_prompt` 的「测试只读」铁律同源，避免模型改测试过关。

## Resolved Questions

- 为什么不直接回搬 AgenticCompany2 的 `job_store.js` / `orchestrator.js`：见 [ADR-0001](../decisions/0001-task-dispatch-gate.md)。
- 为什么不把 `_wiring_candidate_targets` 强行改成白名单交集：P3-F 契约要求保留白名单外的真实接线目标交外部 worker 处理，强改会破坏既有契约与 `test_p3f_wiring_proposal_contract.py`；改为显式建模双通道。
