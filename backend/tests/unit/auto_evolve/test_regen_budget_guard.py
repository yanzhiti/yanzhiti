"""整文件重生成的「上下文预算 vs 重生成守卫」一致性防护。

## 背景（真实取证）

`_improve_regenerate_file` 原本有两个互不一致的阈值：

  - `_truncate_for_context` 会把源码压到 **4000 字符**（本机 max_context_tokens
    = 8192 或 4096，减去整文件重生成预留的 6600 tokens 后算术为负，被 max() 钳位）
  - 而是否降级外科式编辑的 `regen_guard` 硬编码 **12000 字节**

落在 4000~12000 之间的文件会先被截断成「2000 头 + 2000 尾」，再被当作
「当前完整内容」送去整文件重生成（stage_b 里原话是「下面是文件的当前完整内容」）。
LLM 基于残片重生成必然丢符号 → 被门 3.5 保全检查 / API 回归保护拒掉 →
**一次数百秒的生成调用从一开始就注定失败**。

本仓库实测：3003 个 .py 中 1083 个（36.1%）落在该区间；auto_evolve/ 下 32.7%。

## 修复后的不变式

「是否需要转外科式编辑」必须与「源码是否会被截断」由同一个预算决定，
取 regen_guard 与上下文预算的**较严者**。

## 测试纪律

1. 双向：既要证明注定失败的调用被转走，也要证明合法的小文件不被误伤
   （只朝一边开的门迟早因误伤被人为关掉）。
2. 转向必须发生在**任何 LLM 调用之前** —— 否则省不下那次昂贵的生成。
   做法：给执行器的 llm 塞一个**只有 max_context_tokens、没有 chat** 的桩，
   实现若不小心走到生成路径就会 AttributeError。
"""
from __future__ import annotations

import pytest

from auto_evolve.engine.llm_rsi import EvolutionAction, EvolutionExecutor


# ── helpers ──────────────────────────────────────────────────────────────

class _FakeLlm:
    """只有 max_context_tokens、刻意不提供 chat。

    没有 chat 是刻意设计：一旦被测代码走到生成路径就会 AttributeError，
    从而证明「转外科式」的判断发生在调用 LLM 之前。
    """

    def __init__(self, ctx_tokens: int):
        self.max_context_tokens = ctx_tokens


