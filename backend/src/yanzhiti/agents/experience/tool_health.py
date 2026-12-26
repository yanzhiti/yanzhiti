# -*- coding: utf-8 -*-
"""ToolHealthTracker —— 演进力闭环的「真实工具健康探针」（证据驱动 · 任务作用域 · 退避试探）.

**战略归属**：本模块把 relearn 的「当前可用工具」从**静态假设**变成**数据驱动**，
并把证据**收窄到任务作用域**——因为「某工具在 A 任务里成功」对「它是否在 B 任务里
可用」只有很弱的证据力（不同任务用不同参数、不同模式、不同权限、不同数据源）。

演进史（四轮，每轮都由 soak 实测数据推动）：

  1) **静态注册表**：``_maybe_run_relearn`` 用 ``_REGISTERED_BUILTIN_TOOLS``（全部已注册
     工具）作为"当前可用"的代理 → 刚失败、其实还不可用的工具会在下一轮成功时被
     **过早重加**，引发「丢弃↔重加」抖动（thrash）。
     10000 轮 soak 实测（乐观闸门）：失败 610 次；版本峰值 search=201、coding/analysis=361。

  2) **全局证据驱动**：判据改为「最近一次观测」——最近一次成功才可重加，最近一次失败
     则冷却期内不可重加（冷却过后允许一次试探；任何真实成功立刻清除失败证据）。
     soak 实测：失败 610 → 406（−33%）、抑制 441 次投机重加；**但 5 个任务里只有 3 个
     改善**——news=101、writing=201 **纹丝不动**。

  3) **任务作用域证据（task-scoped）**：定位第 2 轮残留缺口的根因——被回避工具若
     **被别的任务成功用过**，那个成功会把本任务的失败证据**冲掉**（write_file 在 coding
     成功 → writing 的 write_file 被误判为健康 → 重加 → 再失败）。
     → 证据表按 ``(task_type, tool)`` 分键；查询**优先用本任务作用域的证据**。
     soak 实测：失败 406 → 136（−66%）；峰值 news 101→25、writing 201→45、coding 233→79。
     但峰值 79 仍偏高：**固定冷却期意味着「重试次数 ∝ 停机时长」**。

  4) **本版：恢复必须被证明 + 指数退避试探**。
     第 3 轮的残余问题在语义而非作用域：它对「失败过的工具」采用的判据是
     **「冷却期过了就再试一次」**——把「没再失败」当成了「已恢复」。这是**假定**恢复。
     本版改为：

     - **证明优先**：失败过的工具，只有在本作用域内出现**比失败更新的真实成功**
       （``last_success > last_failure``）才立即恢复——恢复必须被**证明**，不是被假定。
     - **退避试探**：未被证明前仍可试探，但间隔**指数增长**（cooldown → 2× → 4× …，封顶），
       每次「重加后又失败」把退避翻倍。于是重试次数从 **∝ 停机时长** 变成
       **∝ log(停机时长)**，且永不永久 parking。
     - **作用域不变**：别处的成功**不构成本任务的恢复证明**（那正是第 2 轮的 bug），
       只作为退避试探的节流对象。

     预期（10000 轮 soak）：峰值由 79 降到 ~O(log) 量级。

设计取舍：
- 健康信号**只来自真实工具执行结果**（成功/失败），与 verifier 结构性检查同源，零 LLM。
- 与 AIRSIAgent 的对照：它用 Verifier Agent 做隔离验证；我们用**确定性作用域证据表**
  替代"模型自评健康"，避免假绿且零首字延迟。
- 与 Agent Lightning 的对照：它的信用分配按 ``rollout_id`` 归组后**广播到该 rollout 的所有
  token**——同样是「**作用域内**证据，不跨组串味」。本模块的 ``(task_type, tool)`` 分键
  是它在**记忆层**的对应物。

两级粒度联动（借鉴③）：``seed_from_records`` 可直接消费 ``transition`` 级记录
（逐工具的细粒度证据），而不是只看服务级的整任务聚合。

作用域语义速查：
- ``task_type=""`` → 全局视图（旧行为，向后兼容；也是冷启动回退）
- ``task_type="writing"`` → 仅 writing 任务下的观测证据
"""

