# -*- coding: utf-8 -*-
"""自进化运行时两大问题修复的 TDD 测试。

问题 1（KILO reasoning token 浪费）：
    实测 KILO 免费模型 60 秒只产 1550 reasoning tokens、content=0，
    早期中止阈值 85%×max_tokens=3481 永远触不到 → 60s 白耗 API 调用。
    修复：新增时间维度中止——纯 reasoning 流持续超 REASONING_ONLY_TIMEOUT 秒
    且 reasoning 已积累 >200 tokens 即断流。

问题 2（evo_state 日志风暴）：
    同一秒内几十条 "进化动作 add_retry_rule -> fetch_webpage 标记为无效" WARNING。
    根因：N 个同 (action_type, target) 的 action_id 各自独立触达阈值，
    每个都打一条 WARNING。修复：同组合已有 ineffective 条目时降级 debug。
"""
from __future__ import annotations

import logging
import time

import pytest


# ════════════════════════════════════════════════════════════
# 1. reasoning 时间维度早期中止
# ════════════════════════════════════════════════════════════


def _make_client(model="test-model", **kwargs):
    """构造 LlmClient 实例（不发起网络请求）。"""
    from auto_evolve.engine.llm_rsi import LlmClient

    return LlmClient(
        base_url="http://localhost:1234/v1",
        model=model,
        api_key="",
        **kwargs,
    )


