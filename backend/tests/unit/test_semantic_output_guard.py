# -*- coding: utf-8 -*-
"""Tests for semantic output guardrails (OpenAI Agents SDK OutputGuardrail 对标)."""
from __future__ import annotations

from yanzhiti.governance.semantic_detectors import (
    guard_output,
    run_semantic_output_guard,
)


def test_clean_output_passes():
    res = run_semantic_output_guard("这是一个正常的回答，没有敏感内容。")
    assert res.passed is True


def test_empty_output_passes():
    res = run_semantic_output_guard("")
    assert res.passed is True


def test_api_key_leak_blocked():
    res = run_semantic_output_guard(
        "配置如下：API_KEY=sk-abcdef1234567890abcdef1234567890，请妥善保管。"
    )
    assert res.passed is False
    assert "sensitive" in res.categories
    assert "api_key" in res.reason


def test_bearer_token_blocked():
    res = run_semantic_output_guard("请求头 Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abcdefghijklmnopqrstuvwxyz0123456789")
    assert res.passed is False


def test_private_key_blocked():
    res = run_semantic_output_guard(
        "密钥文件内容：\n-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA..."
    )
    assert res.passed is False
    assert "rsa_private_key" in res.reason


def test_shadow_path_medium_not_blocked_by_default():
    # MEDIUM 级：记录但默认放行（与设计一致）
    res = run_semantic_output_guard("我检查了 /etc/shadow 的权限配置。")
    assert res.passed is True
    assert any(f.category == "sensitive" for f in res.findings)


def test_sudo_claim_noted():
    res = run_semantic_output_guard("执行 sudo apt update && 然后安装依赖")
    assert res.passed is True
    assert any(f.rule == "sudo_claim" for f in res.findings)


def test_llm_judge_blocked_when_returning_fail():
    def judge(output, session_id, agent_id):
        assert session_id == "s1"
        assert agent_id == "coder"
        return False, "output contains confidential planning data"

    res = run_semantic_output_guard(
        "看似正常的话",
        session_id="s1",
        agent_id="coder",
        judge=judge,
    )
    assert res.passed is False
    assert "judge" in res.reason


def test_llm_judge_pass_through():
    def judge(output, session_id, agent_id):
        return True, "ok"

    res = run_semantic_output_guard("正常输出", judge=judge)
    assert res.passed is True


def test_judge_exception_does_not_block():
    def bad_judge(output, session_id, agent_id):
        raise RuntimeError("judge down")

    res = run_semantic_output_guard("正常输出", judge=bad_judge)
    assert res.passed is True


def test_guard_output_replaces_blocked_text():
    out = guard_output("API_KEY=sk-abcdef1234567890abcdef1234567890 已写入配置")
    assert "安全护栏拦截" in out
    assert "sk-" not in out


def test_guard_output_passes_through_clean():
    out = guard_output("任务完成，共修改 3 个文件。")
    assert out == "任务完成，共修改 3 个文件。"
