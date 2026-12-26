# -*- coding: utf-8 -*-
"""采纳账面诚实性修复 TDD 测试（2026-11-18）。

背景（952 轮整夜运行实测，auto_evolve/engine/data/evolution_archive.jsonl）:
- 整夜 31 条采纳中 20 条无实质产出：「无配置变更」/「已记录」/「被拒绝」
  等空操作文案不含 失败/error 字样，旧 _all_failed 修正全部漏网；
- create_skill 产出 30 个空壳 JSON（steps=[]/intent=""，只有 reason 描述）；
- LLM 连续 4 轮为红线文件 llm_rsi.py 生成完整 diff，执行后才被拒，
  且「文件路径被拒绝」被计为 adopted=True。

覆盖:
1. rsi_loop 结果分类辅助函数（真实存档文案参数化）
2. rsi_loop._corrected_adopted_value（采纳修正 v2 决策）
3. rsi_loop._action_blocklist_hits / RSILoopController._prefilter_blocklist_actions
4. EvolutionExecutor._create_skill 空壳拒绝
5. _build_evolve_prompt 红线禁止清单注入
"""
import pytest

from auto_evolve.engine.rsi_loop import (
    RSILoopController,
    _action_blocklist_hits,
    _corrected_adopted_value,
    _has_substantive_action,
    _has_substantive_result,
    _is_failed_result,
    _is_noop_result,
)
from auto_evolve.engine.llm_rsi import EvolutionAction, EvolutionExecutor


class TestResultClassification:
    """1: 真实结果文案分类（样本取自 evolution_archive.jsonl 实际 result 文本）。"""

    @pytest.mark.parametrize("text", [
        "无配置变更",
        "Prompt 更新建议已记录: target=prompt, params={}",
        "重试规则已记录: target=pipeline_stage:prd, params={'rule_name': 'prd_entry_re'}",
        "观测增强已记录: scan_rule= feedback_source=",
        "文件路径被拒绝: auto_evolve/engine/llm_rsi.py 不在允许自身修改的文件清单中。",
        "行号替换被拒绝: x.py → 红线文件禁止改自身",
        "自改进被拒绝: 目标文件不在可修改清单内且无可降级候选",
        "源码进化被拒绝(API 回归保护): 类 RetryPolicy",
        "配置已更新: rsi_llm_model: 拒绝（安全关键配置不可由进化改动）",
        "无可修改的自身源文件",
        "",
        "   ",
    ])
    def test_noop_or_refused_texts(self, text):
        assert _is_noop_result(text), f"应为 no-op: {text!r}"
        assert not _has_substantive_result(text)

    @pytest.mark.parametrize("text", [
        "源码进化失败: auto_evolve/engine/credential_manager.py → 元进化门[M-DIFF-SIZE]",
        "源码进化失败已回滚: auto_evolve/engine/evo_state.py → 真fitness 裁决拒绝: 引入 15 个新失败",
    ])
    def test_failed_texts(self, text):
        assert _is_failed_result(text)
        assert not _has_substantive_result(text)

    @pytest.mark.parametrize("text", [
        "源码进化成功: auto_evolve/engine/apex_layer.py (安全等级=yellow, 耗时=35690ms)",
        "源码进化成功: auto_evolve/engine/retry_policy.py (安全等级=yellow, 耗时=6887ms)",
    ])
    def test_substantive_texts(self, text):
        assert _has_substantive_result(text)
        assert not _is_noop_result(text)
        assert not _is_failed_result(text)

    def test_empty_action_list_not_substantive(self):
        assert not _has_substantive_action([])
        assert not _has_substantive_action(None)

    def test_mixed_actions_any_substantive(self):
        actions = [
            {"result": "无配置变更"},
            {"result": "源码进化成功: auto_evolve/engine/apex_layer.py"},
        ]
        assert _has_substantive_action(actions)

    def test_all_noop_actions_not_substantive(self):
        actions = [
            {"result": "无配置变更"},
            {"result": "观测增强已记录: scan_rule= feedback_source="},
            {"result": "文件路径被拒绝: llm_rsi.py 不在清单中"},
        ]
        assert not _has_substantive_action(actions)


class TestAdoptedCorrection:
    """2: 采纳修正 v2 决策（纯函数，无需实例化 RSILoopController）。"""

    def test_no_actions_flips(self):
        adopted, reason = _corrected_adopted_value(True, False, [])
        assert adopted is False
        assert reason == "no_actions"

    def test_all_noop_flips(self):
        actions = [{"result": "无配置变更"}, {"result": "观测增强已记录: scan_rule="}]
        adopted, reason = _corrected_adopted_value(True, False, actions)
        assert adopted is False
        assert reason == "no_substantive_output"

    def test_all_refused_flips(self):
        actions = [{"result": "文件路径被拒绝: llm_rsi.py 不在清单中"}]
        adopted, reason = _corrected_adopted_value(True, False, actions)
        assert adopted is False
        assert reason == "no_substantive_output"

    def test_any_substantive_kept(self):
        actions = [
            {"result": "无配置变更"},
            {"result": "源码进化成功: auto_evolve/engine/apex_layer.py"},
        ]
        adopted, reason = _corrected_adopted_value(True, False, actions)
        assert adopted is True
        assert reason == ""

    def test_builtin_adopted_untouched(self):
        """内置采纳（内部状态变更）不做源码级修正。"""
        adopted, reason = _corrected_adopted_value(True, True, [{"result": "无配置变更"}])
        assert adopted is True
        assert reason == ""

    def test_already_rejected_untouched(self):
        adopted, reason = _corrected_adopted_value(False, False, [])
        assert adopted is False
        assert reason == ""