class TestReasoningOnlyTimeoutConfig:
    """_reasoning_only_timeout 配置可从环境变量读取。"""

    def test_default_timeout_45s(self, monkeypatch):
        monkeypatch.delenv("YZT_LLM_REASONING_ONLY_TIMEOUT", raising=False)
        c = _make_client()
        assert c._reasoning_only_timeout == 45.0

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_REASONING_ONLY_TIMEOUT", "30")
        c = _make_client()
        assert c._reasoning_only_timeout == 30.0

    def test_invalid_env_falls_back(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_REASONING_ONLY_TIMEOUT", "abc")
        c = _make_client()
        assert c._reasoning_only_timeout == 45.0


class TestShouldAbortReasoningOnly:
    """_should_abort_reasoning_only 决策逻辑。"""

    def test_content_present_never_abort(self):
        c = _make_client()
        abort, _ = c._should_abort_reasoning_only(
            content_len=10, reasoning_est=5000, elapsed=120.0, max_tokens=4096,
        )
        assert abort is False

    def test_token_exhausted_aborts(self):
        """原 85% 阈值仍然生效。"""
        c = _make_client()
        abort, cause = c._should_abort_reasoning_only(
            content_len=0, reasoning_est=3500, elapsed=10.0, max_tokens=4096,
        )
        assert abort is True
        assert "token" in cause

    def test_time_exhausted_aborts(self):
        """时间维度：纯 reasoning 超 45s 且 reasoning>200 → 中止。"""
        c = _make_client()
        abort, cause = c._should_abort_reasoning_only(
            content_len=0, reasoning_est=800, elapsed=50.0, max_tokens=4096,
        )
        assert abort is True
        assert "time" in cause

    def test_time_exhausted_kilo_scenario(self):
        """KILO 实测场景：60s 产 1550 reasoning tokens、content=0。
        在 45s 时 reasoning≈1160 > 200 → 应中止，省 15s。"""
        c = _make_client()
        abort, _ = c._should_abort_reasoning_only(
            content_len=0, reasoning_est=1160, elapsed=45.1, max_tokens=4096,
        )
        assert abort is True

    def test_short_elapsed_no_abort(self):
        """刚开始推理（<45s）不中止，给模型思考时间。"""
        c = _make_client()
        abort, _ = c._should_abort_reasoning_only(
            content_len=0, reasoning_est=500, elapsed=20.0, max_tokens=4096,
        )
        assert abort is False

    def test_time_exhausted_but_low_reasoning_no_abort(self):
        """超时但 reasoning 积累极少（<200）→ 可能是网络卡顿而非推理烧钱，不中止。"""
        c = _make_client()
        abort, _ = c._should_abort_reasoning_only(
            content_len=0, reasoning_est=50, elapsed=50.0, max_tokens=4096,
        )
        assert abort is False

    def test_custom_timeout_respected(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_REASONING_ONLY_TIMEOUT", "20")
        c = _make_client()
        abort, _ = c._should_abort_reasoning_only(
            content_len=0, reasoning_est=400, elapsed=25.0, max_tokens=4096,
        )
        assert abort is True


# ════════════════════════════════════════════════════════════
# 2. evo_state ineffective 标记日志去重
# ════════════════════════════════════════════════════════════


def _store(tmp_path, name="evo_state_store"):
    from auto_evolve.engine.evo_state import EvolutionStateStore

    d = tmp_path / name
    d.mkdir(parents=True, exist_ok=True)
    return EvolutionStateStore(str(d))


def _trigger_to_ineffective(store, action_id, rounds=5):
    """把一个 action 触发 rounds 次（全部无效），使其达到 ineffective 门槛。"""
    for i in range(rounds):
        store.trigger(action_id, effective=False, round_no=i + 1, channel="test")


class TestIneffectiveLogDedup:
    """同 (action_type, target) 组合的重复 ineffective 标记只打一条 WARNING。"""

    def test_first_marking_logs_warning(self, tmp_path, caplog):
        store = _store(tmp_path)
        aid = store.record_applied("add_retry_rule", "fetch_webpage", {"k": "v1"})
        with caplog.at_level(logging.WARNING, logger="yzt.engine.evo_state"):
            _trigger_to_ineffective(store, aid)
        warnings = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "标记为无效" in r.getMessage()
        ]
        assert len(warnings) == 1

    def test_duplicate_pair_marks_silently(self, tmp_path, caplog):
        """同 (action_type, target) 第二个 action_id 标记时降级 debug，不再 WARNING。"""
        store = _store(tmp_path)
        aid1 = store.record_applied("add_retry_rule", "fetch_webpage", {"k": "v1"})
        aid2 = store.record_applied("add_retry_rule", "fetch_webpage", {"k": "v2"})
        with caplog.at_level(logging.DEBUG, logger="yzt.engine.evo_state"):
            _trigger_to_ineffective(store, aid1)
            _trigger_to_ineffective(store, aid2)
        warnings = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "标记为无效" in r.getMessage()
        ]
        debugs = [
            r for r in caplog.records
            if r.levelno == logging.DEBUG and "再次标记为无效" in r.getMessage()
        ]
        # 只有第一条打 WARNING
        assert len(warnings) == 1
        # 第二条降级为 debug
        assert len(debugs) == 1

    def test_different_pair_still_logs_warning(self, tmp_path, caplog):
        """不同 (action_type, target) 组合各自打 WARNING，不受去重影响。"""
        store = _store(tmp_path)
        aid1 = store.record_applied("add_retry_rule", "fetch_webpage", {"k": "v1"})
        aid2 = store.record_applied("add_retry_rule", "search_documents", {"k": "v2"})
        with caplog.at_level(logging.WARNING, logger="yzt.engine.evo_state"):
            _trigger_to_ineffective(store, aid1)
            _trigger_to_ineffective(store, aid2)
        warnings = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "标记为无效" in r.getMessage()
        ]
        assert len(warnings) == 2

    def test_marking_semantics_unchanged(self, tmp_path):
        """去重只影响日志级别，不影响标记本身——两个 action 都应变 ineffective。"""
        store = _store(tmp_path)
        aid1 = store.record_applied("add_retry_rule", "fetch_webpage", {"k": "v1"})
        aid2 = store.record_applied("add_retry_rule", "fetch_webpage", {"k": "v2"})
        _trigger_to_ineffective(store, aid1)
        _trigger_to_ineffective(store, aid2)
        e1 = next(e for e in store.all() if e.action_id == aid1)
        e2 = next(e for e in store.all() if e.action_id == aid2)
        assert e1.status == "ineffective"
        assert e2.status == "ineffective"

    def test_many_duplicates_only_one_warning(self, tmp_path, caplog):
        """模拟日志风暴场景：10 个同类型 action_id 同批触发，只 1 条 WARNING。"""
        store = _store(tmp_path)
        aids = [
            store.record_applied("add_retry_rule", "fetch_webpage", {"k": f"v{i}"})
            for i in range(10)
        ]
        with caplog.at_level(logging.WARNING, logger="yzt.engine.evo_state"):
            for aid in aids:
                _trigger_to_ineffective(store, aid)
        warnings = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "标记为无效" in r.getMessage()
        ]
        assert len(warnings) == 1
        # 全部都被标记
        assert all(
            e.status == "ineffective" for e in store.all()
        )


# ════════════════════════════════════════════════════════════
# 3. 自适应 reasoning 超时（连续中止时缩短等待）
# ════════════════════════════════════════════════════════════


