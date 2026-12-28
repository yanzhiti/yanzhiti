---
topics: [backlog]
doc_kind: note
created: 2026-12-28
---

# Feature Backlog

> 只列活跃特性（idea / spec / in-progress / review）；完成后归档并从本表移除。
> 规格见 `docs/features/Fxxx-*.md`，架构决策见 `docs/decisions/`，非显然经验见 `docs/lessons.md`。
> 长期路线仍以 `ROADMAP.md` 为准。

| ID | Name | Status | Link |
|----|------|--------|------|
| F001 | 任务派单/验收门禁（双通道 + fallback 豁免 + 基线范围校验） | done | [spec](docs/features/F001-task-dispatch-gate.md) |
| F002 | 分层依赖只读检查脚本 | done | `scripts/check-boundaries.py` |
| F003 | daemon 派单链 advisory 接入 | done | [ADR-0001](docs/decisions/0001-task-dispatch-gate.md) |
| F004 | 任务对账、预算预占与执行隔离 | done | [spec](docs/features/F004-task-reconciliation-budget.md) |
