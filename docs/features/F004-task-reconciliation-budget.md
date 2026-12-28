---
feature_ids: [F004]
related_features: [F001, F003]
topics: [reconciliation, budget, worktree, session]
doc_kind: spec
created: 2026-12-28
---

# F004: 任务对账、预算预占与执行隔离

> Status: done | Owner: WorkBuddy
> 来源：Paperclip 公司层 + paperclip-orca-adapter + Orca + DevEco Code via ACP 架构学习

## Why

YANZHITI 已有 `RealTaskQueue.reclaim_stale_in_progress`（租约回收）、`invariants.check_resource_budget`（预算检查）与 `lineage_worktree.py`（父代 fitness 隔离），但缺四块支撑并行施工的治理机制：
1. 已指派未关闭任务的「搁浅」不变量与显式续接 wake / 有界重试；
2. 预算预占，以及费用与终态同事务落账（避免「跑了没记账」）；
3. 每个任务确定性映射到独立 worktree，并 enforced no-push 契约；
4. CLI session 失效自愈与「文件轮询取退出码」而非抓 PTY 屏幕。

## What

- `backend/auto_evolve/engine/task_reconciliation.py`（纯新增、no_raise）：
  - `classify_task` / `reconcile_assigned_tasks` / `request_wake` / `consume_wake` / `can_retry`；
  - `BudgetLedger`（线程锁、64MB 载入护栏、原子写盘、`reserve` / `release` / `settle`）；
  - `task_worktree_name` / `assert_no_push` / `ensure_task_worktree` / `remove_task_worktree`；
  - `SessionFileStore` / `run_with_file_polling`。
- `rsi_daemon.py` 每轮在心跳 `queue_audit` 中输出对账与预算脉搏；默认只读观察，`YZT_TASK_RECONCILE_WRITE=1` 才把 wake 写回队列。
- 不改 `RealTaskQueue` 状态机；worktree 复用 `lineage_worktree` 的 `_git_run` / `_seed_eval_data` / `remove_worktree`。

## Acceptance Criteria

- [x] AC-1: 未关闭任务严格落入 terminal / active / waiting / stranded 四类；wake 与 `awaiting_external_executor` 均属持久等待理由。
- [x] AC-2: 超时租约回收产生幂等 wake；有界重试（默认 2 次、30s backoff）超界记 violation 需人工介入。
- [x] AC-3: `BudgetLedger.reserve` 超预算拒绝、同 task 幂等；`settle` 把费用与终态原子写入账本与队列，任一步失败回滚。
- [x] AC-4: `task_worktree_name` 确定性且同 task 复用同一 checkout；`assert_no_push` 覆盖 `git -C <path> push` 等全局选项形式。
- [x] AC-5: `SessionFileStore` 检测 stale-session 特征后清除旧 id；`run_with_file_polling` 落进度文件与退出码文件，支持有界超时。
- [x] AC-6: `backend/tests/unit/auto_evolve/test_task_reconciliation.py` 10 passed。

## Dependencies

- `RealTaskQueue.load_all` / `_read_rows` / `_write_rows`（复用原子写盘口径）。
- `lineage_worktree`（复用 worktree 创建/清理与 fitness 基线注入）。
- `rsi_daemon._write_heartbeat`（`queue_audit` 常驻字段）。

## Risk

- 对账写回默认关闭，先以心跳观察；启用后需确认与 `reclaim_stale_in_progress` 的租约阈值一致（均读 `YZT_REAL_TASK_LEASE_SECONDS`）。
- 预算账本以 token 估算与 USD 上限双控，实际费用仍依赖上游模型计费口径；账本是本地单文件，多机并行需换成数据库。
- `run_with_file_polling` 不抓 PTY，适用于脚本化 CLI；交互式 TUI 需另接终端层。

## Resolved Questions

- 为什么不引入 ACP / DevEco Code / Gitea Agents：见 [ADR-0002](../decisions/0002-task-reconciliation.md)。