class TestAdaptiveReasoningTimeout:
    """连续 reasoning 时间中止时自适应缩短超时，避免慢模型每轮白耗 45-60s。

    生产实测：KILO 连续 reasoning 中止时每轮白耗 45-60s，冷却仅 30s 后又
    重试同样失败。修复：维护 _reasoning_abort_streak 连续中止计数——
    streak=0 → 基础超时 45s；streak>=2 → 45×0.4=18s；streak>=4 →
    45×0.2=9s（下限 10s）。streak 在时间维度中止时 +1，有 content 产出时归零。
    """

    def test_streak_starts_at_zero(self):
        c = _make_client()
        assert c._reasoning_abort_streak == 0

    def test_streak_increments_on_time_abort(self):
        c = _make_client()
        c._should_abort_reasoning_only(0, 400, 50.0, 4096)
        assert c._reasoning_abort_streak == 1

    def test_streak_not_incremented_on_token_abort(self):
        """token 维度中止不减 streak——那是快模型预算耗尽，不是慢模型白耗。"""
        c = _make_client()
        c._should_abort_reasoning_only(0, 4000, 5.0, 4096)  # token>85%, 时间很短
        assert c._reasoning_abort_streak == 0

    def test_streak_resets_on_content(self):
        """有 content 产出时 streak 归零——模型恢复正常，不再缩短超时。"""
        c = _make_client()
        c._reasoning_abort_streak = 3
        c._should_abort_reasoning_only(100, 400, 50.0, 4096)  # content_len>0
        assert c._reasoning_abort_streak == 0

    def test_effective_timeout_default_streak0(self):
        c = _make_client()
        assert c._effective_reasoning_timeout() == 45.0

    def test_effective_timeout_streak2(self):
        c = _make_client()
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(18.0)

    def test_effective_timeout_streak4_floor(self):
        """streak>=4 时 45×0.2=9s，但下限 10s。"""
        c = _make_client()
        c._reasoning_abort_streak = 4
        assert c._effective_reasoning_timeout() == 10.0

    def test_effective_timeout_floor_10s_long_streak(self):
        c = _make_client()
        c._reasoning_abort_streak = 10
        assert c._effective_reasoning_timeout() == 10.0

    def test_effective_timeout_custom_base(self, monkeypatch):
        """自定义基础超时 30s 也按比例适配。"""
        monkeypatch.setenv("YZT_LLM_REASONING_ONLY_TIMEOUT", "30")
        c = _make_client()
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(12.0)
        c._reasoning_abort_streak = 4
        assert c._effective_reasoning_timeout() == 10.0  # max(30×0.2=6, 10)

    def test_adaptive_abort_streak2(self):
        """streak=2 时有效超时 18s → elapsed=20s 即中止（原来 45s 不中止）。"""
        c = _make_client()
        c._reasoning_abort_streak = 2
        abort, cause = c._should_abort_reasoning_only(
            0, 400, 20.0, 4096,
        )
        assert abort is True
        assert "time>" in cause

    def test_adaptive_no_abort_streak2_below(self):
        """streak=2 时有效超时 18s → elapsed=15s 不中止。"""
        c = _make_client()
        c._reasoning_abort_streak = 2
        abort, _ = c._should_abort_reasoning_only(
            0, 400, 15.0, 4096,
        )
        assert abort is False


# ════════════════════════════════════════════════════════════
# 3b. 推理型模型 streak 温和缩减（恶性循环修复 2026-11-18）
# ════════════════════════════════════════════════════════════


