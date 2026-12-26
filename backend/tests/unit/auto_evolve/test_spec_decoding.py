# -*- coding: utf-8 -*-
"""覆盖投机解码的两件事：参数构造不踩坑、可行性判据不被写成单向门。

被测代码的背景（勿删，这是「为什么必须有这些断言」的依据）：
  llama-server 有两个静默失效陷阱 —— --spec-type 默认 none（加载了 draft 模型
  却不 draft 任何 token）、--spec-draft-p-min 默认 0.00（drafter 永不提前收手）。
  本机 2026-10-08 实测：MoE target + dense draft 的速度比仅 0.94，
  SD 组合比单跑 target 慢 9.1 倍（20.00 -> 2.20 tok/s）。
"""
import pytest

from auto_evolve.engine.llama_backends import (
    LlamaServerRunner,
    SD_LOCAL_MEASURED,
    SD_MIN_SPEED_RATIO,
    sd_verdict,
)

MODEL = "dummy-target.gguf"
DRAFT = "dummy-draft.gguf"


# ─────────────────────── 参数构造 ───────────────────────

def test_default_carries_no_spec_flag():
    """未启用时不得向命令行注入任何 spec 参数（否则改变既有行为）。"""
    cmd = LlamaServerRunner(MODEL).build_cmd()
    assert not [x for x in cmd if "spec" in x]


def test_spec_type_without_draft_model_is_rejected():
    """只给 spec_type 却不给 draft 模型必须报错 —— 否则就是静默失效。"""
    with pytest.raises(ValueError):
        LlamaServerRunner(MODEL, spec_type="draft-simple").build_cmd()


def test_enabled_autofills_server_defaults_traps():
    """启用后必须自动补上两个危险的 llama-server 默认值。"""
    cmd = LlamaServerRunner(MODEL, spec_draft_model=DRAFT).build_cmd()
    assert cmd[cmd.index("--spec-type") + 1] == "draft-simple"  # 默认 none 会被替掉
    assert cmd[cmd.index("--spec-draft-p-min") + 1] == "0.75"   # 默认 0.00 会被替掉
    assert cmd[cmd.index("--spec-draft-model") + 1] == DRAFT


def test_explicit_zero_p_min_is_preserved():
    """0.0 是用户可能想显式传入的值，不能被 `if p_min:` 当成 False 吞掉。"""
    cmd = LlamaServerRunner(
        MODEL, spec_draft_model=DRAFT, spec_draft_p_min=0.0
    ).build_cmd()
    assert cmd[cmd.index("--spec-draft-p-min") + 1] == "0.0"


def test_all_spec_knobs_forwarded():
    cmd = LlamaServerRunner(
        MODEL, spec_draft_model=DRAFT, spec_draft_n_max=4,
        spec_draft_n_min=2, spec_draft_ngl=99, spec_type="ngram-map-k",
    ).build_cmd()
    assert cmd[cmd.index("--spec-type") + 1] == "ngram-map-k"
    assert cmd[cmd.index("--spec-draft-n-max") + 1] == "4"
    assert cmd[cmd.index("--spec-draft-n-min") + 1] == "2"
    assert cmd[cmd.index("--spec-draft-ngl") + 1] == "99"


# ─────────────────────── 可行性判据 ───────────────────────

def test_local_combo_is_rejected_with_reason():
    """本机实测组合必须被判为不可启用，且理由里带上真实速度比。"""
    ok, why = sd_verdict(
        SD_LOCAL_MEASURED["draft_tok_s"], SD_LOCAL_MEASURED["target_tok_s"]
    )
    assert ok is False
    assert "0.94" in why
    assert "2.5" in why


def test_small_draft_does_not_imply_fast():
    """核心反直觉点：体积小不等于速度快。

    本机 draft 体积是 target 的 1/5.25，速度却只有 0.94x —— 因为 MoE target
    每步只激活少数专家。用例断言判据只看速度、不受体积误导。
    """
    # 一个很大的 target 配一个体积很小但同样慢的 draft
    ok, _ = sd_verdict(draft_tok_s=19.0, target_tok_s=20.0)
    assert ok is False


def test_good_ratio_is_allowed():
    """门必须双向开：比值达标时要放行，不能只会说「不」。"""
    ok, why = sd_verdict(draft_tok_s=60.0, target_tok_s=20.0)
    assert ok is True
    assert "3.00" in why


@pytest.mark.parametrize("draft,expect", [
    (SD_MIN_SPEED_RATIO * 20, True),      # 恰好 2.5x -> 放行
    (SD_MIN_SPEED_RATIO * 20 - 0.1, False),  # 略低 -> 拒绝
])
def test_threshold_boundary(draft, expect):
    assert sd_verdict(draft, 20.0)[0] is expect


@pytest.mark.parametrize("draft,target", [(0, 20.0), (10.0, 0), (-1.0, 20.0)])
def test_non_positive_input_does_not_crash(draft, target):
    ok, why = sd_verdict(draft, target)
    assert ok is False and "必须为正" in why


def test_measured_constants_match_observed_slowdown():
    """归档数据的自洽性：SD 实测值必须确实远慢于基线，否则归档有误。"""
    base = SD_LOCAL_MEASURED["target_tok_s"]
    sd = SD_LOCAL_MEASURED["sd_tok_s"]
    assert sd < base, "本机 SD 若快于基线，归档结论需重写"
    assert 0 < SD_LOCAL_MEASURED["acceptance"] < 1
    assert SD_LOCAL_MEASURED["mean_len"] > 1