class TestBlocklistPrefilter:
    """3: 红线文件预过滤。"""

    def test_target_hits_blocklist(self):
        hits = _action_blocklist_hits({
            "action": "modify_source_diff",
            "target": "auto_evolve/engine/llm_rsi.py",
        })
        assert hits == ["llm_rsi.py"]

    def test_file_path_hits_blocklist(self):
        hits = _action_blocklist_hits({
            "action": "modify_source_diff",
            "target": "llm_rsi",
            "params": {"file_path": "auto_evolve\\engine\\rsi_loop.py"},
        })
        assert "rsi_loop.py" in hits

    def test_improve_own_code_blocklist_target(self):
        """improve_own_code 瞄准红线模块同样命中。

        2026-12-25 更新：P0-2（2026-12-23）起 `_action_blocklist_hits` 还会对
        「裸根 .py 文件名」追加 `readonly:bare_root_py_forbidden:*`（防 81 笔
        `target.py` 污染提交），因此这里必须用仓库相对路径，才只命中 blocklist。
        """
        hits = _action_blocklist_hits(
            {"action": "improve_own_code", "target": "auto_evolve/engine/source_evolution.py"}
        )
        assert hits == ["source_evolution.py"]

    def test_bare_root_py_name_also_flagged(self):
        """裸根文件名（无目录）现在额外命中 readonly 守卫——这是实现侧有意的收紧。"""
        hits = _action_blocklist_hits({"action": "improve_own_code", "target": "source_evolution.py"})
        assert "source_evolution.py" in hits
        assert any(h.startswith("readonly:bare_root_py_forbidden") for h in hits)

    def test_evo_state_redlined(self):
        """evo_state.py 已加红（2026-11-18 迭代，证据驱动，可回滚）。

        依据：by_target=136 次自改尝试、真fitness 成功率 2%、曾引发无限重试
        循环（commit 2fc46f04）。回滚方式 = 从 _SELF_MODIFY_BLOCKLIST 删除该项。
        """
        from auto_evolve.engine.llm_rsi import _SELF_MODIFY_BLOCKLIST
        assert "evo_state.py" in _SELF_MODIFY_BLOCKLIST
        hits = _action_blocklist_hits(
            {"action": "improve_own_code", "target": "auto_evolve/engine/evo_state.py"}
        )
        assert hits == ["evo_state.py"]

    def test_legit_targets_pass(self):
        assert _action_blocklist_hits(
            {"action": "improve_own_code", "target": "auto_evolve/engine/apex_layer.py"}
        ) == []
        assert _action_blocklist_hits(
            {"action": "update_config", "target": "config"}
        ) == []
        assert _action_blocklist_hits(
            {"action": "modify_source_diff", "target": "auto_evolve/engine/credential_manager.py"}
        ) == []

    def test_prefilter_method(self):
        loop = RSILoopController.__new__(RSILoopController)  # 跳过重 __init__
        actions = [
            {"action": "modify_source_diff", "target": "auto_evolve/engine/llm_rsi.py"},
            {"action": "improve_own_code", "target": "auto_evolve/engine/apex_layer.py"},
        ]
        kept = loop._prefilter_blocklist_actions(actions)
        assert len(kept) == 1
        assert kept[0]["target"] == "auto_evolve/engine/apex_layer.py"
        assert loop._prefilter_blocklist_actions([]) == []
        assert loop._prefilter_blocklist_actions(None) == []


class TestCreateSkillShellRejection:
    """4: create_skill 空壳拒绝（__new__ 绕过重 __init__，只注入 _skills_dir）。"""

    @staticmethod
    def _executor(tmpdir):
        exe = EvolutionExecutor.__new__(EvolutionExecutor)
        exe._skills_dir = str(tmpdir)
        return exe

    def test_shell_skill_rejected(self, tmp_path):
        exe = self._executor(tmp_path)
        action = EvolutionAction(
            action="create_skill",
            target="prd_precheck",
            params={"name": "shell_skill", "intent": "", "steps": []},
            reason="看起来很有道理的根因描述",
        )
        result = exe._create_skill(action)
        assert "拒绝" in result, f"应返回拒绝文案: {result!r}"
        assert not (tmp_path / "shell_skill.json").exists()

    def test_real_skill_created(self, tmp_path):
        exe = self._executor(tmp_path)
        action = EvolutionAction(
            action="create_skill",
            target="parse_json",
            params={
                "name": "real_skill",
                "intent": "对 parse_json 输入做预校验",
                "steps": [{"step": "校验输入", "detail": "编码/BOM 处理后解析"}],
            },
            reason="真实技能",
        )
        result = exe._create_skill(action)
        assert "已创建" in result
        assert (tmp_path / "real_skill.json").exists()


class TestEvolvePromptRedline:
    """5: 进化提示词显式注入红线禁止清单（与 _SELF_MODIFY_BLOCKLIST 同源）。"""

    def test_prompt_contains_redline_section(self):
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt
        prompt = _build_evolve_prompt([], "{}", mentor_goal="", ineffective_targets=set())
        assert "红线" in prompt
        for name in ("llm_rsi.py", "rsi_loop.py", "config.py"):
            assert name in prompt

    def test_prompt_contains_gate_constraints(self):
        """门禁硬约束段注入，阈值与 meta_evolution_gate.py 类常量同步。"""
        from auto_evolve.engine.llm_rsi import _build_evolve_prompt
        prompt = _build_evolve_prompt([], "{}", mentor_goal="", ineffective_targets=set())
        assert "门禁硬约束" in prompt
        assert "12 门" in prompt
        assert "diff 限幅" in prompt
        assert "≤ 200 行" in prompt
        assert "圈复杂度 ≤ 16" in prompt
        # 关键约束不能被"文案调整"削弱：逐条自检项必须仍在
        assert "不删/不改既有公开签名" in prompt
        assert "无零引用新成员" in prompt