class TestThinkingModelMildStreakReduction:
    """推理型模型 reasoning 中止 streak 缩减必须温和。

    恶性循环根因（2026-11-18 Ark 实测）：
    deepseek-v4-pro reasoning 需 60-90s，基础超时 120s 刚好够。
    chat() 内最多 3 次 _try_once（主→兜底→破冷却回主），streak 累积到
    2 后，旧逻辑砍到 120×0.4=48s → 推理型模型 48s 内不可能完成推理 →
    必然中止 → streak 更高 → 超时更短 → 永远产不出 content。

    修复：推理型模型 streak 缩减温和——streak>=2 → ×0.9，streak>=4 →
    ×0.8，无 10s 下限。非推理型模型保持原有激进缩减（×0.4/×0.2/10s）。
    """

    def test_thinking_model_streak0_full_timeout(self):
        """推理型模型 streak=0 时获得完整基础超时。"""
        c = _make_client(model="deepseek-v4-pro")
        assert c._effective_reasoning_timeout() == 45.0

    def test_thinking_model_streak2_mild_reduction(self):
        """推理型模型 streak=2 时 ×0.9（45→40.5s），而非 ×0.4=18s。"""
        c = _make_client(model="deepseek-v4-pro")
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(40.5)

    def test_thinking_model_streak4_mild_reduction(self):
        """推理型模型 streak=4 时 ×0.8（45→36s），而非 ×0.2=9s/下限10s。"""
        c = _make_client(model="deepseek-v4-pro")
        c._reasoning_abort_streak = 4
        assert c._effective_reasoning_timeout() == pytest.approx(36.0)

    def test_thinking_model_no_10s_floor(self):
        """推理型模型无 10s 下限——超长 streak 仍为 0.8×base。"""
        c = _make_client(model="deepseek-v4-pro")
        c._reasoning_abort_streak = 10
        assert c._effective_reasoning_timeout() == pytest.approx(36.0)

    def test_thinking_model_ark_deepseek_120s(self):
        """Ark deepseek-v4-pro 120s 基础超时：streak=2 → 108s（修复 48s 恶性循环）。

        生产场景：chat() 内主端点中止(streak=1)→兜底中止(streak=2)→
        破冷却回主端点时旧逻辑 120×0.4=48s 不够 reasoning → 死循环。
        修复后 streak=2 → 120×0.9=108s，足够完成 60-90s 推理。
        """
        c = _make_client(model="deepseek-v4-pro")
        c._reasoning_only_timeout = 120.0
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(108.0)

    def test_thinking_model_ark_glm_flash(self):
        """Ark glm-5.3-flash 同样享受温和缩减。"""
        c = _make_client(model="glm-5.3-flash")
        c._reasoning_only_timeout = 120.0
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(108.0)

    def test_thinking_model_custom_base_ratio(self):
        """自定义基础超时 30s 也按 0.9/0.8 比例缩减。"""
        c = _make_client(model="kimi-k2.8-preview")
        c._reasoning_only_timeout = 30.0
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(27.0)
        c._reasoning_abort_streak = 4
        assert c._effective_reasoning_timeout() == pytest.approx(24.0)

    # ── 非推理型模型向后兼容（保持激进缩减不变）──

    def test_non_thinking_model_streak2_unchanged(self):
        """非推理型模型 streak=2 仍 ×0.4=18s（向后兼容）。"""
        c = _make_client(model="test-model")
        c._reasoning_abort_streak = 2
        assert c._effective_reasoning_timeout() == pytest.approx(18.0)

    def test_non_thinking_model_streak4_unchanged(self):
        """非推理型模型 streak=4 仍 max(45×0.2, 10)=10s（向后兼容）。"""
        c = _make_client(model="test-model")
        c._reasoning_abort_streak = 4
        assert c._effective_reasoning_timeout() == 10.0

    def test_non_thinking_model_long_streak_unchanged(self):
        """非推理型模型超长 streak 仍 10s 下限（向后兼容）。"""
        c = _make_client(model="test-model")
        c._reasoning_abort_streak = 10
        assert c._effective_reasoning_timeout() == 10.0

    # ── 推理型模型 _should_abort_reasoning_only 集成验证 ──

    def test_thinking_model_streak2_not_aborted_at_100s(self):
        """推理型模型 120s 基础超时，streak=2 有效 108s → 100s 不中止。

        旧逻辑 streak=2 → 48s → 100s 会被中止（恶性循环）。
        修复后 108s → 100s 不中止，模型有机会完成推理产出 content。
        """
        c = _make_client(model="deepseek-v4-pro")
        c._reasoning_only_timeout = 120.0
        c._reasoning_abort_streak = 2
        abort, _ = c._should_abort_reasoning_only(
            0, 500, 100.0, 4096,
        )
        assert abort is False

    def test_thinking_model_streak2_aborted_at_110s(self):
        """推理型模型 streak=2 有效 108s → 110s 仍会中止（防无限等待）。"""
        c = _make_client(model="deepseek-v4-pro")
        c._reasoning_only_timeout = 120.0
        c._reasoning_abort_streak = 2
        abort, cause = c._should_abort_reasoning_only(
            0, 500, 110.0, 4096,
        )
        assert abort is True
        assert "time>" in cause


# ════════════════════════════════════════════════════════════
# 4. streak 跨 chat() 调用死亡螺旋修复
# ════════════════════════════════════════════════════════════


