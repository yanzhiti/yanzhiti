"""阶段 0.2/0.3：语义级提案判重的回归测试。

背景（2026-12-07 实测事故）：
进化系统在导师目标「真删除 json_parser.py::_try_llm_repair_layer」上
连续重试 **104 次**、跨 3 天，每次都用"掏空方法体"这同一个招数，
但每次的措辞都略有不同。

根因：``Archive.is_duplicate`` 原实现按**空格**切词做 Jaccard：

    words = set(question_or_proposal.lower().split())

中文提案整句只有 2~4 个 token，于是「彻底删除死代码 X，真正移除 def 行
与方法体」与「真正删除 X 的 def 与方法体，而不是仅掏空方法体」这两条
**明显同一招数**的提案，相似度算出来是 **0.0** → 判重恒失效。

本文件锁定新语义级判重的行为：
  1. 同一目标、换措辞 → **必须**判重（这是修掉 104 次重试的关键）；
  2. 不同目标 → **不得**误伤（误伤会让进化系统提不出任何新东西）；
  3. 英文提案同样有效（原实现对英文也弱）；
  4. 目标维度（find_conflicting_proposals）能找到同一 target 下的不同改法。

⚠️ 变异对照记录（2026-12-07 实测）：
  把 ``_semantic_similarity`` 整体退回旧的英文分词实现后，
  「A vs B」相似度从 **0.750 掉到 0.125** → 判重失效 → 本文件用例会变红。
  这证明这些断言是承重的，不是摆设。
"""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)
))))

from auto_evolve.engine.archive import ArchiveEntry, EvolutionArchive  # noqa: E402


def _entry(entry_id: str, remedy: str, target: str, round_no: int = 1) -> ArchiveEntry:
    """构造一个 archive 条目（record() 要求 ArchiveEntry 对象，非 dict）。"""
    return ArchiveEntry(
        entry_id=entry_id,
        round=round_no,
        weakness={},
        proposal={"remedy": remedy, "target": target},
        validation_result={},
        adopted=False,
    )


# ── 真实历史提案（2026-12-04 ~ 12-07 实际出现过的措辞） ──
PROP_A = ("彻底删除死代码 json_parser.py::_try_llm_repair_layer，"
          "真正移除 def 行与方法体")
PROP_B = ("真正删除 _try_llm_repair_layer 的 def 与方法体，"
          "而不是仅掏空方法体")
PROP_C = "移除整个 def 与方法体，不保留空壳，不新增任何符号"
PROP_D = "为 search_documents 增加指数退避与降级缓存"
PROP_E = "修复 send_email 的入参 schema 校验并补超时重试"


class TestSemanticDuplicate:
    """语义级判重：同一招数换措辞必须被识别。"""

    def test_chinese_reworded_same_target_is_duplicate(self):
        """本次事故的核心：A 与 B 是同一个招数，必须判重。

        旧实现下相似度 = 0.0（判不出重）→ 104 次重试。
        """
        sim = EvolutionArchive._semantic_similarity(PROP_A, PROP_B)
        assert sim > 0.7, (
            f"换措辞的同一招数未被识别为重复（相似度 {sim:.3f}）"
        )

    def test_three_rewordings_all_flagged(self):
        """A/B/C 三条措辞各异，但都指向删除同一个 def → 全部判重。"""
        for other in (PROP_B, PROP_C):
            sim = EvolutionArchive._semantic_similarity(PROP_A, other)
            assert sim > 0.7, f"A vs {other[:12]}… 相似度 {sim:.3f} 未达阈值"

    def test_unrelated_proposals_not_flagged(self):
        """不同目标不得误伤 —— 误伤会让进化系统提不出任何新东西。"""
        for other in (PROP_D, PROP_E):
            sim = EvolutionArchive._semantic_similarity(PROP_A, other)
            assert sim < 0.7, (
                f"无关提案被误判为重复（相似度 {sim:.3f}）：{other[:24]}"
            )

    def test_two_unrelated_not_flagged(self):
        """两个各自无关的提案之间也不该判重。"""
        sim = EvolutionArchive._semantic_similarity(PROP_D, PROP_E)
        assert sim < 0.7

    def test_english_proposals_still_work(self):
        """英文提案同样有效（原实现对英文其实也很弱）。"""
        e1 = ("remove the _try_llm_repair_layer method entirely and delete its body")
        e2 = ("truly delete the def and body of _try_llm_repair_layer "
              "instead of hollowing it")
        sim = EvolutionArchive._semantic_similarity(e1, e2)
        assert sim > 0.7, f"英文同招数未判重（{sim:.3f}）"

    def test_token_count_is_language_independent(self):
        """中文 token 数必须远大于旧实现的空格切词结果（2~4 个）。

        这是判重能工作的前提；若 token 太少，Jaccard 必然趋近 0。
        """
        tokens = EvolutionArchive._semantic_tokens(PROP_A)
        assert len(tokens) >= 20, (
            f"中文 token 仅 {len(tokens)} 个，判重无区分力"
        )

    def test_identical_text_scores_one(self):
        """完全相同的文本相似度为 1.0。"""
        assert EvolutionArchive._semantic_similarity(PROP_A, PROP_A) == 1.0

    def test_empty_input_is_safe(self):
        """空输入不得抛异常，且判为不重复。"""
        assert EvolutionArchive._semantic_similarity("", PROP_A) == 0.0


