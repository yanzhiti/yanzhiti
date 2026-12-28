# Lessons Log

非显然经验记录，供后续任务 Step 0 内部清点复用。

- [2026-12-28] `git status --porcelain` 的前两字符是 XY 状态位、第三字符是空格；对整行调用 `strip()` 会把 `" M backend/x.py"` 变成 `"M backend/x.py"`，路径从此无法与文件树匹配。`-z` 格式下重命名/复制是两条记录（`R  NEW\0OLD\0`），第二条无状态位，需跳过。见 `task_dispatch_gate.changed_files_from_porcelain`。
- [2026-12-28] YANZHITI 队列 `target_files` 相对 `backend/`（与 `llm_rsi._self_modifiable_files_for_prompt` 同源），而 git 工作区路径相对仓库根（多一层 `backend/`）；做范围校验前必须统一口径，否则全量误报。
- [2026-12-28] 在 `node:test` 子进程内嵌套执行 `node --test` 时，`NODE_TEST_CONTEXT` 会让子进程进入 child-IPC 模式、退出码恒 0，造成验收假绿。真实验收须先 `delete env.NODE_TEST_CONTEXT`（来源：AgenticCompany2 `agent_worker.js`）。YANZHITI 主线目前用 pytest / bun test，未触发；日后引入 Node 验收链时务必带上。
- [2026-12-28] JSONL 追加流水用于稀疏写入时，不能只看「零依赖」：`store.py` 的 64MB 载入护栏、16MB 滚动归档与线程锁来自真实事故，不可被简化实现替代。
- [2026-12-28] 真实接线任务的「目标重叠」可能是目标推导失败造成的伪冲突：`_wiring_candidate_targets` 解析不出 `.py` 时一律 fallback 到 `feature_registry.py`，24 条真实基准任务因此 100% 同目标；而真实 `features/feat_*.py` 又不在 `_self_modifiable_files_for_prompt` 白名单内。上重叠门禁前必须先消除这个口径不一致，否则会 100% 卡死入队。
- [2026-12-28] 消除「口径不一致」前先看既有契约：P3-F 刻意保留白名单外的真实接线目标（如 `core/processor.py`）交外部 wiring_worker，强改目标推导为白名单交集会破坏契约与单测。正解是显式建模双通道（`dispatch_channel`）+ 入队时打 `target_fallback` 标记做伪冲突豁免，实测 24/24 → 0/24 且真实冲突检测不失效。
- [2026-12-28] 对脏工作树做范围校验必须引入派单瞬间的 `baseline_files` 快照，否则历史/他人未提交改动会被全量归责给当前任务；daemon 派单链上则改用 `check_worktree=False` 先只拦白名单与同通道重叠。
- [2026-12-28] 「显式续接 wake」必须被对账器识别为持久等待理由，否则下一次心跳会把已派发 wake 的任务重复判为 stranded、重复计数重试；`wake_token` 的清除应发生在执行器真正接手时（`consume_wake`），而非对账时。
- [2026-12-28] no-push 契约不能只检查 `git` 后的前两个 token：`git -C <path> push` / `git -c k=v push` 会绕过。须跳过带参数的全局选项后再取子命令。
- [2026-12-28] 「对账续跑」是三层拼出来的（数据库重建意图 / 清死 session id / 进度日志锚点），不是单一轮询器；心跳是整份覆盖写，新增常驻监控字段要并入轮首的唯一 `_write_heartbeat` 调用，否则会被 keepalive 线程冲掉。
