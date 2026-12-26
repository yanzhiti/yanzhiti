# -*- coding: utf-8 -*-
"""CorrectionRuleMiner / CorrectionInjector / CorrectionVerifier —— 自进化架构 P1-P3.

**战略归属**：完成 FailureModeLearner 四层闭环的后三层。

  P0 FailureModeRecognizer (failure_mode.py)
     → "这个失败属于什么模式？"
  P1 CorrectionRuleMiner (本模块)
     → "从失败→成功轨迹对中，能提取什么修正规则？"
  P2 CorrectionInjector (本模块)
     → "在工具调用前，注入什么修正？"
  P3 CorrectionVerifier (本模块)
     → "注入的修正是否真的有效？"

三种修正规则类型：
  - action_substitute：工具替换（如 browser_use.open → browser_use.search）
  - param_transform：参数变换（如 URL 中文 → urlencode）
  - prompt_constraint：提示约束（如 "不要手动 percent-encode CJK 字符"）

规则生命周期：probation → active → deprecated
  - probation：刚提取，待验证（下一轮真实运行验证）
  - active：经验证有效，正式注入
  - deprecated：经验证无效或被更好规则替代

设计原则：
  1. **零 LLM 调用**：所有规则提取用确定性算法
  2. **证据驱动**：规则必须由真实失败→成功轨迹对佐证
  3. **confidence 驱动升降级**：probation→active 需要连续成功，active→deprecated 需要连续失败
  4. **与现有层解耦**：本模块只做修正规则的提取/注入/验证，不修改现有层逻辑
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple

from ...constant import EnvVarLoader
from .failure_mode import FailureMode, FailureModeRecognizer, get_failure_mode_recognizer

logger = logging.getLogger(__name__)

_ENABLED = EnvVarLoader.get_bool("YANZHITI_CORRECTION_ENABLED", True)

# ── 数据目录 ────────────────────────────────────────────────────

_DATA_ROOT = os.environ.get("YANZHITI_DATA_ROOT", os.path.expanduser("~/.yanzhiti"))
_CORRECTION_DIR = os.path.join(_DATA_ROOT, "correction_rules")

# ── 规则状态 ────────────────────────────────────────────────────

class RuleStatus(str, Enum):
    """修正规则的生命周期状态。"""
    PROBATION = "probation"    # 刚提取，待验证
    ACTIVE = "active"          # 经验证有效
    DEPRECATED = "deprecated"  # 经验证无效或被替代


class RuleType(str, Enum):
    """修正规则的类型。"""
    ACTION_SUBSTITUTE = "action_substitute"  # 工具替换
    PARAM_TRANSFORM = "param_transform"      # 参数变换
    PROMPT_CONSTRAINT = "prompt_constraint"  # 提示约束


# ── 数据模型 ────────────────────────────────────────────────────

@dataclass
class CorrectionRule:
    """一条修正规则。

    由 CorrectionRuleMiner 从失败→成功轨迹对中提取。
    规则ID是稳定哈希（mode_id + rule_type + transform_spec），使同类修正聚合。
    """
    rule_id: str
    mode_id: str              # 关联的 FailureMode.mode_id
    tool: str                 # 目标工具
    rule_type: str            # RuleType value
    status: str = RuleStatus.PROBATION.value  # RuleStatus value

    # 修正规范（根据 rule_type 不同而不同）
    transform_spec: dict = field(default_factory=dict)
    # action_substitute: {"from_action": "open", "to_action": "search", "to_tool": "browser_use"}
    # param_transform: {"param_key": "url", "transform": "urlencode_cjk"}
    # prompt_constraint: {"constraint": "不要手动percent-encode CJK字符", "applies_to": "browser_use"}

    # 证据与统计
    evidence_count: int = 0      # 支撑证据数（失败→成功轨迹对数）
    success_count: int = 0       # 注入后成功次数
    failure_count: int = 0       # 注入后失败次数
    confidence: float = 0.0      # [0, 1] 信心度

    # 来源溯源
    source_records: list = field(default_factory=list)  # [{record_id, step_index, outcome}]
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    deprecated_at: float = 0.0
    deprecated_reason: str = ""

    # 升降级阈值
    _PROBATION_TO_ACTIVE_SUCCESSES = 2   # 连续2次成功 → active
    _ACTIVE_TO_DEPRECATED_FAILURES = 3   # 连续3次失败 → deprecated

    @staticmethod
    def compute_rule_id(mode_id: str, rule_type: str, transform_spec: dict) -> str:
        """稳定哈希：同类修正（同模式+同类型+同变换规范）聚合到同一 rule_id。"""
        spec_str = json.dumps(transform_spec, sort_keys=True, ensure_ascii=False)
        raw = f"{mode_id}|{rule_type}|{spec_str}"
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "mode_id": self.mode_id,
            "tool": self.tool,
            "rule_type": self.rule_type,
            "status": self.status,
            "transform_spec": self.transform_spec,
            "evidence_count": self.evidence_count,
            "success_count": self.success_count,
            "failure_count": self.failure_count,
            "confidence": self.confidence,
            "source_records": self.source_records,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "deprecated_at": self.deprecated_at,
            "deprecated_reason": self.deprecated_reason,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "CorrectionRule":
        return cls(
            rule_id=d.get("rule_id", ""),
            mode_id=d.get("mode_id", ""),
            tool=d.get("tool", ""),
            rule_type=d.get("rule_type", ""),
            status=d.get("status", RuleStatus.PROBATION.value),
            transform_spec=d.get("transform_spec", {}),
            evidence_count=d.get("evidence_count", 0),
            success_count=d.get("success_count", 0),
            failure_count=d.get("failure_count", 0),
            confidence=d.get("confidence", 0.0),
            source_records=d.get("source_records", []),
            created_at=d.get("created_at", 0.0),
            updated_at=d.get("updated_at", 0.0),
            deprecated_at=d.get("deprecated_at", 0.0),
            deprecated_reason=d.get("deprecated_reason", ""),
        )

    def record_outcome(self, success: bool) -> None:
        """记录注入后的结果，并自动升降级。"""
        if success:
            self.success_count += 1
            self.failure_count = 0  # 重置连续失败计数
        else:
            self.failure_count += 1
            self.success_count = 0  # 重置连续成功计数

        self.updated_at = time.time()

        # 自动升降级
        if self.status == RuleStatus.PROBATION.value:
            if self.success_count >= self._PROBATION_TO_ACTIVE_SUCCESSES:
                self.status = RuleStatus.ACTIVE.value
                self.confidence = min(1.0, self.confidence + 0.3)
                logger.info("CorrectionRule %s 升级为 active", self.rule_id)
        elif self.status == RuleStatus.ACTIVE.value:
            if self.failure_count >= self._ACTIVE_TO_DEPRECATED_FAILURES:
                self.status = RuleStatus.DEPRECATED.value
                self.deprecated_at = time.time()
                self.deprecated_reason = f"连续{self.failure_count}次注入后失败"
                self.confidence = max(0.0, self.confidence - 0.4)
                logger.info("CorrectionRule %s 降级为 deprecated", self.rule_id)

    def update_confidence(self) -> None:
        """根据证据和成功率更新信心度。"""
        total = self.success_count + self.failure_count
        if total > 0:
            self.confidence = self.success_count / total
        elif self.evidence_count > 0:
            self.confidence = min(0.5, self.evidence_count * 0.1)


# ── P1: 修正规则挖掘器 ──────────────────────────────────────────

class CorrectionRuleMiner:
    """从失败→成功轨迹对中提取修正规则。

    核心逻辑：
      1. 找到同一 task_signature 下的失败记录和成功记录
      2. 对比失败步和成功步的差异
      3. 根据差异类型提取修正规则

    用法::

        miner = CorrectionRuleMiner(store)
        rules = miner.mine_from_records(failure_records, success_records)
    """

    def __init__(self, store=None) -> None:
        self._store = store  # ExperienceStore（可选，用于查询）
        self._recognizer = get_failure_mode_recognizer()

    def mine_from_pair(
        self,
        failure_record,
        success_record,
    ) -> List[CorrectionRule]:
        """从一对失败→成功记录中提取修正规则。

        Args:
            failure_record: 失败的 ExperienceRecord
            success_record: 成功的 ExperienceRecord（同一任务）

        Returns:
            提取到的 CorrectionRule 列表。
        """
        if not _ENABLED:
            return []

        # 1. 识别失败模式
        failure_modes = self._recognizer.recognize(failure_record)
        if not failure_modes:
            return []

        # 2. 对比失败步和成功步的差异
        failed_tools = set(failure_record.failed_tools or [])
        success_tools = set(success_record.successful_tool_sequence or [])

        rules: List[CorrectionRule] = []

        for mode in failure_modes:
            # 2a. 工具替换：失败工具不在成功序列中，但有替代工具
            if mode.tool in failed_tools and mode.tool not in success_tools:
                # 找到成功序列中的替代工具
                substitutes = success_tools - failed_tools
                for sub_tool in substitutes:
                    rule = self._build_substitute_rule(
                        mode, failure_record, success_record, sub_tool
                    )
                    if rule:
                        rules.append(rule)

            # 2b. 参数变换：同工具但参数不同
            if mode.tool in success_tools:
                rule = self._build_transform_rule(
                    mode, failure_record, success_record
                )
                if rule:
                    rules.append(rule)

            # 2c. 提示约束：从失败原因中提取约束
            rule = self._build_constraint_rule(
                mode, failure_record, success_record
            )
            if rule:
                rules.append(rule)

        return rules

    def mine_from_records(
        self,
        failure_records: list,
        success_records: list,
    ) -> List[CorrectionRule]:
        """从多对失败→成功记录中提取修正规则。

        按 task_signature 配对，然后逐对提取。
        """
        if not _ENABLED:
            return []

        # 按 task_signature 索引
        success_by_sig: Dict[str, list] = {}
        for rec in success_records:
            sig = getattr(rec, "task_signature", "")
            if sig:
                success_by_sig.setdefault(sig, []).append(rec)

        all_rules: List[CorrectionRule] = []
        for fail_rec in failure_records:
            sig = getattr(fail_rec, "task_signature", "")
            if sig not in success_by_sig:
                continue
            for succ_rec in success_by_sig[sig]:
                rules = self.mine_from_pair(fail_rec, succ_rec)
                all_rules.extend(rules)

        return all_rules

    def _build_substitute_rule(
        self,
        mode: FailureMode,
        failure_record,
        success_record,
        substitute_tool: str,
    ) -> Optional[CorrectionRule]:
        """构建工具替换规则。"""
        # 从失败步中找到原 action
        failed_step = self._find_step(failure_record, mode.tool, "error")
        success_step = self._find_step(success_record, substitute_tool, "success")

        if not failed_step or not success_step:
            return None

        from_action = getattr(failed_step, "params", {}).get("action", "unknown")
        to_action = getattr(success_step, "params", {}).get("action", "unknown")

        transform_spec = {
            "from_action": from_action,
            "to_action": to_action,
            "to_tool": substitute_tool,
        }

        rule_id = CorrectionRule.compute_rule_id(
            mode.mode_id, RuleType.ACTION_SUBSTITUTE.value, transform_spec
        )

        return CorrectionRule(
            rule_id=rule_id,
            mode_id=mode.mode_id,
            tool=mode.tool,
            rule_type=RuleType.ACTION_SUBSTITUTE.value,
            transform_spec=transform_spec,
            evidence_count=1,
            source_records=[{
                "record_id": getattr(failure_record, "id", ""),
                "step_index": mode.source_step_index,
                "outcome": "failure",
            }, {
                "record_id": getattr(success_record, "id", ""),
                "step_index": 0,
                "outcome": "success",
            }],
        )

    def _build_transform_rule(
        self,
        mode: FailureMode,
        failure_record,
        success_record,
    ) -> Optional[CorrectionRule]:
        """构建参数变换规则。"""
        # 从失败步和成功步中对比参数
        failed_step = self._find_step(failure_record, mode.tool, "error")
        success_step = self._find_step(success_record, mode.tool, "success")

        if not failed_step or not success_step:
            return None

        failed_params = getattr(failed_step, "params", {}) or {}
        success_params = getattr(success_step, "params", {}) or {}

        # 找出参数差异
        transform_spec = self._diff_params(mode, failed_params, success_params)
        if not transform_spec:
            return None

        rule_id = CorrectionRule.compute_rule_id(
            mode.mode_id, RuleType.PARAM_TRANSFORM.value, transform_spec
        )

        return CorrectionRule(
            rule_id=rule_id,
            mode_id=mode.mode_id,
            tool=mode.tool,
            rule_type=RuleType.PARAM_TRANSFORM.value,
            transform_spec=transform_spec,
            evidence_count=1,
            source_records=[{
                "record_id": getattr(failure_record, "id", ""),
                "step_index": mode.source_step_index,
                "outcome": "failure",
            }, {
                "record_id": getattr(success_record, "id", ""),
                "step_index": 0,
                "outcome": "success",
            }],
        )

    def _build_constraint_rule(
        self,
        mode: FailureMode,
        failure_record,
        success_record,
    ) -> Optional[CorrectionRule]:
        """构建提示约束规则。"""
        # 从失败模式描述和成功 workaround 中提取约束
        failure_reason = getattr(failure_record, "failure_reason", "")
        workaround = getattr(success_record, "workaround", "")

        constraint = self._extract_constraint(mode, failure_reason, workaround)
        if not constraint:
            return None

        transform_spec = {
            "constraint": constraint,
            "applies_to": mode.tool,
        }

        rule_id = CorrectionRule.compute_rule_id(
            mode.mode_id, RuleType.PROMPT_CONSTRAINT.value, transform_spec
        )

        return CorrectionRule(
            rule_id=rule_id,
            mode_id=mode.mode_id,
            tool=mode.tool,
            rule_type=RuleType.PROMPT_CONSTRAINT.value,
            transform_spec=transform_spec,
            evidence_count=1,
            source_records=[{
                "record_id": getattr(failure_record, "id", ""),
                "step_index": mode.source_step_index,
                "outcome": "failure",
            }],
        )

    def _diff_params(
        self,
        mode: FailureMode,
        failed_params: dict,
        success_params: dict,
    ) -> dict:
        """对比失败和成功的参数差异，提取变换规则。"""
        # URL 编码损坏特化检测
        if mode.pattern == "url_encoding_corruption":
            failed_url = failed_params.get("url", "")
            success_url = success_params.get("url", "")
            if failed_url != success_url:
                return {
                    "param_key": "url",
                    "transform": "urlencode_cjk",
                    "hint": f"LLM生成的URL含损坏的percent-encoding，应使用search action代替手动编码",
                }

        # 通用参数差异检测
        diff_keys = set()
        for k in set(list(failed_params.keys()) + list(success_params.keys())):
            fv = failed_params.get(k)
            sv = success_params.get(k)
            if fv != sv and k not in ("action",):
                diff_keys.add(k)

        if diff_keys:
            key = sorted(diff_keys)[0]
            return {
                "param_key": key,
                "transform": "auto_correct",
                "hint": f"参数 '{key}' 在失败和成功记录间不同",
            }

        return {}

    def _extract_constraint(
        self,
        mode: FailureMode,
        failure_reason: str,
        workaround: str,
    ) -> str:
        """从失败原因和 workaround 中提取约束。"""
        # URL 编码特化
        if mode.pattern == "url_encoding_corruption":
            return "不要手动percent-encode CJK字符，使用search action代替"

        # 超时特化
        if mode.pattern == "timeout":
            if workaround:
                return f"该任务容易超时，建议{workaround}"
            return "该任务容易超时，考虑增加超时时间或简化操作"

        # 权限特化
        if mode.pattern == "permission_denied":
            return "该操作可能需要额外权限，先检查权限再执行"

        # 通用：从 workaround 中提取
        if workaround:
            return workaround[:128]

        return ""

    @staticmethod
    def _find_step(record, tool_name: str, outcome: str):
        """在记录中找到指定工具和结果的步。"""
        steps = getattr(record, "tool_steps", []) or []
        for step in steps:
            if getattr(step, "tool_name", "") == tool_name and getattr(step, "outcome", "") == outcome:
                return step
        return None


# ── P2: 修正注入器 ──────────────────────────────────────────────

class CorrectionInjector:
    """在工具调用前，注入修正规则。

    用法::

        injector = CorrectionInjector(rule_store)
        correction = injector.get_correction("browser_use", {"action": "open", "url": "..."})
        if correction:
            modified_params = correction.apply(params)
    """

    def __init__(self, rule_store: "CorrectionRuleStore" = None) -> None:
        self._rule_store = rule_store

    def get_correction(
        self,
        tool_name: str,
        params: dict,
        mode_id: str = "",
    ) -> Optional["Correction"]:
        """获取对指定工具调用的修正。

        Args:
            tool_name: 工具名
            params: 工具参数
            mode_id: 可选的失败模式ID（用于精确匹配）

        Returns:
            Correction 实例或 None（无可用修正）。
        """
        if not _ENABLED or not self._rule_store:
            return None

        # 查找匹配的 active 规则
        rules = self._rule_store.find_applicable_rules(tool_name, mode_id)
        if not rules:
            return None

        # 优先级：action_substitute > param_transform > prompt_constraint
        # 同类型内按 confidence 降序
        rules.sort(key=lambda r: (
            -list(RuleType).index(RuleType(r.rule_type)) if r.rule_type in [rt.value for rt in RuleType] else 99,
            -r.confidence,
        ))

        # 取最高优先级的规则
        best_rule = rules[0]

        return Correction(
            rule=best_rule,
            tool_name=tool_name,
            original_params=params,
        )

    def get_prompt_constraints(self, tool_name: str) -> List[str]:
        """获取对指定工具的提示约束列表。

        Returns:
            约束字符串列表（用于注入 system prompt）。
        """
        if not _ENABLED or not self._rule_store:
            return []

        rules = self._rule_store.find_applicable_rules(
            tool_name, rule_type=RuleType.PROMPT_CONSTRAINT.value
        )
        return [
            r.transform_spec.get("constraint", "")
            for r in rules
            if r.transform_spec.get("constraint")
        ]


@dataclass
class Correction:
    """一次修正的应用实例。"""
    rule: CorrectionRule
    tool_name: str
    original_params: dict

    def apply(self) -> dict:
        """应用修正，返回修改后的参数。"""
        if self.rule.rule_type == RuleType.ACTION_SUBSTITUTE.value:
            return self._apply_substitute()
        elif self.rule.rule_type == RuleType.PARAM_TRANSFORM.value:
            return self._apply_transform()
        return self.original_params

    def _apply_substitute(self) -> dict:
        """应用工具替换。"""
        spec = self.rule.transform_spec
        new_params = dict(self.original_params)
        new_params["action"] = spec.get("to_action", self.original_params.get("action"))
        return new_params

    def _apply_transform(self) -> dict:
        """应用参数变换。"""
        spec = self.rule.transform_spec
        param_key = spec.get("param_key", "")
        transform = spec.get("transform", "")

        new_params = dict(self.original_params)

        if transform == "urlencode_cjk" and param_key in new_params:
            # URL 编码修正：使用 search action 代替手动编码
            url_value = new_params.get(param_key, "")
            if isinstance(url_value, str) and re.search(r"[\u4e00-\u9fff]", url_value):
                # 含 CJK 字符 → 建议使用 search action
                new_params["action"] = "search"
                # 提取搜索关键词
                from urllib.parse import unquote
                decoded = unquote(url_value)
                # 简化：取 URL 路径最后一段作为搜索词
                new_params["query"] = decoded.split("/")[-1] if "/" in decoded else decoded
                if param_key in new_params:
                    del new_params[param_key]

        return new_params

    def describe(self) -> str:
        """人类可读的修正描述。"""
        if self.rule.rule_type == RuleType.ACTION_SUBSTITUTE.value:
            spec = self.rule.transform_spec
            return f"将 {self.tool_name}.{spec.get('from_action', '?')} 替换为 {spec.get('to_tool', '?')}.{spec.get('to_action', '?')}"
        elif self.rule.rule_type == RuleType.PARAM_TRANSFORM.value:
            spec = self.rule.transform_spec
            return f"对 {self.tool_name}.{spec.get('param_key', '?')} 应用 {spec.get('transform', '?')} 变换"
        elif self.rule.rule_type == RuleType.PROMPT_CONSTRAINT.value:
            return self.rule.transform_spec.get("constraint", "")
        return f"未知修正类型: {self.rule.rule_type}"


# ── P3: 修正验证器 ──────────────────────────────────────────────

class CorrectionVerifier:
    """验证注入的修正是否有效。

    验证逻辑：
      1. 检查注入修正后的工具调用是否成功
      2. 更新规则的 success_count / failure_count
      3. 自动升降级规则状态

    用法::

        verifier = CorrectionVerifier(rule_store)
        verifier.verify(rule_id, success=True)
    """

    def __init__(self, rule_store: "CorrectionRuleStore" = None) -> None:
        self._rule_store = rule_store

    def verify(self, rule_id: str, success: bool) -> Optional[CorrectionRule]:
        """验证一条修正规则的效果。

        Args:
            rule_id: 修正规则ID
            success: 注入后是否成功

        Returns:
            更新后的 CorrectionRule 或 None。
        """
        if not _ENABLED or not self._rule_store:
            return None

        rule = self._rule_store.get_rule(rule_id)
        if not rule:
            return None

        rule.record_outcome(success)
        rule.update_confidence()

        # 持久化
        self._rule_store.save_rule(rule)

        logger.info(
            "CorrectionRule %s 验证: %s → confidence=%.2f, status=%s",
            rule_id, "成功" if success else "失败",
            rule.confidence, rule.status,
        )

        return rule

    def verify_from_record(self, record) -> List[CorrectionRule]:
        """从一条 ExperienceRecord 中验证所有相关修正规则。

        查找记录中所有工具步对应的修正规则，根据步结果更新规则。
        """
        if not _ENABLED or not self._rule_store:
            return []

        updated: List[CorrectionRule] = []
        tool_steps = getattr(record, "tool_steps", []) or []

        for step in tool_steps:
            tool_name = getattr(step, "tool_name", "")
            outcome = getattr(step, "outcome", "")
            if outcome not in ("success", "error"):
                continue

            # 查找该工具的所有 probation/active 规则
            rules = self._rule_store.find_applicable_rules(
                tool_name, status_filter=[
                    RuleStatus.PROBATION.value,
                    RuleStatus.ACTIVE.value,
                ]
            )

            for rule in rules:
                updated_rule = self.verify(rule.rule_id, outcome == "success")
                if updated_rule:
                    updated.append(updated_rule)

        return updated


# ── 规则存储 ────────────────────────────────────────────────────

class CorrectionRuleStore:
    """修正规则的持久化存储。

    存储结构::

        ~/.yanzhiti/correction_rules/
          ├── rules.jsonl          # 所有规则
          └── index.json           # 索引（tool → rule_ids, mode → rule_ids）
    """

    def __init__(self, data_dir: str = "") -> None:
        self._data_dir = data_dir or _CORRECTION_DIR
        self._rules: Dict[str, CorrectionRule] = {}
        self._tool_index: Dict[str, List[str]] = {}  # tool → [rule_ids]
        self._mode_index: Dict[str, List[str]] = {}  # mode_id → [rule_ids]
        self._loaded = False

    def _ensure_dir(self) -> None:
        os.makedirs(self._data_dir, exist_ok=True)

    def _load(self) -> None:
        """从磁盘加载规则。"""
        if self._loaded:
            return
        rules_file = os.path.join(self._data_dir, "rules.jsonl")
        if not os.path.exists(rules_file):
            self._loaded = True
            return

        try:
            with open(rules_file, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    d = json.loads(line)
                    rule = CorrectionRule.from_dict(d)
                    self._rules[rule.rule_id] = rule
                    self._index_rule(rule)
        except Exception as e:
            logger.warning("加载修正规则失败: %s", e)

        self._loaded = True

    def _index_rule(self, rule: CorrectionRule) -> None:
        """更新索引。"""
        # tool 索引
        self._tool_index.setdefault(rule.tool, [])
        if rule.rule_id not in self._tool_index[rule.tool]:
            self._tool_index[rule.tool].append(rule.rule_id)
        # mode 索引
        self._mode_index.setdefault(rule.mode_id, [])
        if rule.rule_id not in self._mode_index[rule.mode_id]:
            self._mode_index[rule.mode_id].append(rule.rule_id)

    def save_rule(self, rule: CorrectionRule) -> None:
        """保存一条规则（新增或更新）。"""
        self._load()
        self._ensure_dir()

        self._rules[rule.rule_id] = rule
        self._index_rule(rule)

        # 追加写入 JSONL
        rules_file = os.path.join(self._data_dir, "rules.jsonl")
        with open(rules_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(rule.to_dict(), ensure_ascii=False) + "\n")

    def get_rule(self, rule_id: str) -> Optional[CorrectionRule]:
        """获取一条规则。"""
        self._load()
        return self._rules.get(rule_id)

    def find_applicable_rules(
        self,
        tool_name: str,
        mode_id: str = "",
        rule_type: str = "",
        status_filter: list = None,
    ) -> List[CorrectionRule]:
        """查找适用的修正规则。

        Args:
            tool_name: 工具名
            mode_id: 可选的失败模式ID
            rule_type: 可选的规则类型过滤
            status_filter: 可选的状态过滤（默认只返回 active）

        Returns:
            匹配的 CorrectionRule 列表。
        """
        self._load()

        if status_filter is None:
            status_filter = [RuleStatus.ACTIVE.value]

        candidates: List[CorrectionRule] = []

        # 从 tool 索引查找
        rule_ids = set(self._tool_index.get(tool_name, []))
        # 如果指定了 mode_id，也加入 mode 索引
        if mode_id:
            rule_ids.update(self._mode_index.get(mode_id, []))

        for rid in rule_ids:
            rule = self._rules.get(rid)
            if not rule:
                continue
            if rule.status not in status_filter:
                continue
            if rule_type and rule.rule_type != rule_type:
                continue
            candidates.append(rule)

        return candidates

    def get_all_rules(self, status_filter: list = None) -> List[CorrectionRule]:
        """获取所有规则。"""
        self._load()
        rules = list(self._rules.values())
        if status_filter:
            rules = [r for r in rules if r.status in status_filter]
        return rules

    def get_stats(self) -> dict:
        """返回存储统计。"""
        self._load()
        status_counts: Dict[str, int] = {}
        type_counts: Dict[str, int] = {}
        for rule in self._rules.values():
            status_counts[rule.status] = status_counts.get(rule.status, 0) + 1
            type_counts[rule.rule_type] = type_counts.get(rule.rule_type, 0) + 1
        return {
            "total_rules": len(self._rules),
            "by_status": status_counts,
            "by_type": type_counts,
        }


# ── 模块级单例 ──────────────────────────────────────────────────

_global_rule_store: Optional[CorrectionRuleStore] = None
_global_miner: Optional[CorrectionRuleMiner] = None
_global_injector: Optional[CorrectionInjector] = None
_global_verifier: Optional[CorrectionVerifier] = None


def get_correction_rule_store() -> CorrectionRuleStore:
    """获取全局 CorrectionRuleStore 单例。"""
    global _global_rule_store
    if _global_rule_store is None:
        _global_rule_store = CorrectionRuleStore()
    return _global_rule_store


def get_correction_rule_miner(store=None) -> CorrectionRuleMiner:
    """获取全局 CorrectionRuleMiner 单例。"""
    global _global_miner
    if _global_miner is None:
        _global_miner = CorrectionRuleMiner(store or get_correction_rule_store())
    return _global_miner


def get_correction_injector(rule_store=None) -> CorrectionInjector:
    """获取全局 CorrectionInjector 单例。"""
    global _global_injector
    if _global_injector is None:
        _global_injector = CorrectionInjector(rule_store or get_correction_rule_store())
    return _global_injector


def get_correction_verifier(rule_store=None) -> CorrectionVerifier:
    """获取全局 CorrectionVerifier 单例。"""
    global _global_verifier
    if _global_verifier is None:
        _global_verifier = CorrectionVerifier(rule_store or get_correction_rule_store())
    return _global_verifier


def enabled() -> bool:
    """CorrectionRule 模块是否启用。"""
    return _ENABLED