class TestIsDuplicateWithArchive:
    """is_duplicate 在真实 archive 上的行为（含空 remedy 边界）。"""

    def test_duplicate_against_recorded_entry(self, tmp_path):
        archive = EvolutionArchive(data_dir=str(tmp_path))
        archive.record(_entry(
            "e1", PROP_A, "auto_evolve/engine/json_parser.py",
        ))
        # 换措辞但同一招数 → 必须判重
        assert archive.is_duplicate(PROP_B) is True
        # 无关提案 → 不判重
        assert archive.is_duplicate(PROP_D) is False

    def test_empty_remedy_entries_are_skipped(self, tmp_path):
        """历史条目 remedy 为空时不得崩，也不得误判。"""
        archive = EvolutionArchive(data_dir=str(tmp_path))
        archive.record(_entry("e1", "", ""))
        assert archive.is_duplicate(PROP_A) is False

    def test_same_target_different_remedy_is_not_flagged(self, tmp_path):
        """**同 target、不同招数不得判重**（2026-12-07 实测否决的直接判等）。

        真实 archive 里 77092 对同 target 但语义不同的提案会被
        「target 归一化相同就判重」误杀（如「增加退避重试」vs
        「检查服务健康状态」）。更关键的是它会与阶段 2 的
        「同一目标必须换招」策略升级直接冲突 —— 换招也被判掉。
        target 只是可选提示，判重必须以语义相似度为准。
        """
        archive = EvolutionArchive(data_dir=str(tmp_path))
        target = "auto_evolve/engine/search.py"
        archive.record(_entry("e1", PROP_D, target))
        # 同一 target、语义完全不同的改进方向 → 不得判重
        assert archive.is_duplicate(
            "修复 send_email 的入参 schema 校验并补超时重试",
            target=target,
        ) is False

    def test_target_normalization_equivalence(self):
        """target 归一化：分隔符写法不同但成员相同 → 视为同一目标。"""
        norm = EvolutionArchive._normalize_target
        assert norm("send_email/parse_json") == norm("send_email, parse_json")
        assert norm("send_email,parse_json") == norm("parse_json、send_email")


class TestConflictingProposals:
    """阶段 0.3：目标维度 —— 找出同一 target 下的不同改法。"""

    def test_finds_same_target_variants(self, tmp_path):
        archive = EvolutionArchive(data_dir=str(tmp_path))
        target = "auto_evolve/engine/json_parser.py"
        archive.record(_entry("e1", PROP_A, target))
        archive.record(_entry("e2", PROP_D, "other/file.py", round_no=2))
        found = archive.find_conflicting_proposals(target)
        assert len(found) == 1
        assert found[0]["remedy"] == PROP_A

    def test_empty_target_returns_empty(self, tmp_path):
        archive = EvolutionArchive(data_dir=str(tmp_path))
        assert archive.find_conflicting_proposals("") == []


