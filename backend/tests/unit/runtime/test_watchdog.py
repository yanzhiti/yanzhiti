# -*- coding: utf-8 -*-
"""流式看门狗单测 —— 决定流式请求生死的组件必须有测试。

============================================================
检查背景（来自 Demo 通胀 vs 产品化 复盘）
============================================================

``runtime/watchdog.py`` 的 ``StreamWatchdog`` 是新增模块，被
``executor.py`` 的 ``AgentExecutor.run`` 直接使用，四层超时直接决定
流式请求是被中断还是继续。但在本轮批量改动中，该模块**没有任何配套
测试**——这正是"功能加了但没验证持续稳定"的 Demo 特征残留。

本文件按文章"评测集→异常→回退"逻辑，覆盖看门狗的全部公共契约：
- fatal_cap 按 tool_active 选择上限
- is_fatal 在 tool/模型空闲/总安全网三层触发
- should_notice 不刷屏（周期节流）且致命后不再 notice
- mark_activity 重置 idle 避免误杀等待审批
- 真实时间维度下的稳态行为

============================================================
"""

import time

import pytest

from yanzhiti.runtime.watchdog import (
    StreamWatchdog,
    WatchdogConfig,
    WatchdogState,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def cfg():
    """缩短周期，便于在测试里精确触发超时。"""
    return WatchdogConfig(
        stall_timeout=10.0,
        model_idle_max=30.0,
        tool_max=60.0,
        absolute_max=90.0,
    )


def _state(  # pylint: disable=too-many-arguments
    start: float,
    last_activity: float,
    last_notice: float,
    tool_active: bool = False,
    last_tool=None,
) -> WatchdogState:
    """构造一个 ``WatchdogState``。

    ⚠️ ``last_tool`` 必须显式给出，缺省取 ``start`` —— 与 dataclass 字段注释
    「无工具时为 start」以及生产 ``StreamWatchdog.__init__`` 的 ``last_tool=now``
    保持一致。

    历史坑（2026-09-16）：``is_fatal()`` 新增第三条判据
    ``no_tool_elapsed >= pure_text_max``（覆盖"持续吐相似文本"的退化死循环）后，
    本 helper 若省略 ``last_tool`` 就会落到 dataclass 默认值 ``0.0``，于是
    ``time.monotonic() - 0``（≈系统开机时长）恒 > ``pure_text_max`` →
    ``is_fatal()`` **恒为 True**，使 5 条与本判据无关的用例集体误红
    （test_not_fatal_fresh / test_absolute_max_not_triggered_before_cap /
    test_notice_after_stall_timeout / test_no_double_notice_within_period /
    test_mark_activity_resets_idle）。

    这是**测试构造了非现实状态**，不是生产缺陷：生产 ``__init__`` 显式传 ``now``。
    """
    return WatchdogState(
        start=start,
        last_activity=last_activity,
        last_notice=last_notice,
        tool_active=tool_active,
        last_tool=start if last_tool is None else last_tool,
    )


# ===========================================================================
# Part 1: fatal_cap 按 tool_active 选择上限
# ===========================================================================


class TestFatalCapSelection:
    """P0: 致命上限随 tool_active 切换。"""

    def test_model_idle_cap_when_tool_inactive(self, cfg):
        wd = StreamWatchdog(cfg)
        wd.set_tool_active(False)
        assert wd.fatal_cap() == cfg.model_idle_max

    def test_tool_cap_when_tool_active(self, cfg):
        wd = StreamWatchdog(cfg)
        wd.set_tool_active(True)
        assert wd.fatal_cap() == cfg.tool_max
        assert wd.fatal_cap() > cfg.model_idle_max

    def test_set_tool_active_toggles(self, cfg):
        wd = StreamWatchdog(cfg)
        wd.set_tool_active(True)
        assert wd.fatal_cap() == cfg.tool_max
        wd.set_tool_active(False)
        assert wd.fatal_cap() == cfg.model_idle_max


# ===========================================================================
# Part 2: is_fatal 三层触发
# ===========================================================================


class TestIsFatal:
    """P0: 致命判定覆盖 工具卡死 / 模型空闲 / 总安全网。"""

    def test_not_fatal_fresh(self, cfg):
        """刚启动、活跃 → 不致命。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now, last_activity=now, last_notice=now,
            tool_active=False,
        )
        assert wd.is_fatal() is False

    def test_fatal_on_model_idle(self, cfg):
        """模型空闲超过 model_idle_max → 致命。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - 5, last_activity=now - cfg.model_idle_max - 1,
            last_notice=now, tool_active=False,
        )
        assert wd.is_fatal() is True

    def test_fatal_on_tool_active(self, cfg):
        """tool_active 时按 tool_max 判定致命。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd.set_tool_active(True)
        wd._state = _state(
            start=now - 5, last_activity=now - cfg.tool_max - 1,
            last_notice=now, tool_active=True,
        )
        assert wd.is_fatal() is True

    def test_model_idle_under_tool_cap_not_fatal_when_tool_active(
        self, cfg,
    ):
        """tool_active 时，模型空闲时间只和 tool_max 比，不误杀。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd.set_tool_active(True)
        # idle 超过 model_idle_max 但远小于 tool_max
        wd._state = _state(
            start=now - 5, last_activity=now - cfg.model_idle_max - 5,
            last_notice=now, tool_active=True,
        )
        assert wd.is_fatal() is False

    def test_absolute_max_overrides_anyway(self, cfg):
        """总安全网：哪怕持续活跃，超过 absolute_max 也致命。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        # start 很久以前，但 last_activity 一直在刷新（活跃）
        wd._state = _state(
            start=now - cfg.absolute_max - 1,
            last_activity=now,  # 持续活跃
            last_notice=now, tool_active=False,
        )
        assert wd.is_fatal() is True

    def test_absolute_max_not_triggered_before_cap(self, cfg):
        """未到 absolute_max 且活跃 → 不致命。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - 1, last_activity=now, last_notice=now,
            tool_active=False,
        )
        assert wd.is_fatal() is False