from __future__ import annotations

from typing import Iterable, Optional, Tuple

# 键类型：(task_type, tool)；task_type 为空串表示「全局视图」
_Key = Tuple[str, str]


class ToolHealthTracker:
    """Per-(task, tool) recency health, driven by real execution outcomes.

    State is intentionally tiny (a counter + a few small dicts) so it is cheap
    to maintain per-agent-instance and can be seeded from an ExperienceStore
    (``seed_from_records``). It does NOT persist to disk by itself; the agent
    owns lifecycle.

    向后兼容：所有方法的 ``task_type`` 默认 ``""``，等价于旧版的全局行为；
    ``is_healthy`` 的语义与第 3 版完全一致（非严格路径）。
    """

    def __init__(
        self,
        cooldown_obs: int = 30,
        max_backoff: int = 0,
        never_worked_trials: int = 3,
    ) -> None:
        # 全局观测计数（每次 record 一个工具 +1），用于冷却期计时与"最近性"比较
        self._obs_count = 0
        # key -> 抑制到期的观测计数（显式抑制；主要由"重加后再失败"设置）
        self._suppress_until: dict[_Key, int] = {}
        # 已被 relearn 重新加回、等待下一轮执行验收的工具
        self._pending: set[_Key] = set()
        # 证据表：key -> 该工具最近一次成功/失败的观测序号（缺失 = 从未观测）
        self._last_success: dict[_Key, int] = {}
        self._last_failure: dict[_Key, int] = {}
        self._cooldown_obs = max(1, int(cooldown_obs))
        # ④ 退避试探：key -> 下一次允许试探的观测序号 / 当前退避间隔
        self._next_probe: dict[_Key, int] = {}
        self._backoff: dict[_Key, int] = {}
        # ⑤ 「从未在本作用域成功过」的失败计数：用于区分 **退化** 与 **不适用**
        self._fail_count: dict[_Key, int] = {}
        self._never_worked_trials = max(1, int(never_worked_trials))
        self._max_backoff = (
            max(self._cooldown_obs, int(max_backoff))
            if max_backoff
            else self._cooldown_obs * 32
        )

    # ── key helpers ────────────────────────────────────────────────────
    @staticmethod
    def _key(tool: str, task_type: str = "") -> _Key:
        return ((task_type or "").strip(), (tool or "").strip())

    def _has_evidence(self, key: _Key) -> bool:
        return (
            key in self._last_success
            or key in self._last_failure
            or key in self._suppress_until
            or key in self._pending
        )

    def _resolve_key(self, tool: str, task_type: str = "") -> _Key:
        """本作用域有证据 → 用作用域键；否则回退全局键（冷启动/首用）。"""
        tt = (task_type or "").strip()
        if tt:
            scoped = self._key(tool, tt)
            if self._has_evidence(scoped):
                return scoped
        return self._key(tool, "")

    def _healthy_for_key(self, key: _Key) -> bool:
        if self._obs_count < self._suppress_until.get(key, 0):
            return False  # explicit suppression (failed re-add trial)
        last_ok = self._last_success.get(key, -1)
        last_err = self._last_failure.get(key, -1)
        if last_err > last_ok:
            # 最近一次证据是失败 → 需等冷却期过去才允许再次试探（不永久 parking）
            return self._obs_count >= last_err + self._cooldown_obs
        return True

    def _proven_recovered(self, key: _Key) -> bool:
        """**恢复已被证明**：本作用域内出现了比最近一次失败更新的真实成功。"""
        return self._last_success.get(key, -1) > self._last_failure.get(key, -1)

    def _never_worked(self, key: _Key) -> bool:
        """⑤ 「本作用域从未成功过，且已经失败够多次」→ 判为**不适用**，而非**待恢复**。

        这个区分是 1000 轮压力 soak 逼出来的：news 任务反复重加 glob_search
        （它在 news 里根本用不了），每加一次就失败一次、又改一版，抖动翻倍。
        而 browser_use 在 news 里**成功过 500 轮**，停机后必须继续试探——
        两者的语义完全不同：**从未成功 = 不适用**（停止试探），
        **曾经成功 = 退化**（继续按退避试探）。把它们混为一谈，就会用
        "探索"的名义给一个永远用不了的工具交学费。

        代价（刻意接受）：一个在本作用域从未成功、但其实可用的新工具，
        在 ``never_worked_trials`` 次失败后不再试探。恢复路径是
        ``reset()`` / 新实例 / ``seed_from_records`` 重新冷启动。
        """
        if key in self._last_success:
            return False
        return self._fail_count.get(key, 0) >= self._never_worked_trials

    def _has_unresolved_failure(self, key: _Key) -> bool:
        """存在失败的证据、且尚未被更近的成功推翻。"""
        if self._last_failure.get(key, -1) < 0:
            return False
        return not self._proven_recovered(key)

    def _apply(self, key: _Key, ok: bool) -> None:
        if ok:
            self._last_success[key] = self._obs_count
            self._suppress_until.pop(key, None)
            # ⑤ 一次真实成功即证明"这个工具在本作用域是能用的" → 清掉不适用计数
            self._fail_count.pop(key, None)
            # ④ 成功 = 恢复被证明 → 立刻清除退避，无延迟恢复
            self._backoff.pop(key, None)
            self._next_probe.pop(key, None)
            self._pending.discard(key)
            return
        self._last_failure[key] = self._obs_count
        self._fail_count[key] = self._fail_count.get(key, 0) + 1
        if key in self._pending:
            # 被给了试探机会却再次失败 → 退避翻倍 + 显式抑制到冷却期结束
            bo = min(self._backoff.get(key, self._cooldown_obs) * 2, self._max_backoff)
            self._backoff[key] = bo
            self._suppress_until[key] = self._obs_count + self._cooldown_obs
            self._next_probe[key] = self._obs_count + bo
            self._pending.discard(key)
        else:
            # 首次失败：给一次标准冷却期后的试探机会（与旧版语义一致）
            self._next_probe[key] = self._obs_count + self._cooldown_obs

    # ── ingestion ──────────────────────────────────────────────────────
    def record(self, tool: str, ok: bool, task_type: str = "") -> None:
        """Feed a single real execution outcome for ``tool`` (optionally scoped).

        - A success becomes the *most recent evidence* (and clears any
          suppression / pending trial / backoff) → the tool is healthy again
          **in that scope** (recovery proven, no delay).
        - A failure becomes the *most recent evidence* → treated as unhealthy
          until a probe becomes due (cooldown first, then exponential backoff).
        - When ``task_type`` is given, the **global view is refreshed too**, so
          that tools never observed in some task still get a sensible fallback.
        """
        tt = (task_type or "").strip()
        tool = (tool or "").strip()
        if not tool:
            return
        self._obs_count += 1
        self._apply(self._key(tool, tt), ok)
        if tt:
            # 同步刷新全局视图：全局仅作"该任务从未观测时"的回退，不参与作用域判定
            self._apply(self._key(tool, ""), ok)

    def record_from_record(self, record) -> None:
        """Feed outcomes extracted from a real ``ExperienceRecord``.

        Uses ``successful_tool_sequence`` (successes) and ``failed_tools``
        (failures); both are populated by the real ``ExperienceCollector`` from
        actual tool-call traces, so this is genuine runtime data, not a proxy.

        **作用域**：证据记在 ``record.task_type`` 下——同一工具在别的任务里的
        成功/失败不会污染本任务的判断。
        """
        if record is None:
            return
        tt = str(getattr(record, "task_type", "") or "")
        for t in getattr(record, "successful_tool_sequence", []) or []:
            self.record(t, True, task_type=tt)
        for t in getattr(record, "failed_tools", []) or []:
            self.record(t, False, task_type=tt)

    def seed_from_records(self, records: Optional[Iterable] = None) -> int:
        """冷启动：从历史经验（含 transition 级细粒度证据）**回放**建表。

        与 ``record_from_record`` 的区别：本方法消费 **transition 级**视图
        （``ExperienceRecord.as_transitions()``，一次工具步一条），因此拿到的是
        逐工具的细粒度证据，而不是只看整任务的成功/失败聚合。

        记录按时间（``last_used`` → ``created_at``）排序回放，使"最近性"语义正确：
        越晚的观测越能覆盖早先的失败证据。每条证据都带**任务作用域**（取记录自身
        的 ``task_type``）。返回回放的观测条数。
        """
        recs = list(records or [])
        if not recs:
            return 0

        def _ts(r) -> float:
            return float(
                getattr(r, "last_used", 0.0) or getattr(r, "created_at", 0.0) or 0.0
            )

        fed = 0
        for rec in sorted(recs, key=_ts):
            tt = str(getattr(rec, "task_type", "") or "")
            steps = []
            try:
                steps = rec.as_transitions()
            except Exception:
                steps = []
            if steps:
                for tr in steps:
                    tr_tt = str(getattr(tr, "task_type", "") or "") or tt
                    for t in getattr(tr, "successful_tool_sequence", []) or []:
                        self.record(t, True, task_type=tr_tt)
                        fed += 1
                    for t in getattr(tr, "failed_tools", []) or []:
                        self.record(t, False, task_type=tr_tt)
                        fed += 1
            else:
                # 无工具步的旧记录：退回服务级聚合
                for t in getattr(rec, "successful_tool_sequence", []) or []:
                    self.record(t, True, task_type=tt)
                    fed += 1
                for t in getattr(rec, "failed_tools", []) or []:
                    self.record(t, False, task_type=tt)
                    fed += 1
        return fed

    def mark_reactivated(self, tool: str, task_type: str = "") -> None:
        """Call when ``maybe_relearn`` re-adds a previously-avoided tool.

        Opens a "trial" in the given scope and **consumes one probe**: the next
        re-add is not allowed until the backoff elapses, so a flapping tool
        costs O(log n) re-adds instead of O(n / cooldown).
        """
        tool = (tool or "").strip()
        if not tool:
            return
        tt = (task_type or "").strip()
        scoped = self._key(tool, tt)
        self._pending.add(scoped)
        self._suppress_until.pop(scoped, None)
        # ⑤ **绝不能**在这里 pop ``_last_failure``。
        # 抹掉失败证据 → ``_proven_recovered`` 退化成 ``last_success(很久以前) > -1``
        # → 恒为真 → 下一次 ``may_reactivate`` 立刻放行，指数退避**完全失效**。
        # 这正是 v4 想消灭的「假定恢复」（把"没再失败"当成"已恢复"）。
        # 1000 轮压力 soak 实测：僵尸工具被重加 32 次、backoff 卡在 30 不动，
        # 根因就在这两行 pop。修复后重加次数降到 O(log) 量级。
        # ④ 消耗一次试探额度
        bo = self._backoff.get(scoped, self._cooldown_obs)
        self._backoff[scoped] = bo
        self._next_probe[scoped] = self._obs_count + bo
        if tt:
            # 全局视图同步开一次试探，避免全局旧失败把回退路径钉死
            glob = self._key(tool, "")
            self._suppress_until.pop(glob, None)

    # ── queries ───────────────────────────────────────────────────────
    def is_healthy(self, tool: str, task_type: str = "") -> bool:
        """Evidence-driven health, **scoped to ``task_type`` when it has evidence**.

        Lookup order:
          1. If ``task_type`` is given **and** that tool has been observed under
             that task → decide **only** from the task-scoped evidence.
          2. Otherwise fall back to the global view (cold start / first use).

        这是**非严格**判据（"没在失败中"即可），与第 3 版语义一致，供未被失败
        玷污的普通工具使用。对**已有失败证据**的工具，请用 ``available_tools`` /
        ``may_reactivate`` 的严格路径。
        """
        tool = (tool or "").strip()
        if not tool:
            return False
        tt = (task_type or "").strip()
        if tt:
            scoped = self._key(tool, tt)
            if self._has_evidence(scoped):
                return self._healthy_for_key(scoped)
        return self._healthy_for_key(self._key(tool, ""))

    def may_reactivate(self, tool: str, task_type: str = "") -> bool:
        """④ 严格判据：一个**失败过的**工具，现在能否被重新加回？

        两种放行方式：
          1. **恢复已被证明** —— 本作用域内出现比失败更新的真实成功（立即放行）。
          2. **退避试探到期** —— 未被证明前仍给机会，但间隔指数增长
             （cooldown → 2× → 4× … 封顶），且每次"重加后又失败"翻倍。

        这个区分是第 4 版的核心：第 3 版把「冷却期过了」当成「已恢复」，
        于是重试次数 ∝ 停机时长；现在它 ∝ log(停机时长)。
        """
        tool = (tool or "").strip()
        if not tool:
            return False
        key = self._resolve_key(tool, task_type)
        if self._proven_recovered(key):
            return True
        # ⑤ 试探已经开了、还没被验收（既没成功也没被判失败）→ 不再重复重加。
        # 否则一次"重加"可以在同一轮里被反复放行（pending 期间无失败证据更新）。
        if key in self._pending:
            return False
        # ⑤ 从未在本作用域成功过、且已失败够多次 → 判为不适用，停止试探
        if self._never_worked(key):
            return False
        if self._obs_count < self._suppress_until.get(key, 0):
            return False
        return self._obs_count >= self._next_probe.get(key, 0)

    def available_tools(
        self, registered: Optional[Iterable[str]] = None, task_type: str = ""
    ) -> set:
        """Return the subset of ``registered`` that is currently usable.

        ``registered`` is the structural allow-list (e.g. ``live_registered_tools()``).
        Two-tier gate (④):

        - **Clean tools** (no unresolved failure evidence): pass while
          ``is_healthy`` — preserves first-use and instant recovery.
        - **Tainted tools** (failed and not yet proven recovered): require
          ``may_reactivate`` — proof of recovery, else an exponentially
          throttled probe. This is what converts O(n) re-add churn into O(log n).
        """
        reg = set(registered or ())
        out = set()
        for t in reg:
            key = self._resolve_key(t, task_type)
            if self._has_unresolved_failure(key):
                if self.may_reactivate(t, task_type):
                    out.add(t)
            elif self.is_healthy(t, task_type=task_type):
                out.add(t)
        return out

    # ── diagnostics ───────────────────────────────────────────────────
    def suppressed_tools(self) -> list:
        """Unhealthy tool **names** (task scope stripped) — for ops dashboards."""
        keys = set(self._suppress_until) | set(self._last_failure)
        return sorted({k[1] for k in keys if not self._healthy_for_key(k)})

    def evidence(self, tool: str, task_type: str = "") -> dict:
        """Expose the raw evidence record for a (task, tool) pair (auditability)."""
        tool = (tool or "").strip()
        tt = (task_type or "").strip()
        scoped = self._key(tool, tt)
        glob = self._key(tool, "")
        resolved = self._resolve_key(tool, tt)
        return {
            "tool": tool,
            "task_type": tt,
            "last_success_obs": self._last_success.get(scoped, -1),
            "last_failure_obs": self._last_failure.get(scoped, -1),
            "global_last_success_obs": self._last_success.get(glob, -1),
            "global_last_failure_obs": self._last_failure.get(glob, -1),
            "obs_count": self._obs_count,
            "healthy": self.is_healthy(tool, task_type=tt),
            # ④ 退避试探可观测性
            "resolved_scope": resolved[0] or "<global>",
            "proven_recovered": self._proven_recovered(resolved),
            "next_probe_obs": self._next_probe.get(resolved, -1),
            "backoff": self._backoff.get(resolved, self._cooldown_obs),
            "may_reactivate": self.may_reactivate(tool, task_type=tt),
            # ⑤ 退化 vs 不适用
            "fail_count": self._fail_count.get(resolved, 0),
            "never_worked": self._never_worked(resolved),
        }

    def obs_count(self) -> int:
        return self._obs_count

    def reset(self) -> None:
        self._obs_count = 0
        self._suppress_until.clear()
        self._pending.clear()
        self._last_success.clear()
        self._last_failure.clear()
        self._next_probe.clear()
        self._backoff.clear()
        self._fail_count.clear()