class TestUnadoptedRetryWindow:
    """2026-12-08 零提案死锁：未采纳的同措辞不得被自身历史永久封杀。

    生产实测：当天 6/6 真实提案全部被判重（最近匹配均为 sim=1.0 的
    自身记录），92 轮 skipped_no_proposals、0 个候选进入验证。
    """

    REMEDY = "实现外部凭证的安全存储与自动轮换；增加认证前置健康检查"

    def test_unadopted_identical_remedy_allowed_then_blocked(self, tmp_path):
        """同措辞未采纳 → 有限重试；超过上限 → 仍要封杀防无限空转。"""
        archive = EvolutionArchive(data_dir=str(tmp_path))
        target = "send_email"
        archive.record(_entry("e1", self.REMEDY, target))
        assert archive.is_duplicate(self.REMEDY, target=target) is False
        archive.record(_entry("e2", self.REMEDY, target, round_no=2))
        assert archive.is_duplicate(self.REMEDY, target=target) is False
        archive.record(_entry("e3", self.REMEDY, target, round_no=3))
        assert archive.is_duplicate(self.REMEDY, target=target) is True

    def test_adopted_identical_remedy_blocked_immediately(self, tmp_path):
        """已采纳验证过的相同方案 = 真重复劳动，立即硬拦。"""
        archive = EvolutionArchive(data_dir=str(tmp_path))
        entry = ArchiveEntry(
            entry_id="e1", round=1, weakness={},
            proposal={"remedy": self.REMEDY, "target": "send_email"},
            validation_result={}, adopted=True,
        )
        archive.record(entry)
        assert archive.is_duplicate(self.REMEDY) is True

    def test_reworded_same_attack_still_blocked_when_unadopted(self, tmp_path):
        """换措辞的同招数仍判重 —— 104 次重试的防线不能被宽限打开。"""
        archive = EvolutionArchive(data_dir=str(tmp_path))
        archive.record(_entry("e1", PROP_A, "json_parser.py"))
        assert archive.is_duplicate(PROP_B) is True


class TestSameDomainDifferentApproach:
    """2026-12-08 零提案事故：同一符号 ≠ 同一改法。

    真实生产探针抓到 6/6 提案被判重：旧实现里「标识符集合相同 →
    return 1.0」「有 shared 就 floor 0.75」，于是凡是同时提到 smtp /
    search_documents 的提案，措辞与改法完全不同也判成同一招。
    """

    REMEDY_A = ("实现凭证预检与自动轮换；将 SMTP 配置迁移至安全密钥管理服务；"
                "增加认证失败时的降级通知渠道")
    REMEDY_B = "检查并更新 SMTP 凭证配置，添加凭证有效性验证"

    def test_same_symbol_different_approach_is_not_similar(self):
        sim = EvolutionArchive._semantic_similarity(self.REMEDY_A, self.REMEDY_B)
        assert sim < 0.7, f"同一工具名但不同改法被判重复（sim={sim:.3f}）"

    def test_same_symbol_different_approach_passes_gate(self, tmp_path):
        archive = EvolutionArchive(data_dir=str(tmp_path))
        archive.record(_entry("e1", self.REMEDY_B, "send_email", round_no=1))
        assert archive.is_duplicate(self.REMEDY_A) is False

    def test_reworded_same_attack_still_flagged_at_symbol_level(self):
        """保住 104 次重试防线：符号集部分重叠时仍是同一招。"""
        assert EvolutionArchive._semantic_similarity(PROP_A, PROP_C) > 0.7
        assert EvolutionArchive._semantic_similarity(PROP_A, PROP_B) > 0.7

    DOMAIN_REMEDY = ("轮换并安全存储 SMTP 凭据，增加认证探针与失败告警，"
                     "支持 OAuth2 或备用邮件发送通道")

    def test_domain_symbols_do_not_trigger_strong_signal(self):
        """领域词（smtp/oauth2/send_email）不得当作"同一招"强信号。

        2026-12-08 第二轮生产探针：这条提案与历史只共享 smtp，
        gram 仅 0.062，却被 floor 0.75 判重 -> 整轮零提案。
        """
        sim = EvolutionArchive._semantic_similarity(
            self.DOMAIN_REMEDY, "检查并更新 SMTP 凭证配置，添加凭证有效性验证"
        )
        assert sim < 0.7, f"领域词被当成同招强信号（sim={sim:.3f}）"

    def test_domain_symbol_remedy_passes_gate(self, tmp_path):
        archive = EvolutionArchive(data_dir=str(tmp_path))
        archive.record(_entry(
            "e1", "检查并更新 SMTP 凭证配置，添加凭证有效性验证",
            "send_email", round_no=1,
        ))
        assert archive.is_duplicate(self.DOMAIN_REMEDY) is False