# ===========================================================================
# Part 3: should_notice 节流 + 致命后不再 notice
# ===========================================================================


class TestShouldNotice:
    """P0: 非致命 stall notice 周期节流，致命后停发。"""

    def test_no_notice_before_stall_timeout(self, cfg):
        """活跃且未过 stall_timeout → 不发 notice。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now, last_activity=now, last_notice=now,
            tool_active=False,
        )
        assert wd.should_notice() is False

    def test_notice_after_stall_timeout(self, cfg):
        """超过 stall_timeout 且未致命 → 发一次 notice。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - 5,
            last_activity=now - cfg.stall_timeout - 1,
            last_notice=now - cfg.stall_timeout - 1,
            tool_active=False,
        )
        assert wd.should_notice() is True

    def test_no_notice_when_fatal(self, cfg):
        """致命后不再发 notice（避免刷屏）。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        # 已超过 model_idle_max → is_fatal True
        wd._state = _state(
            start=now - cfg.model_idle_max - 1,
            last_activity=now - cfg.model_idle_max - 1,
            last_notice=now - 999,  # 即便 notice 周期早过
            tool_active=False,
        )
        assert wd.is_fatal() is True
        assert wd.should_notice() is False

    def test_no_double_notice_within_period(self, cfg):
        """一次 notice 后，立即再查不应重复发（last_notice 已刷新）。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - 5,
            last_activity=now - cfg.stall_timeout - 1,
            last_notice=now - cfg.stall_timeout - 1,
            tool_active=False,
        )
        assert wd.should_notice() is True
        # 刚发过，last_notice 已更新到现在 → 不再发
        assert wd.should_notice() is False


# ===========================================================================
# Part 4: mark_activity 重置 idle（避免误杀等待审批）
# ===========================================================================


class TestMarkActivityReset:
    """P0: 真实 chunk 到达刷新 idle，避免把等待审批误判致命。"""

    def test_mark_activity_resets_idle(self, cfg):
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - 5,
            last_activity=now - cfg.model_idle_max - 1,  # 已超致命
            last_notice=now, tool_active=False,
        )
        assert wd.is_fatal() is True
        # 真实 chunk 到达
        wd.mark_activity()
        assert wd.is_fatal() is False

    def test_mark_activity_does_not_reset_elapsed(self, cfg):
        """mark_activity 只重置 idle，不重置总 elapsed（absolute_max 仍生效）。"""
        now = time.monotonic()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - cfg.absolute_max - 1,  # 总时长已超
            last_activity=now,  # 但持续活跃
            last_notice=now, tool_active=False,
        )
        wd.mark_activity()
        # idle 被刷新，但 elapsed 仍超 absolute_max → 仍致命
        assert wd.is_fatal() is True