class TestStreakResetPerChatCall:
    """chat() 每次调用应重置 _reasoning_abort_streak，防止跨轮死亡螺旋。

    生产实测（2026-11-17 Round 705+）：streak 是实例级计数器，跨 chat()
    调用累积。一旦 streak>=4，有效超时降到 10s（_effective_reasoning_timeout
    下限），推理模型 10s 内不可能完成推理阶段 → 每次请求都被早期中止 →
    streak 永不归零 → 系统永久卡死在空回复。两处端点（KILO 主 + LM Studio
    兜底）均被波及，daemon 连续多轮 Adopted=0。
    修复：chat() 开头重置 streak=0，每次调用获得全新的 45s 超时机会。
    """

    @pytest.fixture(autouse=True)
    def _reset_fail_scopes(self):
        """每个测试前后清空模块级熔断状态，避免跨测试冷却泄漏。

        _LLM_FAIL_SCOPES 是模块级缓存（按 scope 共享），前一个测试设置的
        cooldown_until 会让后一个测试的新客户端直接进入冷却分支、跳过
        _try_once，导致 mock 不被调用。
        """
        from auto_evolve.engine.llm_rsi import _LLM_FAIL_LOCK, _LLM_FAIL_SCOPES
        with _LLM_FAIL_LOCK:
            _LLM_FAIL_SCOPES.clear()
        yield
        with _LLM_FAIL_LOCK:
            _LLM_FAIL_SCOPES.clear()

    def test_chat_resets_streak_before_try_once(self, monkeypatch):
        """chat() 在调用 _try_once 前重置 streak——即使上次累积到 10。"""
        c = _make_client()
        c._reasoning_abort_streak = 10
        assert c._effective_reasoning_timeout() == 10.0  # 死亡螺旋状态

        captured = {}

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            captured["streak"] = c._reasoning_abort_streak
            captured["timeout"] = c._effective_reasoning_timeout()
            return "", False, False

        monkeypatch.setattr(c, "health_check", lambda: True)
        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        c.chat([{"role": "user", "content": "hi"}])

        # 关键断言：_try_once 被调用时 streak 已重置，超时恢复 45s
        assert captured["streak"] == 0
        assert captured["timeout"] == 45.0

    def test_death_spiral_broken_across_calls(self, monkeypatch):
        """跨调用死亡螺旋断开：上轮 streak 累积不影响下轮首次尝试的 45s 超时。"""
        c = _make_client()
        monkeypatch.setattr(c, "health_check", lambda: True)

        timeouts = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            timeouts.append(c._effective_reasoning_timeout())
            c._reasoning_abort_streak += 1  # 模拟 _should_abort_reasoning_only 的 streak 累积
            return "", False, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)

        # 第一轮：streak 从 0 开始，_try_once 失败后累积
        c.chat([{"role": "user", "content": "round1"}])
        assert c._reasoning_abort_streak >= 1  # 第一轮累积了 streak
        assert timeouts[0] == 45.0  # 第一轮首次尝试: 45s

        # 清除冷却（模拟冷却过期后下一轮开始）
        c._fail_state["cooldown_until"] = 0.0
        c._fail_state["fail_count"] = 0

        # 第二轮：chat() 应重置 streak，首次尝试恢复 45s（而非 10s 死亡螺旋）
        c.chat([{"role": "user", "content": "round2"}])
        assert timeouts[-1] == 45.0  # 第二轮首次尝试: 45s，不是 10s

    def test_streak_accumulates_within_single_chat_call(self, monkeypatch):
        """单次 chat() 内 streak 仍可累积——自适应缩短在调用内仍然有效。

        这确保修复不会过度：重置只发生在 chat() 入口，调用内的多次
        _try_once 仍按 streak 自适应缩短，避免单轮内白耗过多时间。
        """
        c = _make_client()
        monkeypatch.setattr(c, "health_check", lambda: True)

        streaks_seen = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            streaks_seen.append(c._reasoning_abort_streak)
            c._reasoning_abort_streak += 1
            return "", False, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        # 配置兜底端点，让 chat() 走多次 _try_once（主→兜底→主重试）
        c._fallback_enabled = True
        c.fallback_base_url = "http://localhost:9999/v1"
        c.fallback_model = "fallback-model"
        c.fallback_api_key = ""
        monkeypatch.setattr(c, "is_available", lambda *a, **k: True)

        c.chat([{"role": "user", "content": "hi"}])
        # 第一次 _try_once 时 streak=0（被 chat() 重置）
        assert streaks_seen[0] == 0
        # 后续 _try_once 时 streak 递增（调用内自适应有效）
        assert len(streaks_seen) >= 2  # 至少主+兜底两次
        assert streaks_seen[1] > streaks_seen[0]


# ════════════════════════════════════════════════════════════
# 4. 推理型模型动态预算封顶 + content 生成时间熔断
#    （Ark deepseek-v4-pro content 6483+ tokens / 10+ 分钟修复）
# ════════════════════════════════════════════════════════════