def _make_file(tmp_path, size_chars: int, name: str = "target.py") -> str:
    """造一个**精确** size_chars 字符的 .py 文件（内容本身无关紧要）。"""
    base = "import os\n"
    pad = "# padding line\n"
    body = (base + pad * (size_chars // len(pad) + 2))[:size_chars]
    assert len(body) == size_chars, (len(body), size_chars)
    (tmp_path / name).write_text(body, encoding="utf-8")
    return name


def _action(**params) -> EvolutionAction:
    return EvolutionAction(
        action="improve_own_code",
        target="rsi_self",
        params=dict(params),
        reason="test",
    )


def _patch_surgical(monkeypatch, recorder=None):
    """把外科式编辑替换成可观测的哨兵。

    这里替换的是**同对象内的一条分支**，而非外部协作者；被测目标恰恰是
    「该选哪条分支」，不做替换就无法在不执行重活的前提下观察选择结果。
    """
    def _fake(self, r, h, a, pr):
        if recorder is not None:
            recorder.append((r, pr))
        return "SURGICAL"

    monkeypatch.setattr(EvolutionExecutor, "_surgical_improve_file", _fake)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """隔离环境变量，避免本机配置污染预算计算。"""
    for k in ("YZT_LLM_MAX_CONTEXT", "YZT_AGENT_REGEN_GUARD"):
        monkeypatch.delenv(k, raising=False)


# ── 1) 预算算术 ──────────────────────────────────────────────────────────

@pytest.mark.parametrize("ctx,expect_budget,expect_clamped", [
    (4096, 4000, True),     # 本机 LocalLlmClient 默认值，算术为负
    (8192, 4000, True),     # 守护 YZT_LLM_N_CTX 默认值：(8192-6600)*2=3184 < 4000
    (8600, 4000, True),     # 恰好等于下限 → 仍算被钳位
    (8601, 4002, False),    # 刚过线
    (32000, 50800, False),  # 代码里 YZT_LLM_MAX_CONTEXT 的默认兜底
])
def test_source_char_budget_math(ctx, expect_budget, expect_clamped):
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(ctx)
    budget, clamped = ex._source_char_budget()
    assert budget == expect_budget, f"ctx={ctx}"
    assert clamped is expect_clamped, f"ctx={ctx}"


def test_source_char_budget_falls_back_to_env(monkeypatch):
    """llm 上没有该属性时必须退回环境变量，且同样能判钳位。"""
    monkeypatch.setenv("YZT_LLM_MAX_CONTEXT", "4096")
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = None
    assert ex._source_char_budget() == (4000, True)


# ── 2) 核心：注定失败的调用必须被转走 ──────────────────────────────────

@pytest.mark.parametrize("ctx", [4096, 8192])
def test_over_budget_file_diverts_to_surgical(tmp_path, ctx, monkeypatch):
    """超过上下文预算（但仍远低于旧的 12000 阈值）必须转外科式编辑。

    这正是修复前「注定失败却照跑 6000 tokens」的区间。
    """
    rel = _make_file(tmp_path, 6000)
    recorder: list = []
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(ctx)          # 刻意无 chat —— 走到生成就炸
    _patch_surgical(monkeypatch, recorder)

    out = ex._improve_regenerate_file(
        rel, "hint", "rsi_self", _action(), str(tmp_path)
    )
    assert out == "SURGICAL"
    assert recorder == [(rel, str(tmp_path))]


def test_divert_happens_before_any_llm_call(tmp_path, monkeypatch):
    """转向必须早于任何 LLM 调用 —— 否则省不下那次昂贵的生成。"""
    rel = _make_file(tmp_path, 6000)
    recorder: list = []
    ex = EvolutionExecutor(data_dir="unused")
    _patch_surgical(monkeypatch, recorder)

    accessed = []

    class _Spy:
        max_context_tokens = 4096

        def __getattr__(self, item):
            accessed.append(item)
            raise AttributeError(item)

    ex.llm = _Spy()
    out = ex._improve_regenerate_file(
        rel, "hint", "rsi_self", _action(), str(tmp_path)
    )
    assert out == "SURGICAL"
    assert accessed == [], f"转向前不应触碰 llm，却被访问了: {accessed}"


# ── 3) 可观测性：钳位必须看得见 ───────────────────────────────────────

def test_truncate_warns_when_budget_clamped(caplog):
    """预算被钳位必须是 WARNING：rsi_daemon 只放 WARNING+，INFO 在守护下不可见。

    注：文件过大时会先被上面的守卫转走、不再调用 _truncate_for_context，
    所以这里直接驱动该方法本体来验证告警。
    """
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(4096)
    with caplog.at_level("WARNING"):
        out = ex._truncate_for_context("x" * 9000, "some/mod.py")
    warns = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert any("上下文窗口不足" in w for w in warns), warns
    # 且确实被截断成了头尾两截
    assert len(out) < 9000 and "截断" in out


def test_truncate_warns_context_clamped_but_no_loud_log_when_ok(caplog):
    """反向：上下文充足时不得刷告警（避免噪声掩盖真正的配置问题）。"""
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(32000)
    with caplog.at_level("WARNING"):
        out = ex._truncate_for_context("x" * 9000, "some/mod.py")
    warns = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert not any("上下文窗口不足" in w for w in warns), warns
    assert out == "x" * 9000      # 预算 50800，无需截断


def test_divert_log_attributes_cause_to_budget(tmp_path, caplog, monkeypatch):
    """转外科式的告警必须说明真实原因，否则运维会以为只是「文件大」。"""
    rel = _make_file(tmp_path, 6000)
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(8192)
    _patch_surgical(monkeypatch)
    with caplog.at_level("WARNING"):
        ex._improve_regenerate_file(
            rel, "hint", "rsi_self", _action(), str(tmp_path)
        )
    msgs = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert any("系上下文预算不足所致" in m for m in msgs), msgs


# ── 4) 反向：不得误伤 ─────────────────────────────────────────────────

def test_small_file_still_uses_full_regeneration(tmp_path, monkeypatch):
    """上下文充足时必须照走整文件重生成，不能把进化率压成 0。

    2026-11-18 更新：chat 返回 None/空回复现在会降级外科式编辑（新正确
    行为），因此本测试改用正常代码回复，证明小文件确实走到了 LLM 生成
    调用（而非在文件大小守卫处被转走）。
    """
    rel = _make_file(tmp_path, 6000)
    recorder: list = []
    ex = EvolutionExecutor(data_dir="unused")

    class _LlmOk:
        max_context_tokens = 32000    # 预算 50800 → guard=min(12000,50800)=12000 > 6000

        def chat(self, messages, temperature=0.0, max_tokens=0, **kw):
            return "import os\n\ndef hello():\n    return 'regenerated'\n"

    ex.llm = _LlmOk()
    _patch_surgical(monkeypatch, recorder)
    out = ex._improve_regenerate_file(
        rel, "hint", "rsi_self", _action(), str(tmp_path)
    )
    assert recorder == [], "6000 字符的文件在 32000 上下文下不该转外科式"
    assert out != "SURGICAL"


def test_file_exactly_at_budget_is_not_diverted(tmp_path, monkeypatch):
    """边界：正好等于预算不该被转走（守卫用的是 > 而非 >=）。

    取 ctx=8601 → 预算 4002 < 12000，此时守卫真正由上下文预算决定。
    2026-11-18 更新：同 test_small_file_still_uses_full_regeneration，
    改用正常代码回复证明走了 LLM 生成而非大小守卫转走。
    """
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(8601)
    budget, clamped = ex._source_char_budget()
    assert (budget, clamped) == (4002, False)
    rel = _make_file(tmp_path, budget)
    recorder: list = []

    class _LlmOk:
        max_context_tokens = 8601

        def chat(self, messages, temperature=0.0, max_tokens=0, **kw):
            return "import os\n\ndef hello():\n    return 'regenerated'\n"

    ex.llm = _LlmOk()
    _patch_surgical(monkeypatch, recorder)
    out = ex._improve_regenerate_file(
        rel, "hint", "rsi_self", _action(), str(tmp_path)
    )
    assert recorder == [], f"恰好 {budget} 字符不该被转走"
    assert out != "SURGICAL"


def test_file_one_over_budget_is_diverted(tmp_path, monkeypatch):
    """边界：预算 +1 就该转走（与上一条配对，锁死 > 而非 >=）。"""
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(8601)
    budget, _ = ex._source_char_budget()
    rel = _make_file(tmp_path, budget + 1)
    recorder: list = []
    ex.llm = _FakeLlm(8601)
    _patch_surgical(monkeypatch, recorder)
    out = ex._improve_regenerate_file(
        rel, "hint", "rsi_self", _action(), str(tmp_path)
    )
    assert recorder, f"{budget + 1} 字符（预算 {budget}）应被转走"
    assert out == "SURGICAL"


def test_env_regen_guard_still_respected_when_smaller(tmp_path, monkeypatch):
    """显式的 YZT_AGENT_REGEN_GUARD 比上下文预算更严时，以它为准。"""
    monkeypatch.setenv("YZT_AGENT_REGEN_GUARD", "5000")
    rel = _make_file(tmp_path, 6000)
    recorder: list = []
    ex = EvolutionExecutor(data_dir="unused")
    ex.llm = _FakeLlm(32000)          # 预算 50800，但守卫 5000 更严
    _patch_surgical(monkeypatch, recorder)
    out = ex._improve_regenerate_file(
        rel, "hint", "rsi_self", _action(), str(tmp_path)
    )
    assert recorder and out == "SURGICAL"