# ===========================================================================
# Part 5: 真实时间维度稳态行为
# ===========================================================================


class TestRealTimeSteadyState:
    """P1: 用真实 sleep 验证 notice 周期与致命判定随时间推进。"""

    def test_notice_fires_after_real_stall(self, cfg):
        """缩短 stall_timeout 到极小，真实等待后应能发 notice。"""
        small = WatchdogConfig(
            stall_timeout=0.1, model_idle_max=30, tool_max=60,
            absolute_max=90,
        )
        wd = StreamWatchdog(small)
        # 不让其致命：持续 mark_activity 使 idle 很小，仅 stall 周期到
        time.sleep(0.15)
        # idle 很短（刚创建），但 stall_timeout 已到 → 应发 notice
        assert wd.should_notice() is True

    def test_fatal_after_real_model_idle(self, cfg):
        """真实等待超过 model_idle_max(缩短) → 致命。"""
        small = WatchdogConfig(
            stall_timeout=5, model_idle_max=0.2, tool_max=60,
            absolute_max=90,
        )
        wd = StreamWatchdog(small)
        time.sleep(0.25)
        assert wd.is_fatal() is True


# ===========================================================================
# Part 5: 纯文本退化保护（is_fatal 第三条判据）——09-16 新增
# ===========================================================================


class TestPureTextDegenerationGuard:
    """``is_fatal()`` 第三条判据：持续吐文本但久不调工具 → 致命。

    它专治"模型持续吐相似文本"的退化死循环——既不触发 idle（一直在吐 token，
    idle≈0），也无工具调用（绕过 ``tool_max``），此前只能靠 ``absolute_max``
    拖满 900s（09-16 根因：退化输出的假列表 1..900）。

    ⚠️ 该判据原先**零用例覆盖**，却把 5 条旧用例集体搞红（根因见 ``_state``
    docstring：测试构造了 ``last_tool=0.0`` 的非现实状态）。这里补上直接覆盖，
    避免它日后被误删而无人察觉。
    """

    def _cfg(self):
        # pure_text_max 缩短到 2s，便于确定性地构造"久未调工具"
        return WatchdogConfig(
            stall_timeout=10.0,
            model_idle_max=30.0,
            tool_max=60.0,
            pure_text_max=2.0,
            absolute_max=900.0,
        )

    def test_pure_text_degeneration_is_fatal(self):
        now = time.monotonic()
        wd = StreamWatchdog(self._cfg())
        wd._state = _state(
            start=now - 5,
            last_activity=now,             # idle≈0：一直在吐 token
            last_notice=now,
            tool_active=False,
            last_tool=now - 3,             # 3s > pure_text_max(2s) 未调工具
        )
        assert wd.is_fatal() is True

    def test_recent_tool_call_is_not_fatal(self):
        now = time.monotonic()
        wd = StreamWatchdog(self._cfg())
        wd._state = _state(
            start=now - 5,
            last_activity=now,
            last_notice=now,
            tool_active=False,
            last_tool=now - 0.5,           # 刚调过工具 → 不判退化
        )
        assert wd.is_fatal() is False

    def test_tool_active_stream_is_not_fatal(self):
        """工具执行中不算退化：由 ``tool_max`` 管，不看 ``pure_text_max``。"""
        now = time.monotonic()
        wd = StreamWatchdog(self._cfg())
        wd._state = _state(
            start=now - 5,
            last_activity=now,
            last_notice=now,
            tool_active=True,
            last_tool=now - 100,
        )
        assert wd.is_fatal() is False

    def test_pure_text_guard_mutation_flips(self):
        """变异对照：把 ``pure_text_max`` 调到极大（等价于删掉该判据）→ 退化流不再被
        判致命。这证明上面第一条断言**真的挂在这条判据上**，而不是被 idle/absolute
        别的判据顺带判真。"""
        now = time.monotonic()
        cfg = self._cfg()
        wd = StreamWatchdog(cfg)
        wd._state = _state(
            start=now - 5,
            last_activity=now,
            last_notice=now,
            tool_active=False,
            last_tool=now - 3,
        )
        assert wd.is_fatal() is True

        orig = cfg.pure_text_max
        cfg.pure_text_max = 1e9
        try:
            assert wd.is_fatal() is False      # 判据失效 → 不再致命
        finally:
            cfg.pure_text_max = orig
        assert wd.is_fatal() is True           # 还原后恢复