class TestThinkingBudgetCapConfig:
    """_thinking_budget_cap 配置（推理型模型动态预算封顶）。"""

    def test_default_cap_16384(self, monkeypatch):
        monkeypatch.delenv("YZT_LLM_THINKING_BUDGET_CAP", raising=False)
        c = _make_client()
        assert c._thinking_budget_cap == 16384

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_THINKING_BUDGET_CAP", "8192")
        c = _make_client()
        assert c._thinking_budget_cap == 8192

    def test_invalid_env_falls_back(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_THINKING_BUDGET_CAP", "abc")
        c = _make_client()
        assert c._thinking_budget_cap == 16384


class TestComputeThinkingBudget:
    """_compute_thinking_budget 动态预算封顶计算。

    修复背景（2026-11-18 Ark 实测）：ctx=131072×45%=58982，
    deepseek-v4-pro 在 58982 预算下持续产出 content 6483+ tokens /
    10+ 分钟，严重拖慢进化轮次。封顶 16384 防止无限生成。
    """

    def test_ctx_131072_capped_at_16384(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "131072")
        c = _make_client(model="deepseek-v4-pro")
        # raw = 131072 * 0.45 = 58982, capped at 16384
        assert c._compute_thinking_budget(4000) == 16384

    def test_ctx_32768_below_cap_unchanged(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "32768")
        c = _make_client(model="deepseek-v4-pro")
        # raw = 32768 * 0.45 = 14745, below cap 16384 → unchanged
        assert c._compute_thinking_budget(4000) == 14745

    def test_ctx_8192_minimum_8192(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "8192")
        c = _make_client(model="deepseek-v4-pro")
        # raw = max(8192 * 0.45, 8192) = max(3686, 8192) = 8192
        assert c._compute_thinking_budget(4000) == 8192

    def test_custom_cap_via_env(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "131072")
        monkeypatch.setenv("YZT_LLM_THINKING_BUDGET_CAP", "8192")
        c = _make_client(model="deepseek-v4-pro")
        # raw = 58982, custom cap = 8192
        assert c._compute_thinking_budget(4000) == 8192

    def test_cap_not_below_minimum_8192(self, monkeypatch):
        """封顶值不应低于最低 8192——cap=4000 时仍保 8192 下限。"""
        monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "131072")
        monkeypatch.setenv("YZT_LLM_THINKING_BUDGET_CAP", "4000")
        c = _make_client(model="deepseek-v4-pro")
        # max(58982, 8192) = 58982, min(58982, 4000) = 4000
        # 但最低 8192 优先 → 实际 8192
        assert c._compute_thinking_budget(4000) == 8192


