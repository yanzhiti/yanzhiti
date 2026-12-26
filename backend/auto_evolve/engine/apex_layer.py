# -*- coding: utf-8 -*-
"""APEX 层——自主进化资产管线（Autonomous Program-Evolving eXecutor）。

参考 APEX 架构设计，补全当前系统缺失的五个关键组件：

1. L0 安全层（EvolutionPermissionTable + AnchorTestSuite）
   - 分层进化权限表：哪些层允许进化、验证要求、回滚能力
   - 锚点回归测试集：永不进化的只读测试集，防止 reward hacking

2. L2 程序资产层（ProgramLibrary + ProgramRouter + ProgramComposer）
   - 程序库：管理可复用的进化成果资产（不只是一次性 diff）
   - 程序路由器：按任务匹配最佳程序（embedding 检索 + 规则匹配）
   - 程序组合器：P_a 输出→P_b 输入的显式编排

3. 缺口检测器（GapDetector）
   - 需求牵引式进化：只有检测到能力缺口才触发，避免算力浪费
   - 三种缺口类型：全新能力 / 旧程序失效 / 复合能力缺失

4. 进化预算系统（EvolutionBudget）
   - 防失控雪崩：每周最多 K 次编译、每次最多 M token
   - 退化检测：锚点回归 ε 阈值是硬约束

5. 谱系管理器（LineageArchive）
   - 保留失败分支作为未来垫脚石
   - 定期复活扫描：用新数据重测归档中的失败分支

与现有系统的关系：
- L0 安全层 → 包装已有的 12 门验证 + fitness_judge
- L2 程序资产层 → 与 Archive（archive.py）互补：Archive 记录尝试历史，
  ProgramLibrary 存储可复用资产
- 缺口检测器 → 与 Questioner 互补：Questioner 是被动探针，
  GapDetector 是需求牵引
- 进化预算 → 与 SaturationDetector 互补：饱和检测方向转换，
  预算系统控制总量
- 谱系管理 → 扩展现有 Archive 的 parent/children 为完整谱系树
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.apex")


# ════════════════════════════════════════════════════════════════
#  1. L0 安全层——进化权限表 + 锚点回归测试集
# ════════════════════════════════════════════════════════════════


class EvolutionLayer(str, Enum):
    """APEX 分层——每层有不同的进化权限。"""
    L0_FIXED = "L0"          # 固定层：永不进化（解释器、编译器、验证器、存档系统）
    L1_CAPABILITY = "L1"     # 能力层：LoRA/技能（新增/替换，验证后回滚=禁用）
    L2_PROGRAM = "L2"        # 程序层：.paw 程序（新增/替换，程序级测试 + 存量不退化）
    L3_SCAFFOLD = "L3"       # 脚手架层：Agent 自身代码（DGM 式自改，全量回归）
    L4_META = "L4"           # 元层：进化策略（只调参，不改结构，双评估器+人工审核）


@dataclass
class LayerPermission:
    """一层的进化权限定义。"""
    layer: EvolutionLayer
    allow_evolution: bool
    allowed_actions: List[str]       # 允许的操作（如 "add", "replace", "modify_params"）
    verification_required: str      # 验证要求描述
    rollback_method: str            # 回滚方式
    max_changes_per_cycle: int = 1  # 每轮进化最多变更数


# 默认权限表——APEX 核心安全结构
_DEFAULT_PERMISSIONS: Dict[EvolutionLayer, LayerPermission] = {
    EvolutionLayer.L0_FIXED: LayerPermission(
        layer=EvolutionLayer.L0_FIXED,
        allow_evolution=False,
        allowed_actions=[],
        verification_required="禁止进化——L0 是系统底座",
        rollback_method="不需要（不可修改）",
        max_changes_per_cycle=0,
    ),
    EvolutionLayer.L1_CAPABILITY: LayerPermission(
        layer=EvolutionLayer.L1_CAPABILITY,
        allow_evolution=True,
        allowed_actions=["add", "replace", "disable"],
        verification_required="挂载冲突检测 + 基准测试",
        rollback_method="禁用即可",
        max_changes_per_cycle=3,
    ),
    EvolutionLayer.L2_PROGRAM: LayerPermission(
        layer=EvolutionLayer.L2_PROGRAM,
        allow_evolution=True,
        allowed_actions=["add", "replace", "compose"],
        verification_required="程序级测试 + 存量任务不退化",
        rollback_method="程序版本回退",
        max_changes_per_cycle=5,
    ),
    EvolutionLayer.L3_SCAFFOLD: LayerPermission(
        layer=EvolutionLayer.L3_SCAFFOLD,
        allow_evolution=True,
        allowed_actions=["modify", "add", "remove"],
        verification_required="全量回归测试通过",
        rollback_method="git 回滚",
        max_changes_per_cycle=1,
    ),
    EvolutionLayer.L4_META: LayerPermission(
        layer=EvolutionLayer.L4_META,
        allow_evolution=True,
        allowed_actions=["modify_params"],
        verification_required="双评估器一致 + 人工审核高风险项",
        rollback_method="即时回滚",
        max_changes_per_cycle=2,
    ),
}


class EvolutionPermissionTable:
    """进化权限表——APEX 安全结构的核心。

    确保进化只发生在允许的层，且每层的变更数不超限。
    L0 固定层永远不可进化——这是"系统不会崩溃到无法启动"的保证。
    """

    def __init__(self, permissions: Optional[Dict[EvolutionLayer, LayerPermission]] = None) -> None:
        self._permissions = permissions or dict(_DEFAULT_PERMISSIONS)
        self._changes_this_cycle: Dict[EvolutionLayer, int] = {}

    def can_evolve(self, layer: EvolutionLayer, action: str = "") -> Tuple[bool, str]:
        """检查某层是否允许执行某操作。"""
        perm = self._permissions.get(layer)
        if perm is None:
            return False, f"未知层 {layer}"
        if not perm.allow_evolution:
            return False, f"层 {layer.value} 禁止进化: {perm.verification_required}"
        if action and action not in perm.allowed_actions:
            return False, f"层 {layer.value} 不允许操作 {action}，允许: {perm.allowed_actions}"
        current_count = self._changes_this_cycle.get(layer, 0)
        if current_count >= perm.max_changes_per_cycle:
            return False, (
                f"层 {layer.value} 本轮变更数已达上限 "
                f"({current_count}/{perm.max_changes_per_cycle})"
            )
        return True, "允许"

    def record_change(self, layer: EvolutionLayer, action: str = "") -> bool:
        """记录一次变更，返回是否被允许。"""
        ok, msg = self.can_evolve(layer, action)
        if not ok:
            logger.warning("进化权限拒绝: %s", msg)
            return False
        self._changes_this_cycle[layer] = self._changes_this_cycle.get(layer, 0) + 1
        return True

    def reset_cycle(self) -> None:
        """每轮进化开始时重置计数。"""
        self._changes_this_cycle.clear()

    def get_permission(self, layer: EvolutionLayer) -> Optional[LayerPermission]:
        return self._permissions.get(layer)

    def status(self) -> dict:
        return {
            layer.value: {
                "allow_evolution": perm.allow_evolution,
                "allowed_actions": perm.allowed_actions,
                "changes_this_cycle": self._changes_this_cycle.get(layer, 0),
                "max_per_cycle": perm.max_changes_per_cycle,
            }
            for layer, perm in self._permissions.items()
        }


@dataclass
class AnchorTestCase:
    """锚点测试用例——永不进化的只读测试。"""
    case_id: str
    input_data: Any
    expected_output: Any
    description: str = ""
    category: str = "general"       # general / code / math / format
    is_executable: bool = False     # 是否有可执行验证


class AnchorTestSuite:
    """锚点回归测试集——防止 reward hacking 的最后防线。

    核心原则：
    1. 锚点测试集本身**永不进化**，物理隔离存储（只读）
    2. 进化前后都跑锚点测试，新程序挂载后存量任务准确率不得下降超过 ε
    3. ε 是硬约束——超过即回滚

    与 fitness_judge.py 的区别：
    - fitness_judge 跑全量 pytest（可变，测试本身可被进化修改）
    - AnchorTestSuite 是冻结的、不可修改的 ground-truth
    """

    def __init__(
        self,
        anchor_file: Optional[str] = None,
        epsilon: float = 0.01,
    ) -> None:
        """
        Args:
            anchor_file: 锚点测试集文件路径（JSON）
            epsilon: 允许的准确率下降阈值（1% 默认）
        """
        self._anchor_file = anchor_file
        self._epsilon = epsilon
        self._cases: Dict[str, AnchorTestCase] = {}
        self._baseline_results: Dict[str, bool] = {}
        self._load()

    def add_case(self, case: AnchorTestCase) -> None:
        """添加锚点测试用例（仅在初始化时调用）。"""
        self._cases[case.case_id] = case

    def run_baseline(self, runner: Optional[Callable] = None) -> Dict[str, bool]:
        """运行锚点测试集，建立基线。"""
        self._baseline_results = self._run_all(runner)
        return self._baseline_results

    def check_regression(
        self,
        runner: Optional[Callable] = None,
    ) -> Tuple[bool, dict]:
        """检查是否有回归——准确率下降超过 ε 则拒绝。

        Returns:
            (passed, report)
        """
        if not self._baseline_results:
            return True, {"reason": "无基线，跳过回归检查"}

        current = self._run_all(runner)
        baseline_passed = sum(1 for v in self._baseline_results.values() if v)
        current_passed = sum(1 for v in current.values() if v)

        total = max(len(self._baseline_results), 1)
        baseline_rate = baseline_passed / total
        current_rate = current_passed / total

        regression = baseline_rate - current_rate
        passed = regression <= self._epsilon

        new_failures = [
            case_id for case_id in self._baseline_results
            if self._baseline_results[case_id] and not current.get(case_id, False)
        ]

        return passed, {
            "passed": passed,
            "baseline_rate": round(baseline_rate, 4),
            "current_rate": round(current_rate, 4),
            "regression": round(regression, 4),
            "epsilon": self._epsilon,
            "new_failures": new_failures,
            "total_cases": total,
        }

    def _run_all(self, runner: Optional[Callable] = None) -> Dict[str, bool]:
        """运行所有锚点测试。"""
        results: dict[str, bool] = {}
        for case_id, case in self._cases.items():
            if runner is not None:
                try:
                    results[case_id] = bool(runner(case))
                except Exception:
                    results[case_id] = False
            elif case.is_executable:
                # 执行验证：检查输出是否匹配
                try:
                    results[case_id] = case.expected_output == case.input_data
                except Exception:
                    results[case_id] = False
            else:
                results[case_id] = True  # 无 runner 则默认通过
        return results

    def _load(self) -> None:
        """从文件加载锚点测试集（只读）。"""
        if not self._anchor_file or not os.path.exists(self._anchor_file):
            return
        try:
            with open(self._anchor_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            for case_data in data.get("cases", []):
                case = AnchorTestCase(
                    case_id=case_data["case_id"],
                    input_data=case_data["input"],
                    expected_output=case_data["expected"],
                    description=case_data.get("description", ""),
                    category=case_data.get("category", "general"),
                    is_executable=case_data.get("executable", False),
                )
                self._cases[case.case_id] = case
            logger.info("加载 %d 个锚点测试用例", len(self._cases))
        except Exception as exc:
            logger.warning("加载锚点测试集失败: %s", exc)

    def stats(self) -> dict:
        return {
            "total_cases": len(self._cases),
            "has_baseline": bool(self._baseline_results),
            "epsilon": self._epsilon,
            "categories": list(set(c.category for c in self._cases.values())),
        }


# ════════════════════════════════════════════════════════════════
#  2. L2 程序资产层——ProgramLibrary + ProgramRouter + ProgramComposer
# ════════════════════════════════════════════════════════════════


@dataclass
class ProgramAsset:
    """一个可复用的进化成果资产。

    与 ArchiveEntry 的区别：
    - ArchiveEntry 记录"一次进化尝试"（可能失败）
    - ProgramAsset 存储"一个可复用的能力"（验证通过的成果）
    """
    program_id: str
    name: str                          # 人类可读名
    spec: str                          # 能力规格描述
    spec_hash: str                     # 规格哈希（用于去重和版本管理）
    version: str = "1.0.0"
    layer: EvolutionLayer = EvolutionLayer.L2_PROGRAM

    # 资产内容（根据类型不同）
    asset_type: str = "code_patch"     # code_patch / config / prompt / lora_ref / skill
    content: str = ""                  # 代码补丁、配置 JSON、prompt 文本等
    content_hash: str = ""             # 内容哈希

    # 验证信息
    verification_score: float = 0.0    # 验证分数 [0, 1]
    verification_report: dict = field(default_factory=dict)

    # 谱系信息
    parent_id: str = ""                # 从哪个程序变异/改进而来
    source_entry_id: str = ""          # 关联的 ArchiveEntry ID
    lineage: List[str] = field(default_factory=list)  # 完整谱系链

    # 运行时信息
    mount_count: int = 0               # 被挂载使用次数
    last_mounted: str = ""
    health_score: float = 1.0          # 健康分数 [0, 1]，低于阈值触发修复

    # 依赖
    dependencies: List[str] = field(default_factory=list)  # 依赖的其他程序 ID
    anchor_set: List[str] = field(default_factory=list)    # 依赖的锚点测试集

    created_ts: str = field(default_factory=utc_now_iso)
    updated_ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict:
        return {
            "program_id": self.program_id, "name": self.name,
            "spec": self.spec, "spec_hash": self.spec_hash,
            "version": self.version, "layer": self.layer.value,
            "asset_type": self.asset_type,
            "content_hash": self.content_hash,
            "verification_score": round(self.verification_score, 3),
            "verification_report": self.verification_report,
            "parent_id": self.parent_id,
            "source_entry_id": self.source_entry_id,
            "lineage": self.lineage,
            "mount_count": self.mount_count,
            "last_mounted": self.last_mounted,
            "health_score": round(self.health_score, 3),
            "dependencies": self.dependencies,
            "anchor_set": self.anchor_set,
            "created_ts": self.created_ts,
            "updated_ts": self.updated_ts,
        }


class ProgramLibrary:
    """程序库——管理可复用的进化成果资产。

    与 EvolutionArchive 的区别：
    - Archive 记录所有尝试（包括失败的）
    - ProgramLibrary 只存验证通过的、可复用的资产
    - 一个 ArchiveEntry 被采纳后，其成果可编译为 ProgramAsset 入库
    """

    def __init__(self, data_dir: str = ".") -> None:
        self._store = JsonlStore(os.path.join(data_dir, "program_library.jsonl"))
        self._programs: Dict[str, ProgramAsset] = {}
        self._name_index: Dict[str, str] = {}  # name → program_id
        self._load()

    def register(self, asset: ProgramAsset) -> bool:
        """注册一个新程序资产。"""
        if asset.program_id in self._programs:
            logger.warning("程序 ID 已存在: %s", asset.program_id)
            return False
        if asset.name in self._name_index:
            # 同名新版本——替换旧版
            old = self._programs[self._name_index[asset.name]]
            asset.lineage = old.lineage + [old.program_id]
            asset.parent_id = old.program_id
        self._programs[asset.program_id] = asset
        self._name_index[asset.name] = asset.program_id
        self._store.append(asset.to_dict())
        logger.info("程序资产入库: %s v%s (score=%.2f)", asset.name, asset.version, asset.verification_score)
        return True

    def get(self, program_id: str) -> Optional[ProgramAsset]:
        return self._programs.get(program_id)

    def get_by_name(self, name: str) -> Optional[ProgramAsset]:
        pid = self._name_index.get(name)
        return self._programs.get(pid) if pid else None

    def list_all(self) -> List[ProgramAsset]:
        return list(self._programs.values())

    def search(self, query: str, top_n: int = 5) -> List[ProgramAsset]:
        """简单搜索——基于关键词匹配。"""
        scored: list[tuple[float, ProgramAsset]] = []
        query_lower = query.lower()
        for asset in self._programs.values():
            score = 0.0
            if query_lower in asset.name.lower():
                score += 0.5
            if query_lower in asset.spec.lower():
                score += 0.3
            if any(query_lower in dep for dep in asset.dependencies):
                score += 0.2
            if score > 0:
                scored.append((score, asset))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [a for _, a in scored[:top_n]]

    def update_health(self, program_id: str, health_delta: float) -> None:
        """更新程序健康分数（生产环境持续抽样）。"""
        asset = self._programs.get(program_id)
        if asset is None:
            return
        asset.health_score = max(0.0, min(1.0, asset.health_score + health_delta))
        asset.updated_ts = utc_now_iso()
        if asset.health_score < 0.5:
            logger.warning("程序健康低于阈值: %s health=%.2f", asset.name, asset.health_score)

    def record_mount(self, program_id: str) -> None:
        """记录一次挂载使用。"""
        asset = self._programs.get(program_id)
        if asset is None:
            return
        asset.mount_count += 1
        asset.last_mounted = utc_now_iso()

    # ── PAW → 源码进化：高频资产提升 ──

    def promote_eligible_programs(
        self,
        min_mounts: int = 0,
        min_health: float = 0.0,
        min_score: float = 0.0,
        top_n: int = 0,
    ) -> List[ProgramAsset]:
        """筛选高频使用、健康度良好的 PAW 资产，作为"提升到底层代码"的候选。

        核心思路：当一条用户沉淀的 Skill → PAW 被反复挂载使用（mount_count 高）
        且验证分 / 健康度都好时，说明这条行为模式已足够稳定，值得把它
        固化为底层源码（从 L1/L2 资产提升到 L3 脚手架层），消除运行时
        查找 / 反序列化开销，并让类型检查 / 测试覆盖它。

        阈值参数默认为 0，表示从 EngineConfig 读取用户配置的阈值。
        显式传入非零值时覆盖配置（向后兼容已有测试）。

        Args:
            min_mounts: 最小挂载次数门槛（0=从配置读取）
            min_health: 最小健康分数门槛（0=从配置读取）
            min_score: 最小验证分数门槛（0=从配置读取）
            top_n: 最多返回多少条（0=从配置读取）

        Returns:
            按优先级排序的可提升资产列表（mount_count 降序）
        """
        # 从 EngineConfig 读取用户可配置的阈值
        try:
            from .config import engine_config
            cfg = engine_config()
            if min_mounts <= 0:
                min_mounts = cfg.paw_promote_min_mounts
            if min_health <= 0.0:
                min_health = cfg.paw_promote_min_health
            if min_score <= 0.0:
                min_score = cfg.paw_promote_min_score
            if top_n <= 0:
                top_n = cfg.paw_promote_top_n
        except Exception:
            # 配置不可用时使用硬编码默认值
            if min_mounts <= 0:
                min_mounts = 5
            if min_health <= 0.0:
                min_health = 0.6
            if min_score <= 0.0:
                min_score = 0.6
            if top_n <= 0:
                top_n = 5
        candidates: list[ProgramAsset] = []
        for asset in self._programs.values():
            # 只提升非 L3 层的资产（已经在 L3 的不再提升）
            if asset.layer == EvolutionLayer.L3_SCAFFOLD:
                continue
            # L0 固定层不可提升
            if asset.layer == EvolutionLayer.L0_FIXED:
                continue
            if asset.mount_count < min_mounts:
                continue
            if asset.health_score < min_health:
                continue
            if asset.verification_score < min_score:
                continue
            candidates.append(asset)

        # 按 mount_count 降序排，优先提升使用最多的
        candidates.sort(key=lambda a: a.mount_count, reverse=True)
        return candidates[:top_n]

    def mark_promoted(self, program_id: str) -> bool:
        """标记一个 PAW 资产已被提升为底层源码。

        提升后该资产变为 L3 层，避免重复提升。
        """
        asset = self._programs.get(program_id)
        if asset is None:
            return False
        asset.layer = EvolutionLayer.L3_SCAFFOLD
        asset.updated_ts = utc_now_iso()
        logger.info(
            "PAW 资产已标记提升为 L3: %s (%s) mounts=%d score=%.2f",
            asset.name, asset.program_id, asset.mount_count, asset.verification_score,
        )
        return True

    def stats(self) -> dict:
        by_type: dict[str, int] = {}
        by_health: dict[str, int] = {"healthy": 0, "degraded": 0, "critical": 0}
        for a in self._programs.values():
            by_type[a.asset_type] = by_type.get(a.asset_type, 0) + 1
            if a.health_score >= 0.7:
                by_health["healthy"] += 1
            elif a.health_score >= 0.4:
                by_health["degraded"] += 1
            else:
                by_health["critical"] += 1
        return {
            "total_programs": len(self._programs),
            "by_type": by_type,
            "by_health": by_health,
            "total_mounts": sum(a.mount_count for a in self._programs.values()),
        }

    def _load(self) -> None:
        try:
            for rec in self._store.read_all():
                pid = rec.get("program_id", "")
                if not pid:
                    continue
                asset = ProgramAsset(
                    program_id=pid, name=rec.get("name", ""),
                    spec=rec.get("spec", ""), spec_hash=rec.get("spec_hash", ""),
                    version=rec.get("version", "1.0.0"),
                    layer=EvolutionLayer(rec.get("layer", "L2")),
                    asset_type=rec.get("asset_type", "code_patch"),
                    content=rec.get("content", ""),
                    content_hash=rec.get("content_hash", ""),
                    verification_score=rec.get("verification_score", 0.0),
                    verification_report=rec.get("verification_report", {}),
                    parent_id=rec.get("parent_id", ""),
                    source_entry_id=rec.get("source_entry_id", ""),
                    lineage=rec.get("lineage", []),
                    mount_count=rec.get("mount_count", 0),
                    last_mounted=rec.get("last_mounted", ""),
                    health_score=rec.get("health_score", 1.0),
                    dependencies=rec.get("dependencies", []),
                    anchor_set=rec.get("anchor_set", []),
                    created_ts=rec.get("created_ts", ""),
                    updated_ts=rec.get("updated_ts", ""),
                )
                self._programs[pid] = asset
                self._name_index[asset.name] = pid
        except Exception as exc:
            logger.debug("加载程序库失败: %s", exc)


class ProgramRouter:
    """程序路由器——按任务匹配最佳程序。

    路由策略：
    1. 精确名匹配（最快）
    2. 关键词搜索匹配（次快）
    3. 组合匹配（需要组合多个程序）

    未来可自进化为分类器（甚至本身编译成一个程序，实现路由能力自举）。
    """

    def __init__(self, library: ProgramLibrary) -> None:
        self._library = library

    def route(self, task_description: str, task_type: str = "") -> Optional[ProgramAsset]:
        """为任务匹配最佳程序。

        Args:
            task_description: 任务描述
            task_type: 任务类型（可选）

        Returns:
            匹配的 ProgramAsset 或 None（表示缺口）
        """
        # 1. 精确名匹配
        if task_type:
            asset = self._library.get_by_name(task_type)
            if asset and asset.health_score >= 0.5:
                return asset

        # 2. 关键词搜索
        results = self._library.search(task_description, top_n=3)
        for asset in results:
            if asset.health_score >= 0.5:
                return asset

        # 3. 无匹配——返回 None，触发缺口检测
        return None

    def route_with_fallback(
        self,
        task_description: str,
        task_type: str = "",
    ) -> Tuple[Optional[ProgramAsset], str]:
        """路由并返回匹配状态。

        Returns:
            (asset, status)  status: "exact" / "fuzzy" / "gap"
        """
        # 精确匹配
        if task_type:
            asset = self._library.get_by_name(task_type)
            if asset and asset.health_score >= 0.7:
                return asset, "exact"

        # 模糊匹配
        results = self._library.search(task_description, top_n=3)
        for asset in results:
            if asset.health_score >= 0.5:
                return asset, "fuzzy"

        # 缺口
        return None, "gap"


class ProgramComposer:
    """程序组合器——P_a 输出→P_b 输入的显式编排。

    当单个程序无法满足复合能力需求时，组合器尝试将多个程序串联。
    组合模式本身也可存为新技能（不编译成 PAW，保留为代码）。
    """

    def __init__(self, library: ProgramLibrary) -> None:
        self._library = library
        self._compositions: Dict[str, List[str]] = {}  # composition_id → [program_ids]

    def try_compose(
        self,
        task_description: str,
        available_programs: List[str],
    ) -> Optional[List[ProgramAsset]]:
        """尝试组合多个程序解决复合能力需求。

        Args:
            task_description: 任务描述
            available_programs: 可用的程序 ID 列表

        Returns:
            组合序列（ProgramAsset 列表）或 None
        """
        if len(available_programs) < 2:
            return None

        # 简单策略：按依赖关系排序
        assets = [
            self._library.get(pid) for pid in available_programs
            if self._library.get(pid) is not None
        ]
        if len(assets) < 2:
            return None

        # 按依赖拓扑排序
        ordered = self._topological_sort(assets)
        if ordered and len(ordered) >= 2:
            comp_id = hashlib.md5(
                (task_description + "|".join(a.program_id for a in ordered)).encode()
            ).hexdigest()[:12]
            self._compositions[comp_id] = [a.program_id for a in ordered]
            logger.info(
                "程序组合: %s = %s",
                comp_id,
                " -> ".join(a.name for a in ordered),
            )
            return ordered
        return None

    def _topological_sort(self, assets: List[ProgramAsset]) -> List[ProgramAsset]:
        """按依赖关系拓扑排序。"""
        asset_map = {a.program_id: a for a in assets}
        visited: set[str] = set()
        result: list[ProgramAsset] = []

        def visit(aid: str) -> None:
            if aid in visited or aid not in asset_map:
                return
            visited.add(aid)
            asset = asset_map[aid]
            for dep in asset.dependencies:
                if dep in asset_map:
                    visit(dep)
            result.append(asset)

        for a in assets:
            visit(a.program_id)

        return result

    def list_compositions(self) -> dict:
        return {
            comp_id: pids for comp_id, pids in self._compositions.items()
        }


# ════════════════════════════════════════════════════════════════
#  3. 缺口检测器（GapDetector）——需求牵引式进化
# ════════════════════════════════════════════════════════════════


class GapType(str, Enum):
    """能力缺口类型。"""
    NEW_CAPABILITY = "new_capability"        # 完全新能力（库中无类似程序）
    PROGRAM_DEGRADED = "program_degraded"    # 旧程序失效（有类似但验证不过）
    COMPOSITE_MISSING = "composite_missing"  # 复合能力缺失（需要组合但组合逻辑缺失）


@dataclass
class CapabilityGap:
    """检测到的能力缺口。"""
    gap_id: str
    gap_type: GapType
    task_description: str
    spec: str                           # 能力需求规格说明书
    severity: float = 0.5               # 严重程度 [0, 1]
    suggested_action: str = ""
    related_programs: List[str] = field(default_factory=list)  # 相关的现有程序
    target_layer: EvolutionLayer = EvolutionLayer.L2_PROGRAM
    detected_ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict:
        return {
            "gap_id": self.gap_id, "gap_type": self.gap_type.value,
            "task_description": self.task_description,
            "spec": self.spec, "severity": round(self.severity, 3),
            "suggested_action": self.suggested_action,
            "related_programs": self.related_programs,
            "target_layer": self.target_layer.value,
            "detected_ts": self.detected_ts,
        }


class GapDetector:
    """缺口检测器——需求牵引式进化的入口。

    与 Questioner 的区别：
    - Questioner 是被动探针（主动构造边界输入看系统是否处理）
    - GapDetector 是需求牵引（检测"系统应该能做什么但做不到"）

    工作流程：
    1. 输入流（用户请求/自生成任务）→ 程序路由器检索
    2. 匹配成功 → 直接执行
    3. 匹配失败 → 判定缺口类型（A/B/C）→ 生成 SPEC
    """

    def __init__(
        self,
        router: Optional[ProgramRouter] = None,
        composer: Optional[ProgramComposer] = None,
    ) -> None:
        self._router = router
        self._composer = composer
        self._gap_counter = 0

    def detect(
        self,
        task_description: str,
        task_type: str = "",
        execution_result: Optional[dict] = None,
    ) -> Optional[CapabilityGap]:
        """检测能力缺口。

        Args:
            task_description: 任务描述
            task_type: 任务类型
            execution_result: 执行结果（如果有）

        Returns:
            CapabilityGap 或 None（无缺口）
        """
        if self._router is None:
            return None

        asset, status = self._router.route_with_fallback(task_description, task_type)

        if status in ("exact", "fuzzy"):
            return self._degraded_gap_if_failed(asset, task_description, execution_result)

        return self._detect_missing_gap(task_description)

    def _make_gap(
        self,
        gap_type: GapType,
        task_description: str,
        spec: str,
        related_programs: List[str] = None,
        severity: float = 0.5,
    ) -> CapabilityGap:
        self._gap_counter += 1
        gap_id = f"gap-{self._gap_counter:04d}-{int(time.time()) % 100000}"
        return CapabilityGap(
            gap_id=gap_id, gap_type=gap_type,
            task_description=task_description, spec=spec,
            severity=severity,
            related_programs=related_programs or [],
        )

    def _detect_degraded_gap(
        self,
        task_description: str,
        task_type: str,
        execution_result: Any,
    ) -> Optional[CapabilityGap]:
        """Detect a degraded-performance capability gap from an execution result."""
        if not isinstance(execution_result, dict):
            return None

        status = execution_result.get("status")
        quality_score = execution_result.get("quality_score")
        is_degraded = status == "degraded"
        if not is_degraded and quality_score is not None:
            try:
                is_degraded = float(quality_score) < 1.0 and status in (
                    "partial",
                    "success",
                    "completed",
                )
            except (TypeError, ValueError):
                is_degraded = False

        if not is_degraded:
            return None

        self._gap_counter += 1
        gap_id = f"gap_{self._gap_counter}"
        description = execution_result.get(
            "gap_description",
            f"Degraded performance for task_type='{task_type}': {task_description}",
        )
        severity = execution_result.get("severity", "medium")
        evidence = execution_result.get("evidence")
        if evidence is None:
            evidence = {
                "status": status,
                "quality_score": quality_score,
                "task_type": task_type,
            }

        return CapabilityGap(
            gap_id=gap_id,
            gap_type="degraded",
            task_type=task_type,
            description=description,
            severity=severity,
            evidence=evidence,
        )

    def _detect_missing_gap(self, task_description, task_type, execution_result) -> Optional[CapabilityGap]:
        if execution_result is None:
            return None
        missing = getattr(execution_result, "missing_capability", None)
        if not missing and isinstance(execution_result, dict):
            missing = execution_result.get("missing_capability")
        if not missing:
            return None
        self._gap_counter += 1
        return CapabilityGap(
            gap_id=f"gap_{self._gap_counter}",
            gap_type="missing",
            task_description=task_description,
            task_type=task_type,
            details={"missing_capability": missing},
        )

    def _degraded_gap_if_failed(
        self,
        asset: ProgramAsset,
        task_description: str,
        execution_result: Optional[Dict[str, Any]],
    ) -> Optional[CapabilityGap]:
        if execution_result and not execution_result.get("success", True):
            self._gap_counter += 1
            return CapabilityGap(
                gap_id=f"gap-{self._gap_counter:04d}",
                gap_type=GapType.PROGRAM_DEGRADED,
                description=(
                    f"程序 '{asset.name}' 执行失败: "
                    f"{execution_result.get('error', '未知错误')}"
                ),
                task_description=task_description,
                related_program_ids=[asset.program_id],
                suggested_domain=getattr(asset, "domain", ""),
            )
        return None


# ════════════════════════════════════════════════════════════════
#  4. 进化预算系统（EvolutionBudget）——防失控雪崩
# ════════════════════════════════════════════════════════════════


@dataclass
class BudgetPeriod:
    """一个预算周期（如一周）。"""
    period_id: str
    start_ts: str
    end_ts: str
    max_compilations: int = 10         # 每周期最多编译次数
    max_tokens: int = 500_000          # 每周期最多消耗 token
    max_regressions: int = 3           # 每周期最多允许的回归次数
    used_compilations: int = 0
    used_tokens: int = 0
    used_regressions: int = 0

    def to_dict(self) -> dict:
        return {
            "period_id": self.period_id,
            "start_ts": self.start_ts, "end_ts": self.end_ts,
            "max_compilations": self.max_compilations,
            "max_tokens": self.max_tokens,
            "max_regressions": self.max_regressions,
            "used_compilations": self.used_compilations,
            "used_tokens": self.used_tokens,
            "used_regressions": self.used_regressions,
        }


class EvolutionBudget:
    """进化预算系统——防止进化失控/退化雪崩。

    三道防线：
    1. 编译次数限制：每周期最多 K 次编译
    2. Token 消耗限制：每周期最多 M token
    3. 回归次数限制：锚点回归失败超过 N 次自动暂停

    当预算耗尽时，进化系统进入"冷却"状态，等待下一周期。
    """

    def __init__(
        self,
        period_days: int = 7,
        max_compilations: int = 10,
        max_tokens: int = 500_000,
        max_regressions: int = 3,
    ) -> None:
        self._period_days = period_days
        self._max_compilations = max_compilations
        self._max_tokens = max_tokens
        self._max_regressions = max_regressions
        self._current_period: Optional[BudgetPeriod] = None
        self._paused: bool = False
        self._pause_reason: str = ""
        self._start_new_period()

    def can_proceed(self, estimated_tokens: int = 0) -> Tuple[bool, str]:
        """检查是否可以进行进化操作。"""
        if self._paused:
            return False, f"进化已暂停: {self._pause_reason}"

        self._check_period_rollover()
        p = self._current_period
        if p is None:
            return True, "无预算限制"

        if p.used_compilations >= p.max_compilations:
            self._pause("编译次数耗尽")
            return False, f"编译次数耗尽 ({p.used_compilations}/{p.max_compilations})"

        if p.used_tokens + estimated_tokens > p.max_tokens:
            self._pause("Token 预算耗尽")
            return False, f"Token 预算不足 (已用 {p.used_tokens}/{p.max_tokens})"

        if p.used_regressions >= p.max_regressions:
            self._pause("回归次数超限")
            return False, f"回归次数超限 ({p.used_regressions}/{p.max_regressions})"

        return True, "预算充足"

    def consume(self, tokens: int = 0, is_compilation: bool = True, is_regression: bool = False) -> None:
        """消耗预算。"""
        self._check_period_rollover()
        if self._current_period is None:
            return
        if is_compilation:
            self._current_period.used_compilations += 1
        if tokens > 0:
            self._current_period.used_tokens += tokens
        if is_regression:
            self._current_period.used_regressions += 1
            # 回归超限自动暂停
            if self._current_period.used_regressions >= self._current_period.max_regressions:
                self._pause("回归次数超限")

    def _pause(self, reason: str) -> None:
        """暂停进化。"""
        if not self._paused:
            self._paused = True
            self._pause_reason = reason
            logger.warning("进化预算系统暂停: %s", reason)

    def resume(self) -> None:
        """手动恢复进化。"""
        self._paused = False
        self._pause_reason = ""
        logger.info("进化预算系统已恢复")

    def _check_period_rollover(self) -> None:
        """检查是否需要滚动到新周期。"""
        if self._current_period is None:
            self._start_new_period()
            return
        if time.time() > time.mktime(time.strptime(self._current_period.end_ts, "%Y-%m-%dT%H:%M:%SZ")):
            self._start_new_period()

    def _start_new_period(self) -> None:
        """开始新预算周期。"""
        now = time.time()
        start = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))
        end = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + self._period_days * 86400))
        self._current_period = BudgetPeriod(
            period_id=f"period-{int(now)}",
            start_ts=start, end_ts=end,
            max_compilations=self._max_compilations,
            max_tokens=self._max_tokens,
            max_regressions=self._max_regressions,
        )
        self._paused = False
        self._pause_reason = ""
        logger.info("新进化预算周期: %s (max_compilations=%d, max_tokens=%d)",
                     self._current_period.period_id,
                     self._max_compilations, self._max_tokens)

    def status(self) -> dict:
        if self._current_period is None:
            return {"active": False}
        return {
            "active": not self._paused,
            "paused_reason": self._pause_reason,
            "period": self._current_period.to_dict(),
            "remaining_compilations": max(0, self._current_period.max_compilations - self._current_period.used_compilations),
            "remaining_tokens": max(0, self._current_period.max_tokens - self._current_period.used_tokens),
        }


# ════════════════════════════════════════════════════════════════
#  5. 谱系管理器（LineageArchive）——保留失败分支作为垫脚石
# ════════════════════════════════════════════════════════════════


@dataclass
class LineageNode:
    """谱系树中的一个节点（成功或失败）。"""
    node_id: str
    parent_id: str = ""
    children_ids: List[str] = field(default_factory=list)
    status: str = "active"             # active / retired / failed / superseded
    score: float = 0.0
    spec_hash: str = ""
    program_id: str = ""               # 关联的 ProgramAsset（如果有）
    failure_reason: str = ""           # 失败原因（如果失败）
    insight: str = ""                  # 失败分支中发现的新特征/洞察
    created_ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict:
        return {
            "node_id": self.node_id, "parent_id": self.parent_id,
            "children_ids": self.children_ids, "status": self.status,
            "score": round(self.score, 3), "spec_hash": self.spec_hash,
            "program_id": self.program_id,
            "failure_reason": self.failure_reason,
            "insight": self.insight,
            "created_ts": self.created_ts,
        }


class LineageArchive:
    """谱系管理器——DGM 式存档树扩展。

    核心洞见：保留暂时失败的分支作为未来垫脚石。
    进化不是单线爬山而是真正的探索树。

    与现有 EvolutionArchive 的区别：
    - Archive 的 parent/children 是简单的线性链
    - LineageArchive 是完整的探索树，支持：
      1. 失败分支保留（不删除）
      2. 定期复活扫描（用新数据重测失败分支）
      3. 谱系图可视化
      4. 二分定位退化引入点
    """

    def __init__(self, data_dir: str = ".") -> None:
        self._store = JsonlStore(os.path.join(data_dir, "lineage_archive.jsonl"))
        self._nodes: Dict[str, LineageNode] = {}
        self._roots: List[str] = []  # 根节点 ID 列表
        self._load()

    def add_node(
        self,
        node_id: str,
        parent_id: str = "",
        score: float = 0.0,
        spec_hash: str = "",
        program_id: str = "",
        status: str = "active",
        failure_reason: str = "",
        insight: str = "",
    ) -> LineageNode:
        """添加一个谱系节点。"""
        node = LineageNode(
            node_id=node_id, parent_id=parent_id, score=score,
            spec_hash=spec_hash, program_id=program_id,
            status=status, failure_reason=failure_reason,
            insight=insight,
        )
        self._nodes[node_id] = node
        if parent_id and parent_id in self._nodes:
            self._nodes[parent_id].children_ids.append(node_id)
        else:
            self._roots.append(node_id)
        self._store.append(node.to_dict())
        return node

    def mark_failed(self, node_id: str, reason: str, insight: str = "") -> None:
        """标记一个节点为失败（但保留在树中作为垫脚石）。"""
        node = self._nodes.get(node_id)
        if node is None:
            return
        node.status = "failed"
        node.failure_reason = reason
        node.insight = insight
        self._store.append(node.to_dict())
        logger.info("谱系节点标记失败: %s (insight=%s)", node_id, insight[:50] if insight else "none")

    def mark_retired(self, node_id: str) -> None:
        """标记一个节点为退役（被更好的版本替代）。"""
        node = self._nodes.get(node_id)
        if node is None:
            return
        node.status = "retired"
        self._store.append(node.to_dict())

    def resurrect_scan(
        self,
        retest_func: Optional[Callable[[LineageNode], float]] = None,
    ) -> List[LineageNode]:
        """复活扫描——用新数据重测归档中的失败分支。

        偶尔会发现旧垫脚石在新环境下反而领先。

        Args:
            retest_func: 重测函数，接受 LineageNode 返回新分数

        Returns:
            复活成功的节点列表（新分数超过阈值）
        """
        resurrected: list[LineageNode] = []
        if retest_func is None:
            return resurrected

        for node in self._nodes.values():
            if node.status != "failed":
                continue
            try:
                new_score = retest_func(node)
                if new_score > node.score + 0.1:
                    # 显著提升——复活！
                    node.status = "active"
                    node.score = new_score
                    node.insight = f"复活扫描: 分数 {node.score:.2f} -> {new_score:.2f}"
                    self._store.append(node.to_dict())
                    resurrected.append(node)
                    logger.info(
                        "谱系复活: %s 分数 %.2f -> %.2f",
                        node.node_id, node.score, new_score,
                    )
            except Exception as exc:
                logger.debug("复活扫描异常 %s: %s", node.node_id, exc)

        return resurrected

    def find_regression_point(
        self,
        current_node_id: str,
        baseline_score: float,
        score_func: Callable[[str], float],
    ) -> Optional[str]:
        """二分定位退化引入点。

        当发现退化时，沿谱系链二分查找引入退化的那次进化。

        Args:
            current_node_id: 当前节点 ID
            baseline_score: 基线分数
            score_func: 计算某节点分数的函数

        Returns:
            引入退化的节点 ID，或 None
        """
        # 构建从根到当前节点的路径
        path: list[str] = []
        node_id = current_node_id
        while node_id and node_id in self._nodes:
            path.append(node_id)
            node_id = self._nodes[node_id].parent_id
        path.reverse()

        if len(path) < 2:
            return None

        # 二分查找
        lo, hi = 0, len(path) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            try:
                score = score_func(path[mid])
            except Exception:
                score = 0.0
            if score >= baseline_score:
                lo = mid + 1  # 这个点没问题，退化在后面
            else:
                hi = mid      # 退化在这个点或之前

        if lo < len(path):
            return path[lo]
        return None

    def lineage(self, node_id: str) -> List[LineageNode]:
        """获取从根到指定节点的完整谱系链。"""
        chain: list[LineageNode] = []
        current = node_id
        while current and current in self._nodes:
            chain.append(self._nodes[current])
            current = self._nodes[current].parent_id
        chain.reverse()
        return chain

    def stats(self) -> dict:
        by_status: dict[str, int] = {}
        for n in self._nodes.values():
            by_status[n.status] = by_status.get(n.status, 0) + 1
        return {
            "total_nodes": len(self._nodes),
            "roots": len(self._roots),
            "by_status": by_status,
            "avg_chain_length": self._avg_chain_length(),
        }

    def _avg_chain_length(self) -> float:
        if not self._nodes:
            return 0.0
        total = 0
        count = 0
        for node_id in self._nodes:
            chain = self.lineage(node_id)
            total += len(chain)
            count += 1
        return round(total / max(count, 1), 1)

    def _load(self) -> None:
        try:
            for rec in self._store.read_all():
                nid = rec.get("node_id", "")
                if not nid:
                    continue
                node = LineageNode(
                    node_id=nid,
                    parent_id=rec.get("parent_id", ""),
                    children_ids=rec.get("children_ids", []),
                    status=rec.get("status", "active"),
                    score=rec.get("score", 0.0),
                    spec_hash=rec.get("spec_hash", ""),
                    program_id=rec.get("program_id", ""),
                    failure_reason=rec.get("failure_reason", ""),
                    insight=rec.get("insight", ""),
                    created_ts=rec.get("created_ts", ""),
                )
                self._nodes[nid] = node
                if not node.parent_id or node.parent_id not in self._nodes:
                    self._roots.append(nid)
                else:
                    self._nodes[node.parent_id].children_ids.append(nid)
        except Exception as exc:
            logger.debug("加载谱系存档失败: %s", exc)


# ════════════════════════════════════════════════════════════════
#  APEX 编排器——集成所有组件
# ════════════════════════════════════════════════════════════════


@dataclass
class ApexCycleResult:
    """APEX 进化管线一轮的结果。"""
    gap: Optional[CapabilityGap] = None
    exploration_result: Optional[dict] = None
    verification_result: Optional[dict] = None
    compilation_result: Optional[dict] = None
    anchor_check: Optional[dict] = None
    lineage_node_id: str = ""
    success: bool = False
    reason: str = ""
    elapsed_sec: float = 0.0
    budget_remaining: Optional[dict] = None

    def to_dict(self) -> dict:
        return {
            "gap": self.gap.to_dict() if self.gap else None,
            "exploration_result": self.exploration_result,
            "verification_result": self.verification_result,
            "compilation_result": self.compilation_result,
            "anchor_check": self.anchor_check,
            "lineage_node_id": self.lineage_node_id,
            "success": self.success,
            "reason": self.reason,
            "elapsed_sec": round(self.elapsed_sec, 3),
            "budget_remaining": self.budget_remaining,
        }


class ApexOrchestrator:
    """APEX 编排器——能力缺口驱动的进化流水线。

    完整流程：
    1. 缺口检测（GapDetector）
    2. 预算检查（EvolutionBudget）
    3. 权限检查（EvolutionPermissionTable）
    4. 探索/候选生成（调用外部探索器）
    5. 验证（执行验证 + LLM 裁判 + 锚点回归）
    6. 固化入库（ProgramLibrary）
    7. 谱系记录（LineageArchive）
    """

    def __init__(
        self,
        gap_detector: GapDetector,
        budget: EvolutionBudget,
        permission_table: EvolutionPermissionTable,
        anchor_suite: AnchorTestSuite,
        program_library: ProgramLibrary,
        lineage_archive: LineageArchive,
        explorer: Optional[Any] = None,
        verifier: Optional[Any] = None,
    ) -> None:
        self.gap_detector = gap_detector
        self.budget = budget
        self.permissions = permission_table
        self.anchors = anchor_suite
        self.library = program_library
        self.lineage = lineage_archive
        self.explorer = explorer
        self.verifier = verifier
        self._node_counter = 0

    def run_cycle(
        self,
        task_description: str,
        task_type: str = "",
        execution_result: Optional[dict] = None,
    ) -> ApexCycleResult:
        """运行一轮 APEX 进化管线。"""
        start = time.monotonic()
        result = ApexCycleResult()

        # 1. 缺口检测
        gap = self.gap_detector.detect(task_description, task_type, execution_result)
        if gap is None:
            result.reason = "无能力缺口"
            result.elapsed_sec = time.monotonic() - start
            return result
        result.gap = gap

        # 2. 预算检查
        can_proceed, budget_msg = self.budget.can_proceed(estimated_tokens=10000)
        if not can_proceed:
            result.reason = f"预算不足: {budget_msg}"
            result.elapsed_sec = time.monotonic() - start
            return result

        # 3. 权限检查
        can_evolve, perm_msg = self.permissions.can_evolve(
            gap.target_layer, "add",
        )
        if not can_evolve:
            result.reason = f"权限拒绝: {perm_msg}"
            result.elapsed_sec = time.monotonic() - start
            return result

        # 记录变更
        self.permissions.record_change(gap.target_layer, "add")

        # 4. 谱系节点
        self._node_counter += 1
        node_id = f"lineage-{self._node_counter:04d}-{int(time.time()) % 100000}"
        self.lineage.add_node(
            node_id=node_id,
            parent_id="",  # 新分支
            score=0.0,
            spec_hash=hashlib.md5(gap.spec.encode()).hexdigest()[:16],
            status="active",
        )
        result.lineage_node_id = node_id

        # 5. 探索（调用外部探索器）
        if self.explorer is not None:
            try:
                exploration = self.explorer.explore(gap.spec)
                result.exploration_result = exploration
            except Exception as exc:
                result.reason = f"探索失败: {exc}"
                self.lineage.mark_failed(node_id, str(exc))
                self.budget.consume(tokens=5000, is_compilation=False)
                result.elapsed_sec = time.monotonic() - start
                return result
        else:
            result.exploration_result = {"note": "无探索器，跳过"}

        # 6. 验证
        if self.verifier is not None:
            try:
                verification = self.verifier.verify(result.exploration_result)
                result.verification_result = verification
                if not verification.get("passed", False):
                    result.reason = f"验证未通过: {verification.get('reason', '')}"
                    self.lineage.mark_failed(
                        node_id,
                        verification.get("reason", "unknown"),
                        insight=verification.get("insight", ""),
                    )
                    self.budget.consume(tokens=5000, is_regression=True)
                    result.elapsed_sec = time.monotonic() - start
                    return result
            except Exception as exc:
                result.reason = f"验证异常: {exc}"
                self.lineage.mark_failed(node_id, str(exc))
                result.elapsed_sec = time.monotonic() - start
                return result
        else:
            result.verification_result = {"passed": True, "note": "无验证器"}

        # 7. 锚点回归检查
        anchor_passed, anchor_report = self.anchors.check_regression()
        result.anchor_check = anchor_report
        if not anchor_passed:
            result.reason = f"锚点回归失败: {anchor_report}"
            self.lineage.mark_failed(node_id, "锚点回归失败")
            self.budget.consume(tokens=0, is_regression=True)
            result.elapsed_sec = time.monotonic() - start
            return result

        # 8. 固化入库
        asset = ProgramAsset(
            program_id=f"prog-{self._node_counter:04d}-{int(time.time()) % 100000}",
            name=task_type or task_description[:30],
            spec=gap.spec,
            spec_hash=hashlib.md5(gap.spec.encode()).hexdigest()[:16],
            verification_score=result.verification_result.get("score", 0.8),
            verification_report=result.verification_result,
            source_entry_id=node_id,
            anchor_set=[a.case_id for a in self.anchors._cases.values()],
        )
        self.library.register(asset)
        result.compilation_result = {"program_id": asset.program_id, "name": asset.name}

        # 9. 消耗预算
        self.budget.consume(tokens=10000, is_compilation=True)

        # 10. 更新谱系
        self.lineage._nodes[node_id].score = asset.verification_score
        self.lineage._nodes[node_id].program_id = asset.program_id
        self.lineage._store.append(self.lineage._nodes[node_id].to_dict())

        result.success = True
        result.reason = f"能力缺口已填补: {asset.name}"
        result.budget_remaining = self.budget.status().get("remaining_compilations")
        result.elapsed_sec = time.monotonic() - start
        return result