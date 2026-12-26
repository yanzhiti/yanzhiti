# -*- coding: utf-8 -*-
"""整文件重生成空回复降级外科式编辑测试。

## 背景（2026-11-18 生产事故）

Ark 推理型模型（deepseek-v4-pro / glm-5.3-flash）在 evolve 阶段做整文件
重生成时，reasoning_content 耗尽预算后被 reasoning 中止机制切断，
content 产出为 0 → ``_extract_file_code("")`` 返回空 → 直接 return
"整文件重生成失败"，**一轮进化空手而归**。

日志取证（rsi_ark_run2.err）：
  自改进 整文件重生成无有效内容: skill_atoms.py
  自改进 整文件重生成失败: skill_atoms.py (target=...)

## 修复后的不变式

整文件重生成拿到空回复时，**降级到外科式编辑**而非直接失败——
外科式编辑只需小片段修改，token 需求远小于整文件复现，
reasoning 中止概率显著更低。这与大文件守卫的降级策略一致。
"""
from __future__ import annotations

import pytest

from auto_evolve.engine.llm_rsi import EvolutionAction, EvolutionExecutor


class _EmptyReplyLlm:
    """模拟 reasoning 中止后 content=0 的推理型模型。

    chat() 永远返回空字符串（与真实 reasoning 中止行为一致），
    max_context_tokens 设大避免触发预算钳位干扰测试。
    """

    max_context_tokens = 32000

    def chat(self, messages, temperature=0.3, max_tokens=4096):
        return ""


class _GarbageReplyLlm:
    """模拟 content 非空但无法提取代码（如纯思考链泄漏）。"""

    max_context_tokens = 32000

    def chat(self, messages, temperature=0.3, max_tokens=4096):
        return "让我思考一下这个问题……"


def _make_small_file(tmp_path, name="target.py"):
    """造一个远低于 regen_guard 的小文件，确保不触发大文件守卫。"""
    body = "import os\n\ndef hello():\n    return 'world'\n"
    (tmp_path / name).write_text(body, encoding="utf-8")
    return name


def _action(**params):
    return EvolutionAction(
        action="improve_own_code",
        target="rsi_self",
        params=dict(params),
        reason="test",
    )


def _patch_surgical(monkeypatch, recorder=None):
    def _fake(self, r, h, a, pr):
        if recorder is not None:
            recorder.append((r, pr))
        return "SURGICAL"

    monkeypatch.setattr(EvolutionExecutor, "_surgical_improve_file", _fake)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in ("YZT_LLM_MAX_CONTEXT", "YZT_AGENT_REGEN_GUARD"):
        monkeypatch.delenv(k, raising=False)


class TestEmptyReplyDivertsToSurgical:
    def test_empty_reply_diverts_to_surgical(self, tmp_path, monkeypatch):
        """reasoning 中止导致空回复时必须降级外科式编辑，不得直接失败。"""
        rel = _make_small_file(tmp_path)
        recorder: list = []
        ex = EvolutionExecutor(data_dir="unused")
        ex.llm = _EmptyReplyLlm()
        _patch_surgical(monkeypatch, recorder)

        out = ex._improve_regenerate_file(
            rel, "hint", "rsi_self", _action(), str(tmp_path)
        )
        assert out == "SURGICAL"
        assert recorder == [(rel, str(tmp_path))]

    def test_garbage_reply_diverts_to_surgical(self, tmp_path, monkeypatch):
        """content 非空但提取不出代码时同样降级。"""
        rel = _make_small_file(tmp_path)
        recorder: list = []
        ex = EvolutionExecutor(data_dir="unused")
        ex.llm = _GarbageReplyLlm()
        _patch_surgical(monkeypatch, recorder)

        out = ex._improve_regenerate_file(
            rel, "hint", "rsi_self", _action(), str(tmp_path)
        )
        assert out == "SURGICAL"
        assert len(recorder) == 1

    def test_normal_reply_does_not_divert(self, tmp_path, monkeypatch):
        """正常代码回复不走外科式编辑（双向门：不误伤合法路径）。"""
        rel = _make_small_file(tmp_path)
        recorder: list = []
        ex = EvolutionExecutor(data_dir="unused")

        class _GoodLlm:
            max_context_tokens = 32000
            def chat(self, messages, temperature=0.3, max_tokens=4096):
                return "import os\n\ndef hello():\n    return 'improved'\n"

        ex.llm = _GoodLlm()
        _patch_surgical(monkeypatch, recorder)
        # _modify_source 走 12 门管线会失败（无 git 仓库等），但不应走外科式
        out = ex._improve_regenerate_file(
            rel, "hint", "rsi_self", _action(), str(tmp_path)
        )
        assert recorder == [], "正常回复不应降级外科式编辑"