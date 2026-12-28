---
topics: [architecture, adr, reconciliation, budget]
doc_kind: adr
created: 2026-12-28
---

# ADR-0002: 学习 Paperclip + Orca 架构，只移植治理机制不引入外部控制面

- 状态：accepted
- 关联：F004 任务对账、预算预占与执行隔离

## 背景

研究 `Paperclip 公司层 → paperclip-orca-adapter → Orca 执行层 → DevEco Code via ACP → DeepSeek-V4.1-Flash / Gitea` 拼装架构后，需判断哪些机制对 YANZHITI 是真增量。该架构不是单一现成项目，而是六个独立开源组件的组合：Paperclip 管治理与预算，adapter 只搬运状态，Orca 管 worktree 与终端，DevEco Code 通过 ACP 干活，Gitea 作事实源。

## 备选方案

1. 整套引入 Paperclip + Orca + Gitea Agents，替换 YANZHITI 的 `rsi_daemon` / `real_task_queue`。
2. 只移植治理与执行隔离机制为独立模块 `task_reconciliation.py`，daemon 以只读心跳接入。
3. 仅记录架构笔记，不改代码。

## 决策

采用方案 2。理由：
- YANZHITI 的 `rsi_daemon.py`、`orchestrator.py`、`git_checkpoint.py`、`lineage_worktree.py` 已覆盖心跳、停车闸、checkpoint/回滚与父代 worktree 隔离；引入 Paperclip 会造成双治理中心（Gitea Agents 与 Paperclip 的冲突同理）。
- 真增量是四块最小机制：搁浅对账不变量、预算预占与原子结账、确定性 task→worktree 与 no-push、stale-session 自愈与文件轮询。
- ACP over stdio 与 DevEco Code 依赖独立 CLI agent 进程且 DevEco 无 Linux 构建；YANZHITI 执行链是 Python 内部引擎，暂不具备替换前提。
- 新模块不碰队列状态机、默认只读观察（`YZT_TASK_RECONCILE_WRITE=1` 才写回 wake），延续 ADR-0001 的零回归门禁风格。

## 概念澄清

「对账续跑」不是单一机制，而是三层拼出来的：Paperclip 数据库层重建意图、adapter 清除失效 session id、Orca 进度日志锚点。落地时必须分开实现与验证，不能指望一个轮询器解决。

## 后果

- 心跳新增 `queue_audit` 字段（搁浅数、派发 wake 数、违例、预算余额/预占数），便于 watchdog 与外部监控观察；
- 预算账本默认落 `backend/auto_evolve/engine/data/task_budget_ledger.json`，64MB 护栏与原子写盘沿用 `store.py` 事故教训；
- 后续若要接入外部 CLI agent，可启用 `SessionFileStore` + `run_with_file_polling`，再按 ACP 规范实现 stdio握手。