class TestContentPhaseTimeoutConfig:
    """_content_phase_timeout 配置（content 生成时间熔断）。"""

    def test_default_timeout_120s(self, monkeypatch):
        monkeypatch.delenv("YZT_LLM_CONTENT_PHASE_TIMEOUT", raising=False)
        c = _make_client()
        assert c._content_phase_timeout == 120.0

    def test_env_override(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_CONTENT_PHASE_TIMEOUT", "60")
        c = _make_client()
        assert c._content_phase_timeout == 60.0

    def test_invalid_env_falls_back(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_CONTENT_PHASE_TIMEOUT", "xyz")
        c = _make_client()
        assert c._content_phase_timeout == 120.0


class TestShouldAbortContentPhase:
    """_should_abort_content_phase 决策逻辑（content 生成螺旋防护）。

    修复背景（2026-11-18 Ark 实测）：deepseek-v4-pro 开始产出 content 后
    持续生成 6483+ tokens / 10+ 分钟（reasoning 仅 217 tokens），
    无任何机制中止 content 阶段，单次生成拖垮整轮进化。
    """

    def test_no_content_no_abort(self):
        """无 content 时不触发 content 熔断（由 reasoning 中止接管）。"""
        c = _make_client()
        abort, cause = c._should_abort_content_phase(0, 200.0)
        assert abort is False
        assert cause == ""

    def test_content_under_timeout_no_abort(self):
        c = _make_client()
        abort, cause = c._should_abort_content_phase(5000, 60.0)
        assert abort is False
        assert cause == ""

    def test_content_over_timeout_abort(self):
        c = _make_client()
        abort, cause = c._should_abort_content_phase(5000, 130.0)
        assert abort is True
        assert "content_phase>120s" in cause

    def test_content_at_exact_timeout_no_abort(self):
        """恰好等于超时不熔断（> 才触发，边界值不误杀）。"""
        c = _make_client()
        abort, cause = c._should_abort_content_phase(5000, 120.0)
        assert abort is False

    def test_custom_timeout_via_env(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_CONTENT_PHASE_TIMEOUT", "60")
        c = _make_client()
        abort, cause = c._should_abort_content_phase(5000, 70.0)
        assert abort is True
        assert "content_phase>60s" in cause

    def test_tiny_content_over_timeout_still_aborts(self):
        """即使 content 很少，只要 content 阶段超时就熔断——
        防止模型在 content 阶段低速滴漏（每 5s 产 1 token 无限拖延）。"""
        c = _make_client()
        abort, cause = c._should_abort_content_phase(50, 150.0)
        assert abort is True


# ════════════════════════════════════════════════════════════
# 5. 兜底模型螺旋熔断器
#    （Ark glm-5.3-flash 兜底每次 reasoning 螺旋 120s 零产出修复）
# ════════════════════════════════════════════════════════════


class TestFallbackSpiralConfig:
    """兜底螺旋熔断器配置。"""

    def test_default_threshold_2(self, monkeypatch):
        monkeypatch.delenv("YZT_LLM_FALLBACK_SPIRAL_THRESHOLD", raising=False)
        c = _make_client()
        assert c._fallback_spiral_threshold == 2

    def test_default_cooldown_600s(self, monkeypatch):
        monkeypatch.delenv("YZT_LLM_FALLBACK_SPIRAL_COOLDOWN", raising=False)
        c = _make_client()
        assert c._fallback_spiral_cooldown == 600.0

    def test_env_override_threshold(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_FALLBACK_SPIRAL_THRESHOLD", "3")
        c = _make_client()
        assert c._fallback_spiral_threshold == 3

    def test_env_override_cooldown(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_FALLBACK_SPIRAL_COOLDOWN", "300")
        c = _make_client()
        assert c._fallback_spiral_cooldown == 300.0

    def test_invalid_env_threshold_falls_back(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_FALLBACK_SPIRAL_THRESHOLD", "abc")
        c = _make_client()
        assert c._fallback_spiral_threshold == 2

    def test_invalid_env_cooldown_falls_back(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_FALLBACK_SPIRAL_COOLDOWN", "xyz")
        c = _make_client()
        assert c._fallback_spiral_cooldown == 600.0


class TestShouldSkipFallback:
    """_should_skip_fallback 熔断判定。"""

    def test_initial_state_no_skip(self):
        c = _make_client()
        skip, reason = c._should_skip_fallback()
        assert skip is False
        assert reason == ""

    def test_active_breaker_skips(self):
        c = _make_client()
        c._fallback_spiral_until = time.time() + 300
        skip, reason = c._should_skip_fallback()
        assert skip is True
        assert "spiral" in reason.lower()

    def test_expired_breaker_no_skip(self):
        c = _make_client()
        c._fallback_spiral_until = time.time() - 1
        skip, reason = c._should_skip_fallback()
        assert skip is False


class TestRecordFallbackSpiral:
    """_record_fallback_spiral 计数与触发。"""

    def test_first_failure_no_break(self):
        c = _make_client()
        triggered = c._record_fallback_spiral()
        assert triggered is False
        assert c._fallback_spiral_count == 1
        assert c._fallback_spiral_until == 0.0

    def test_second_failure_triggers_break(self):
        c = _make_client()
        c._record_fallback_spiral()
        triggered = c._record_fallback_spiral()
        assert triggered is True
        assert c._fallback_spiral_count == 2
        assert c._fallback_spiral_until > time.time()

    def test_custom_threshold_3(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_FALLBACK_SPIRAL_THRESHOLD", "3")
        c = _make_client()
        c._record_fallback_spiral()
        c._record_fallback_spiral()
        assert c._record_fallback_spiral() is True

    def test_cooldown_duration_correct(self, monkeypatch):
        monkeypatch.setenv("YZT_LLM_FALLBACK_SPIRAL_COOLDOWN", "120")
        c = _make_client()
        before = time.time()
        c._record_fallback_spiral()
        c._record_fallback_spiral()
        after = time.time()
        assert before + 120 <= c._fallback_spiral_until <= after + 120


class TestResetFallbackSpiral:
    """_reset_fallback_spiral 成功重置。"""

    def test_reset_clears_count_and_breaker(self):
        c = _make_client()
        c._record_fallback_spiral()
        c._record_fallback_spiral()
        assert c._fallback_spiral_until > 0
        c._reset_fallback_spiral()
        assert c._fallback_spiral_count == 0
        assert c._fallback_spiral_until == 0.0


class TestFallbackSpiralIntegration:
    """chat() 集成：熔断激活时跳过兜底直试主端点。"""

    def test_breaker_active_skips_fallback(self, monkeypatch):
        """熔断激活时，chat() 不调用兜底 _try_once。"""
        c = _make_client()
        monkeypatch.setattr(c, "health_check", lambda: True)

        call_log = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            call_log.append(model)
            return "", False, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        c._fallback_enabled = True
        c.fallback_base_url = "http://localhost:9999/v1"
        c.fallback_model = "fallback-model"
        c.fallback_api_key = ""
        monkeypatch.setattr(c, "is_available", lambda *a, **k: True)

        c._fallback_spiral_until = time.time() + 300

        c.chat([{"role": "user", "content": "hi"}])
        assert "fallback-model" not in call_log

    def test_breaker_expired_tries_fallback(self, monkeypatch):
        """熔断过期后，chat() 正常调用兜底。"""
        c = _make_client()
        monkeypatch.setattr(c, "health_check", lambda: True)

        call_log = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            call_log.append(model)
            if model == c.fallback_model:
                return "fallback-reply", True, False
            return "", False, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        c._fallback_enabled = True
        c.fallback_base_url = "http://localhost:9999/v1"
        c.fallback_model = "fallback-model"
        c.fallback_api_key = ""
        monkeypatch.setattr(c, "is_available", lambda *a, **k: True)

        c._fallback_spiral_until = time.time() - 1

        reply = c.chat([{"role": "user", "content": "hi"}])
        assert "fallback-model" in call_log
        assert reply == "fallback-reply"

    def test_consecutive_failures_trigger_breaker(self, monkeypatch):
        """连续2次兜底无产出后，第3次 chat() 跳过兜底。"""
        c = _make_client()
        monkeypatch.setattr(c, "health_check", lambda: True)

        fallback_calls = []

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            if model == c.fallback_model:
                fallback_calls.append(1)
            return "", False, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        c._fallback_enabled = True
        c.fallback_base_url = "http://localhost:9999/v1"
        c.fallback_model = "fallback-model"
        c.fallback_api_key = ""
        monkeypatch.setattr(c, "is_available", lambda *a, **k: True)

        # 第1轮
        c.chat([{"role": "user", "content": "r1"}])
        assert len(fallback_calls) == 1
        assert c._fallback_spiral_count == 1

        # 清除主端点冷却
        c._fail_state["cooldown_until"] = 0.0
        c._fail_state["fail_count"] = 0

        # 第2轮 → 触发熔断
        c.chat([{"role": "user", "content": "r2"}])
        assert len(fallback_calls) == 2
        assert c._fallback_spiral_count == 2
        assert c._fallback_spiral_until > time.time()

        # 清除主端点冷却
        c._fail_state["cooldown_until"] = 0.0
        c._fail_state["fail_count"] = 0

        # 第3轮 → 熔断激活，兜底不再被调用
        c.chat([{"role": "user", "content": "r3"}])
        assert len(fallback_calls) == 2

    def test_main_success_resets_fallback_spiral(self, monkeypatch):
        """主端点成功产出时必须重置兜底螺旋计数。

        生产事故（2026-11-18 Ark 实测）：主端点恢复成功后 spiral 计数
        不重置，跨轮累积到 3 次（日志 spiral_break(3 consecutive)），
        即使主端点已稳定产出，熔断冷却窗仍反复被刷新。

        修复不变式：主端点成功 = 系统恢复 → spiral 计数与熔断状态归零。
        """
        c = _make_client()
        monkeypatch.setattr(c, "health_check", lambda: True)

        # 清理前序测试遗留的共享 _fail_state（模块级 _LLM_FAIL_SCOPES）
        c._fail_state["cooldown_until"] = 0.0
        c._fail_state["fail_count"] = 0

        def _fake_try_once(base_url, model, api_key, messages, temperature, max_tokens):
            if model == c.model:
                return "main-reply", True, False
            return "", False, False

        monkeypatch.setattr(c, "_try_once", _fake_try_once)
        c._fallback_enabled = True
        c.fallback_base_url = "http://localhost:9999/v1"
        c.fallback_model = "fallback-model"
        c.fallback_api_key = ""
        monkeypatch.setattr(c, "is_available", lambda *a, **k: True)

        # 模拟已累积 2 次兜底螺旋 + 熔断激活
        c._record_fallback_spiral()
        c._record_fallback_spiral()
        assert c._fallback_spiral_count == 2
        assert c._fallback_spiral_until > time.time()

        # 主端点成功
        reply = c.chat([{"role": "user", "content": "hi"}])
        assert reply == "main-reply"
        # 主端点成功 → 螺旋计数与熔断必须重置
        assert c._fallback_spiral_count == 0, "主端点成功后螺旋计数必须归零"
        assert c._fallback_spiral_until == 0.0, "主端点成功后熔断状态必须清除"