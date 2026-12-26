# -*- coding: utf-8 -*-
"""进化状态存储器（EvolutionStateStore）。

记录 RSI 进化循环中所有已执行的进化动作，并把这些动作的效果
"注入"回系统的观测数据中，实现真正的递归自进化：

    Round 1: 发现 search_documents 超时 → 添加 retry_rule(max_retries=3)
    Round 2: 同样的 search_documents 超时 → 观测为"已有 retry_rule 但仍失败"
             → LLM 反思升级为"retry 策略本身不够，需要 circuit breaker"
    Round 3: circuit breaker 已添加但仍有失败 → 观测为"已有 cb 但仍有失败"
             → LLM 反思升级为"需要 fallback 到本地缓存"

这样每一轮的进化都基于上一轮进化后的"系统状态 + 新运行数据"，
形成真正的递归改进链，而非简单的线性叠加。

核心组件：
1. ``EvolutionStateStore`` — 持久化所有进化动作的状态
2. ``annotate_observations`` — 把进化状态注入观测数据
3. ``EvolutionEffectivenessTracker`` — 跟踪每个进化动作的有效性
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .store import JsonlStore, utc_now_iso

logger = logging.getLogger("yzt.engine.evo_state")

# 多工具 target 的分隔符：RLM 常把一次进化写成 "search_documents、fetch_webpage"，
# 而真实反馈里 tool_name 永远是单个工具名。全等匹配会让这类 target 永远收不到任何信号。
_TARGET_SPLIT_RE = re.compile(r"[,，、;；/|]|以及|及|和|与|\s+")
# 英文标识符 token（可带 . / : 连段，如 pipeline_stage:prd）——
# 用于把「工具名+中文后缀 / 路径 / 括号」的 target 归一成裸工具名。
_TARGET_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:[.:][A-Za-z_][A-Za-z0-9_]*)*")

# failure_types 最多保留最近 N 种类型化失败信号
_MAX_FAILURE_TYPES = 5


def split_target_terms(target: object) -> set:
    """把一个 target 拆成可匹配的原子工具名集合。

    恒包含归一化后的**完整原文**，因此是旧「全等匹配」语义的超集：
    旧行为不会丢，只是额外获得多工具 target 的归因能力。

    Examples:
        >>> sorted(split_target_terms("search_documents、fetch_webpage"))
        ['fetch_webpage', 'search_documents', 'search_documents、fetch_webpage']
        >>> "search_documents" in split_target_terms("search_documents模块")
        True
    """
    raw = str(target or "").strip()
    if not raw:
        return set()
    terms = {raw}
    for part in _TARGET_SPLIT_RE.split(raw):
        part = part.strip()
        if part and len(part) > 1:
            terms.add(part)
    # 2026-12-23：命名变体也要归一（只加不改，超集语义不丢）。
    # 真实生产 target（evolution_state.jsonl）大量是「工具名 + 中文后缀 /
    # 路径 / 括号」形态：'search_documents模块'、'tools/search_documents.py'、
    # '后端服务层 / 网络层（search_documents、fetch_webpage）'。只按分隔符
    # 拆（上一版口径）后得到 'search_documents模块' / 'search_documents.py' /
    # '网络层（search_documents' 之类 term，与真实反馈里的 tool_name
    # "search_documents" 永不交集 → 实测 5 个失败工具名对 3342 条 active
    # 动作的归因命中为 0（归因通道死）。补提英文标识符 token 后命中 27 条，
    # 再补 snake_case 相邻二元组（skill_search_documents_... → search_documents）
    # 到 32 条。
    for tok in _TARGET_IDENT_RE.findall(raw):
        if len(tok) > 1:
            terms.add(tok)
        # 文件名带扩展名（tools/fetch_webpage.py → 先匹配成 fetch_webpage.py）
        # → 再补拆点分段，拿到裸工具名 fetch_webpage。
        if "." in tok:
            for piece in tok.split("."):
                if len(piece) > 1:
                    terms.add(piece)
        # snake_case / 冒号连段的相邻二元组：
        #   'fetch_webpage_fallback_strategy' → fetch_webpage
        #   'tool:search_documents' → search_documents
        _parts = [p for p in re.split(r"[_:.]", tok) if p]
        for _i in range(len(_parts) - 1):
            _pair = _parts[_i] + "_" + _parts[_i + 1]
            if len(_pair) > 1:
                terms.add(_pair)
    return terms


@dataclass
class AppliedEvolution:
    """一条已应用的进化动作。"""
    action_id: str                # 唯一 ID
    action_type: str              # update_config / create_skill / add_retry_rule / update_prompt
    target: str                   # 目标工具/模块
    params: dict[str, Any]        # 动作参数
    reason: str = ""              # 执行原因
    applied_round: int = 0        # 在哪轮 RSI 中应用
    applied_ts: str = field(default_factory=utc_now_iso)
    # 效果跟踪
    times_triggered: int = 0      # 被触发/匹配了多少次
    times_effective: int = 0      # 其中成功解决了几次
    last_triggered: str = ""     # 最后一次触发时间
    effectiveness_score: float = 0.0  # 有效性分数 0.0-1.0
    status: str = "active"        # active / degraded / superseded / ineffective
    # ── 归因防重复 / 类型化失败信号 ──
    last_credited_round: int = -1     # 最后一次被计入效果的轮次（防止同轮重复计数）
    last_credited_channel: str = ""   # 最后一次计入所依据的证据通道
    failure_types: list = field(default_factory=list)  # 观测到的失败类型（typed failure signal）
    ineffective_since_round: int = 0  # 被标记为 ineffective 的轮次（用于过期再验证，0=未知）

    def to_dict(self) -> dict[str, Any]:

        """to_dict。"""
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "target": self.target,
            "params": self.params,
            "reason": self.reason,
            "applied_round": self.applied_round,
            "applied_ts": self.applied_ts,
            "times_triggered": self.times_triggered,
            "times_effective": self.times_effective,
            "last_triggered": self.last_triggered,
            "effectiveness_score": self.effectiveness_score,
            "status": self.status,
            "last_credited_round": self.last_credited_round,
            "last_credited_channel": self.last_credited_channel,
            "failure_types": list(self.failure_types or []),
            "ineffective_since_round": self.ineffective_since_round,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "AppliedEvolution":
        """from_dict。"""
        logger.debug("from_dict() called")
        return cls(
            action_id=d.get("action_id", ""),
            action_type=d.get("action_type", ""),
            target=d.get("target", ""),
            params=d.get("params", {}),
            reason=d.get("reason", ""),
            applied_round=d.get("applied_round", 0),
            applied_ts=d.get("applied_ts", ""),
            times_triggered=d.get("times_triggered", 0),
            times_effective=d.get("times_effective", 0),
            last_triggered=d.get("last_triggered", ""),
            effectiveness_score=d.get("effectiveness_score", 0.0),
            status=d.get("status", "active"),
            last_credited_round=d.get("last_credited_round", -1),
            last_credited_channel=d.get("last_credited_channel", ""),
            failure_types=list(d.get("failure_types") or []),
            ineffective_since_round=d.get("ineffective_since_round", 0),
        )


class EvolutionStateStore:
    """持久化所有已应用的进化动作，跟踪其有效性。

    与 EvolutionExecutor 配合使用：
    - EvolutionExecutor 执行动作后，调用 ``record_applied`` 记录
    - RSI 循环的 ``_observe`` 阶段调用 ``annotate_observations`` 注入进化状态
    - 每轮结束后调用 ``update_effectiveness`` 更新效果跟踪
    """

    def __init__(self, data_dir: str) -> None:
        self._store = JsonlStore(os.path.join(data_dir, "evolution_state.jsonl"))
        self._cooldown_file = os.path.join(data_dir, "cooldowns.json")
        self._applied: list[AppliedEvolution] = []
        self._cooldowns: dict[str, float] = {}
        self._load()
        self._load_cooldowns()

    def _load(self) -> None:
        """从磁盘加载所有已应用的进化动作。

        去重策略：append-only 模式下，同一 action_id 可能有多条记录
        （每次 trigger / dedup 都追加一行快照）。加载时按 action_id 去重，
        只保留每个 action_id 的**最后一条**记录（即最新状态）。
        """
        self._load_errors: List[Dict[str, Any]] = []
        raw_records: list[AppliedEvolution] = []
        for index, item in enumerate(self._store.all()):
            try:
                if not isinstance(item, dict):
                    self._load_errors.append({
                        "index": index,
                        "error_type": "InvalidFormat",
                        "message": f"Item at index {index} is not a dict, got {type(item).__name__}",
                        "item": str(item),
                    })
                    logger.warning(
                        f"[EvolutionStateStore] Invalid item at index {index}: "
                        f"expected dict, got {type(item).__name__}"
                    )
                    continue

                parsed = AppliedEvolution.from_dict(item)
                raw_records.append(parsed)
            except Exception as e:
                error_info = {
                    "index": index,
                    "error_type": type(e).__name__,
                    "message": str(e),
                    "item": dict(item) if isinstance(item, dict) else str(item),
                }
                self._load_errors.append(error_info)
                logger.exception(
                    f"[EvolutionStateStore] Failed to parse item at index {index}: {e}"
                )

        # ---- 按 action_id 去重：只保留每个 action_id 的最后一条（最新状态） ----
        seen: dict[str, int] = {}  # action_id -> index in raw_records
        for idx, rec in enumerate(raw_records):
            seen[rec.action_id] = idx  # 后出现的覆盖先出现的 → 保留最新
        if len(seen) < len(raw_records):
            dedup_count = len(raw_records) - len(seen)
            logger.info(
                "[EvolutionStateStore] 加载去重: %d 条原始记录 → %d 条唯一 (跳过 %d 条过期快照)",
                len(raw_records), len(seen), dedup_count,
            )
        # 按 seen 中的索引顺序构建去重后的列表
        self._applied = [raw_records[seen[aid]] for aid in seen]

        # ---- 自动截断护栏 ----
        # 阀值检查：如果去重后仍超过上限，仅保留 active 条目并压缩回磁盘。
        _MAX_LOADED_RECORDS = 5000
        if len(self._applied) > _MAX_LOADED_RECORDS:
            before = len(self._applied)
            self._applied = [e for e in self._applied if e.status == "active"]
            after = len(self._applied)
            logger.warning(
                "[EvolutionStateStore] 自动截断: %d 条 → %d 条 (仅保留 active)",
                before, after,
            )
            self._compact_to_disk()

    @staticmethod
    def _fingerprint(action_type: str, target: str, params: dict[str, Any]) -> str:
        """对 (action_type, target, params) 计算规范化指纹。

        键排序后 JSON 序列化再哈希 → 语义上相同的动作得到同一指纹，
        用于在入库前去重（自检诊断的 add_retry_rule x224666 重复进化根源）。
        """
        import hashlib
        def _norm(v: Any) -> Any:
            if isinstance(v, dict):
                return {str(k): _norm(vv) for k, vv in sorted(v.items())}
            if isinstance(v, (list, tuple)):
                return [_norm(x) for x in v]
            return v
        canonical = json.dumps(
            {"t": action_type, "g": target, "p": _norm(params or {})},
            ensure_ascii=False, sort_keys=True,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def record_applied(
        self,
        action_type: str,
        target: str,
        params: dict[str, Any],
        reason: str = "",
        applied_round: int = 0,
    ) -> str:
        """记录一条已应用的进化动作。返回 action_id。

        指纹去重：对同一 (type, target, params) 的组合，不重复追加新的
        ``AppliedEvolution``，而是在已存在的 active 条目上累计
        ``times_triggered``/``last_triggered``，并设置目标冷却期供进化循环查询。
        """
        existing = self._find_active_duplicate(action_type, target, params)
        if existing is not None:
            existing.times_triggered += 1
            existing.last_triggered = utc_now_iso()
            self._update_persisted(existing)
            self.set_cooldown(target, 300.0)
            logger.info(
                "进化动作去重(dedup): %s -> %s 累计触发 %d (round=%d, id=%s)",
                action_type, target, existing.times_triggered, applied_round, existing.action_id,
            )
            return existing.action_id
        action_id = f"evo_{int(time.time() * 1000)}_{len(self._applied)}"
        evo = AppliedEvolution(
            action_id=action_id,
            action_type=action_type,
            target=target,
            params=params,
            reason=reason,
            applied_round=applied_round,
        )
        self._applied.append(evo)
        self._store.append(evo.to_dict())
        logger.info(
            "进化动作已记录: %s -> %s (round=%d, id=%s)",
            action_type, target, applied_round, action_id,
        )
        return action_id

    def get_by_target(self, target: str) -> list[AppliedEvolution]:
        """获取某个工具/模块的所有活跃进化动作。

        匹配口径是**原子工具名交集**而非字符串全等：``target`` 与动作记录的
        target 各自拆成集合后取交集。这样 "search_documents、fetch_webpage"
        这种多工具 target 也能被单工具反馈命中（真实数据里占 34.8%）。
        """
        probe = {t.casefold() for t in split_target_terms(target) if t}
        if not probe:
            return []
        return [
            e for e in self._applied
            if e.status == "active"
            and {t.casefold() for t in split_target_terms(e.target) if t} & probe
        ]

    def get_by_type(self, action_type: str) -> list[AppliedEvolution]:
        """获取某种类型的所有活跃进化动作。"""
        return [
            e for e in self._applied
            if e.action_type == action_type and e.status == "active"
        ]

    def all_active(self) -> list[AppliedEvolution]:
        """获取所有活跃的进化动作。"""
        return [e for e in self._applied if e.status == "active"]

    def all(self) -> list[AppliedEvolution]:
        """获取所有进化动作（含非活跃）。"""
        return list(self._applied)

    def ineffective_targets(self) -> set[tuple[str, str]]:
        """获取所有被标记为 ineffective 的 (action_type, target) 集合。

        用于提议阶段去重：避免反复提出已被证明无效的同类动作。
        """
        return {
            (e.action_type, e.target)
            for e in self._applied
            if e.status == "ineffective"
        }

    def trigger(
        self,
        action_id: str,
        effective: bool,
        round_no: "Optional[int]" = None,
        channel: str = "",
        failure_type: str = "",
    ) -> bool:
        """记录一次进化动作被触发及其效果，返回是否真的产生了新的信用记账。

        Args:
            action_id: 动作 ID
            effective: 这次触发是否成功解决了问题
            round_no: 本轮轮次。给定后，同一轮同一证据通道只计一次，
                防止无上限重复计数（实测单动作曾累积到 925151 次）。
            channel: 证据通道标识（如 ``error_ledger``/``recovered``/``adopted_proposal``）
            failure_type: 类型化失败信号（TRIAGE 式 typed failure signal）

        Returns:
            True 表示这条记录的状态被真实更新；False 表示被去重跳过/已失效/不存在。
        """
        for evo in self._applied:
            if evo.action_id == action_id:
                # 已标记为 ineffective 的动作跳过重复触发，避免无意义计数和日志刷屏
                if evo.status == "ineffective":
                    return False
                # 同一轮 + 同一证据通道只计一次：计数器不再是"调用次数"的代理
                if (
                    round_no is not None
                    and evo.last_credited_round == round_no
                    and evo.last_credited_channel == channel
                ):
                    return False
                evo.times_triggered += 1
                if effective:
                    evo.times_effective += 1
                evo.last_triggered = utc_now_iso()
                if failure_type:
                    if not isinstance(evo.failure_types, list):
                        evo.failure_types = []
                    if failure_type not in evo.failure_types:
                        evo.failure_types.append(failure_type)
                        del evo.failure_types[:-_MAX_FAILURE_TYPES]
                if round_no is not None:
                    evo.last_credited_round = round_no
                    evo.last_credited_channel = channel
                evo.effectiveness_score = (
                    evo.times_effective / evo.times_triggered
                    if evo.times_triggered > 0 else 0.0
                )
                # 如果触发 5 次以上且有效率低于 20%，标记为 ineffective
                if evo.times_triggered >= 5 and evo.effectiveness_score < 0.2:
                    evo.status = "ineffective"
                    evo.ineffective_since_round = round_no if round_no is not None else 0
                    # 日志去重：同 (action_type, target) 已有 ineffective 条目时
                    # 降级 debug，避免同一秒内几十条相同 WARNING 刷屏
                    # （实测 N 个同类型 action_id 各自触达阈值、各自打 WARNING）
                    _pair_already_ineffective = any(
                        other is not evo
                        and other.status == "ineffective"
                        and other.action_type == evo.action_type
                        and other.target == evo.target
                        for other in self._applied
                    )
                    if _pair_already_ineffective:
                        logger.debug(
                            "进化动作 %s -> %s 再次标记为无效 (成功率=%.1f%%, 同组合已有无效记录)",
                            evo.action_type, evo.target,
                            evo.effectiveness_score * 100,
                        )
                    else:
                        logger.warning(
                            "进化动作 %s -> %s 标记为无效 (成功率=%.1f%%)",
                            evo.action_type, evo.target,
                            evo.effectiveness_score * 100,
                        )
                self._update_persisted(evo)
                return True
        # 找不到该 action_id（已被清理/来自别的实例）→ 未产生任何记账
        return False

    def expire_stale_ineffective(
        self, current_round: int, max_age_rounds: int = 150
    ) -> int:
        """把过期的 ineffective 条目重新激活，给它们一次再验证机会。

        设计动机（防 starvation 复发）：ineffective 条目由 ``_ineffective_pairs_blocking``
        硬阻断对应动作的再次执行。若这些条目是在「进化链路缺陷期」（健康门回滚所有
        ``.py`` 改动）产生的假阴性，会被**永久**禁锢核心模块的改进——这正是 2026-10-08
        实测踩到的因果倒置（62 条假阴性使守护 11 轮 0 采纳）。

        本方法保证无效标记**不会永久生效**：条目在 ``ineffective_since_round`` 之后超过
        ``max_age_rounds`` 轮未被再确认（ineffective 条目本身会被 trigger 跳过，不可能被
        再确认），即翻回 active，允许再次提出/执行以重新评估。真正的无效动作会在再次失败
        时被重新标记（并刷新 ineffective_since_round），假阴性则借此脱困。

        ``ineffective_since_round == 0``（未知轮次，例如本字段引入前的存量数据）不做自动过期，
        以保证保守——存量数据应经人工/显式 ``reset_effectiveness`` 处理。

        Returns:
            本次重新激活的条目数量。
        """
        if max_age_rounds <= 0:
            return 0
        reactivated = 0
        for evo in self._applied:
            if evo.status != "ineffective":
                continue
            if evo.ineffective_since_round <= 0:
                continue
            if current_round - evo.ineffective_since_round > max_age_rounds:
                evo.status = "active"
                logger.info(
                    "过期再验证: 无效动作 %s -> %s 重新激活 (自 round %d 起 %d 轮未再确认)",
                    evo.action_type, evo.target,
                    evo.ineffective_since_round,
                    current_round - evo.ineffective_since_round,
                )
                self._update_persisted(evo)
                reactivated += 1
        if reactivated:
            logger.warning(
                "[防 starvation] %d 条过期无效动作已重新激活，等待再验证", reactivated,
            )
        return reactivated

    def _update_persisted(self, evo: AppliedEvolution) -> None:
        """更新一条记录的持久化（追加最新状态快照）。

        采用 append-only 模式：每次 trigger / dedup 都追加一行最新状态快照。
        这避免了 overwrite 在 Windows 上的文件锁问题（WinError 5 拒绝访问）。

        去重策略：``_load`` 加载时自动去重，只保留每个 action_id 的最新记录；
        配合自动截断护栏（``_MAX_LOADED_RECORDS``）防止文件失控增长。
        """
        self._store.append(evo.to_dict())

    def _compact_to_disk(self) -> None:
        """将当前内存状态压缩写回磁盘（仅保留每个动作的最新状态）。

        使用 overwrite 原子替换，将 append-only 积累的重复快照压缩为
        每个 action_id 仅一条最新记录。在 _load 截断护栏触发时调用。
        """
        try:
            self._store.overwrite([e.to_dict() for e in self._applied])
            logger.info(
                "[EvolutionStateStore] 压缩写回: %d 条记录", len(self._applied),
            )
        except Exception as exc:
            logger.warning("[EvolutionStateStore] 压缩写回失败: %s", exc)

    def annotate_observations(
        self,
        observations: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """把进化状态注入观测数据。

        对每条 observation，附加：
        - ``applied_evolutions``: 针对同一 target 的所有活跃进化动作
        - ``evolution_context``: 简要描述已有什么进化、效果如何

        这让 LLM 在反思维段能看到"已经尝试了什么、效果如何"，
        从而生成更深层的根因分析和更精准的修复方案。
        """
        annotated = []
        for obs in observations:
            obs_tool = obs.get("tool", "") or obs.get("target", "")
            if not obs_tool:
                annotated.append(obs)
                continue

            related = self.get_by_target(obs_tool)
            if related:
                evo_summary = []
                for evo in related:
                    evo_summary.append({
                        "action": evo.action_type,
                        "params": evo.params,
                        "times_triggered": evo.times_triggered,
                        "effectiveness": round(evo.effectiveness_score, 2),
                        "status": evo.status,
                        "applied_round": evo.applied_round,
                    })
                obs["applied_evolutions"] = evo_summary
                obs["evolution_context"] = (
                    f"已有 {len(related)} 个进化动作针对此工具: "
                    f"{', '.join(e.action_type for e in related)}"
                )
            else:
                obs["applied_evolutions"] = []
                obs["evolution_context"] = "无先前进化动作"

            annotated.append(obs)
        return annotated

    def update_effectiveness(
        self,
        feedback_data: list[dict[str, Any]],
        round_no: "Optional[int]" = None,
    ) -> dict[str, Any]:
        """根据本轮 feedback 数据更新进化动作的有效性跟踪。

        对每条 feedback（工具成功/失败），检查是否有对应的进化动作：
        - 如果工具有 retry_rule 且成功 → 触发 effective=True
        - 如果工具有 retry_rule 且失败 → 触发 effective=False

        铁律：``success=True`` 的条目必须携带 ``evidence``（真实证据来源），
        否则一律丢弃并计入 ``rejected_no_evidence``——"本轮没看到失败"
        不是"进化生效"的证据（absence of evidence ≠ evidence of success）。

        Args:
            feedback_data: 每条形如 ``{"tool_name","success","evidence","failure_type"}``
            round_no: 当前轮次，用于同轮去重

        Returns:
            摘要统计
        """
        updated = 0
        positive_count = 0
        negative_count = 0
        no_match_count = 0
        rejected_no_evidence = 0
        skipped = 0
        for fb in feedback_data:
            tool = fb.get("tool_name", "") or fb.get("tool", "")
            success = bool(fb.get("success", False))
            evidence = str(fb.get("evidence", "") or "")
            failure_type = str(fb.get("failure_type", "") or "")
            if not tool:
                continue
            # 无证据来源的信号一律不计入 —— 杜绝凭空正/负信号
            if not evidence:
                rejected_no_evidence += 1
                continue

            # 找到该工具的所有活跃进化动作
            related = self.get_by_target(tool)
            if not related:
                no_match_count += 1
                continue

            # 防止负反馈放大：同一target的多个evo_action，
            # 只触发最近被触发过的那个（last_triggered非空且最新），
            # 避免一条feedback触发N个action导致负信号N倍放大。
            channel = evidence
            if len(related) > 1:
                # 归因对称 + 信用稀释防护：一条信号只给「最近应用的那一条动作」记账。
                # 旧实现负信号走这条窄口径、正信号却给所有匹配动作发全额信用，
                # 实测一次工具恢复会给同一 target 的 66 条历史动作同时 +1
                # （真实数据：round4 恢复 + 66 正信号 —— 信用被稀释到失去判别力）。
                anchor = max(related, key=lambda e: (e.applied_round, e.applied_ts))
                credited = self.trigger(
                    anchor.action_id, success, round_no=round_no,
                    channel=channel, failure_type=failure_type,
                )
                if credited:
                    updated += 1
                    if success:
                        positive_count += 1
                    else:
                        negative_count += 1
            else:
                # 唯一匹配：该单条动作即记账对象（此处 len(related)==1）
                credited = False
                for evo in related:
                    if self.trigger(
                        evo.action_id, success, round_no=round_no,
                        channel=channel, failure_type=failure_type,
                    ):
                        credited = True
                        updated += 1
                        if success:
                            positive_count += 1
                        else:
                            negative_count += 1
            if not credited:
                skipped += 1

        if updated > 0:
            logger.info(
                "进化有效性更新: %d 条反馈匹配(updated=%d, positive=%d, negative=%d, no_match=%d)",
                len(feedback_data), updated, positive_count, negative_count, no_match_count,
            )

        return {
            "total_evolutions": len(self._applied),
            "active": len(self.all_active()),
            "ineffective": len([e for e in self._applied if e.status == "ineffective"]),
            "updated_this_round": updated,
            "positive_count": positive_count,
            "negative_count": negative_count,
            "no_match_count": no_match_count,
            "rejected_no_evidence": rejected_no_evidence,
            "skipped_duplicate_or_dead": skipped,
        }

    def summary(self) -> dict[str, Any]:
        """进化状态摘要。"""
        active = self.all_active()
        by_type: dict[str, int] = {}
        by_target: dict[str, int] = {}
        total_triggered = 0
        total_effective = 0

        for evo in self._applied:
            by_type[evo.action_type] = by_type.get(evo.action_type, 0) + 1
            by_target[evo.target] = by_target.get(evo.target, 0) + 1
            total_triggered += evo.times_triggered
            total_effective += evo.times_effective

        return {
            "total_evolutions": len(self._applied),
            "active": len(active),
            "ineffective": len([e for e in self._applied if e.status == "ineffective"]),
            "by_type": by_type,
            "by_target": by_target,
            "total_triggered": total_triggered,
            "total_effective": total_effective,
            "overall_effectiveness": (
                round(total_effective / total_triggered, 2)
                if total_triggered > 0 else 0.0
            ),
        }

    def reset_effectiveness(self, keep_active: bool = True) -> dict[str, Any]:
        """重置进化有效性数据。

        清除所有被污染的历史数据，让有效性跟踪从零开始。
        可选择保留 active 状态的条目（仅重置计数器）或完全清空。

        Args:
            keep_active: 如果True，保留active条目但重置times_triggered/times_effective/effectiveness_score；
                         如果False，完全清空所有条目。

        Returns:
            重置前后的统计摘要。
        """
        before = self.summary()
        if keep_active:
            # 保留active条目，重置计数器；删除ineffective条目
            reset_count = 0
            removed_count = 0
            new_applied = []
            for evo in self._applied:
                if evo.status == "ineffective":
                    removed_count += 1
                    continue
                # 重置计数器
                evo.times_triggered = 0
                evo.times_effective = 0
                evo.effectiveness_score = 0.0
                evo.status = "active"
                reset_count += 1
                new_applied.append(evo)
            self._applied = new_applied
            # 重建持久化存储
            self._store.overwrite([evo.to_dict() for evo in self._applied])
            logger.info(
                "进化有效性重置: 保留%d条(重置计数器), 删除%d条(ineffective)",
                reset_count, removed_count,
            )
        else:
            # 完全清空
            total = len(self._applied)
            self._applied = []
            self._store.overwrite([])
            logger.info("进化有效性完全清空: 删除%d条", total)

        after = self.summary()
        return {"before": before, "after": after}

    @classmethod
    def from_dict(cls, data: dict) -> tuple[bool, "EvolutionStateStore | str"]:
        """从字典创建 EvolutionStateStore 实例，带输入预校验与容错解析。

        对缺失字段使用默认值替代，校验字段格式，解析失败时返回结构化错误信息
        而非直接抛出异常，同时记录异常日志以便后续排查。

        Args:
            data: 包含配置信息的字典，至少可包含 "data_dir" 字段。

        Returns:
            (True, instance) 表示成功；(False, error_message) 表示失败。
        """
        if not isinstance(data, dict):
            error_msg = f"输入数据必须为 dict 类型，实际类型为: {type(data).__name__}"
            logger.error(error_msg)
            return False, error_msg

        # 校验并提取 data_dir，缺失时使用默认值
        data_dir = data.get("data_dir", "")
        if data_dir is None:
            data_dir = ""
            logger.warning("'data_dir' 字段为 None，已使用默认空字符串替代")

        if not isinstance(data_dir, str):
            error_msg = (
                f"'data_dir' 字段必须为 str 类型，"
                f"实际类型为: {type(data_dir).__name__}，值: {data_dir!r}"
            )
            logger.error(error_msg)
            return False, error_msg

        try:
            instance = cls(data_dir)
            return True, instance
        except Exception as e:
            error_msg = f"从字典创建 EvolutionStateStore 失败: {e}"
            logger.error(error_msg, exc_info=True)
            return False, error_msg

    def _validate_input(self, data: dict) -> tuple[dict, list[str]]:
        """校验输入数据格式，对缺失或非法字段使用默认值替代，返回结构化错误信息。

        Args:
            data: 待校验的原始输入字典。

        Returns:
            二元组 (validated_data, errors)，validated_data 为校验/填充后的字典，
            errors 为描述所有校验问题的字符串列表（为空表示无异常）。
        """
        if not isinstance(data, dict):
            msg = f"Input validation failed: expected dict, got {type(data).__name__}"
            logger.error(msg)
            return {}, [msg]

        errors: list[str] = []
        validated: dict = {}

        field_specs = {
            "target": {"type": str, "default": "", "required": True},
            "type": {"type": str, "default": "", "required": True},
            "effectiveness": {"type": (int, float), "default": 0.0, "required": False},
            "status": {"type": str, "default": "pending", "required": False},
            "observations": {"type": list, "default": [], "required": False},
        }

        for field, spec in field_specs.items():
            if field not in data or data[field] is None:
                if spec["required"]:
                    err_msg = f"Missing required field: '{field}', using default: '{spec['default']}'"
                    errors.append(err_msg)
                    logger.warning(err_msg)
                validated[field] = spec["default"]
            else:
                value = data[field]
                if not isinstance(value, spec["type"]):
                    err_msg = (
                        f"Field '{field}' type mismatch: expected {spec['type']}, "
                        f"got {type(value).__name__}, using default: {spec['default']}"
                    )
                    errors.append(err_msg)
                    logger.warning(err_msg)
                    validated[field] = spec["default"]
                else:
                    validated[field] = value

        # 额外校验：target 和 type 不能同时为空（仅作业务规则示例）
        if not validated.get("target") and not validated.get("type"):
            err_msg = "Both 'target' and 'type' are empty after validation"
            errors.append(err_msg)
            logger.warning(err_msg)

        return validated, errors

    def record_action_success_rate(
        self,
        action_type: str,
        success: bool,
        score: float | None = None,
        timestamp: float | None = None,
        window_size: int = 50,
    ) -> dict:
        """Record action success/failure for rate tracking and return current statistics.

        Maintains a rolling window of recent N success/failure records per action type
        and a historical score sequence for stagnation detection.

        Args:
            action_type: Category/type of the action being tracked.
            success: Whether the action iteration succeeded.
            score: Optional evaluation score for stagnation detection.
            timestamp: Optional timestamp; defaults to current time.
            window_size: Number of recent records to retain per action type.

        Returns:
            dict with success/failure counts, success rate, recent records,
            score history, and stagnation flag.
        """
        if timestamp is None:
            timestamp = time.time()

        if not hasattr(self, "_action_success_records"):
            self._action_success_records: dict[str, dict] = {}
        if not hasattr(self, "_score_sequences"):
            self._score_sequences: dict[str, list[float]] = {}

        record = self._action_success_records.setdefault(
            action_type,
            {"success_count": 0, "failure_count": 0, "recent": []},
        )

        if success:
            record["success_count"] += 1
        else:
            record["failure_count"] += 1

        record["recent"].append({"timestamp": timestamp, "success": success})
        if len(record["recent"]) > window_size:
            record["recent"] = record["recent"][-window_size:]

        if score is not None:
            self._score_sequences.setdefault(action_type, []).append(score)

        total = record["success_count"] + record["failure_count"]
        rate = record["success_count"] / total if total > 0 else 0.0
        scores = list(self._score_sequences.get(action_type, []))

        is_stagnant = False
        if len(scores) >= window_size:
            recent_scores = scores[-window_size:]
            is_stagnant = max(recent_scores) - min(recent_scores) < 1e-6

        return {
            "action_type": action_type,
            "success_count": record["success_count"],
            "failure_count": record["failure_count"],
            "total_attempts": total,
            "success_rate": rate,
            "recent_records": record["recent"],
            "score_history": scores,
            "is_stagnant": is_stagnant,
        }

    def record_score_history(self, action_type: str, success: bool, timestamp: float, score: float, max_recent: int = 20) -> None:
        """按动作类别记录最近N次迭代的成功/失败与时间戳，并维护历史评分序列用于停滞检测。

        Args:
            action_type: 动作类别名称
            success: 本次迭代是否成功
            timestamp: 时间戳
            score: 当前评分值
            max_recent: 保留的最近迭代次数窗口，默认20
        """
        if not hasattr(self, "_score_history"):
            self._score_history: dict[str, dict] = {"recent": {}, "scores": {}}

        if action_type not in self._score_history["recent"]:
            self._score_history["recent"][action_type] = []
            self._score_history["scores"][action_type] = []

        # 记录最近N次成功/失败与时间戳
        self._score_history["recent"][action_type].append({
            "success": success,
            "timestamp": timestamp,
        })
        if len(self._score_history["recent"][action_type]) > max_recent:
            self._score_history["recent"][action_type] = self._score_history["recent"][action_type][-max_recent:]

        # 追加历史评分序列（用于停滞检测）
        self._score_history["scores"][action_type].append({
            "score": score,
            "timestamp": timestamp,
        })

        # 持久化到 JsonlStore
        self._store.annotate_observations({
            "type": "score_history",
            "action_type": action_type,
            "success": success,
            "timestamp": timestamp,
            "score": score,
        })

    def get_tracking_data(self, window: int = 20) -> dict:
        """获取动作类型成功率追踪数据和历史评分序列。

        Args:
            window: 追踪窗口大小，保留最近N次迭代记录。

        Returns:
            包含以下键的字典:
                - action_success_rates: 按动作类别记录的最近N次成功/失败次数与时间戳
                - score_history: 历史评分序列（用于停滞检测）
                - query_action_success: 可调用接口，参数为动作类别，返回该类别的追踪数据
                - query_score_history: 可调用接口，参数为起始索引，返回指定范围的评分历史
        """
        records = self._store.load_all()
        action_tracking: dict[str, dict] = {}
        score_history: list[dict] = []

        for record in records:
            action_type = record.get("action_type", "unknown")
            success = record.get("success", False)
            timestamp = record.get("timestamp")
            score = record.get("score")

            if action_type not in action_tracking:
                action_tracking[action_type] = {
                    "success_count": 0,
                    "failure_count": 0,
                    "timestamps": [],
                }

            if success:
                action_tracking[action_type]["success_count"] += 1
            else:
                action_tracking[action_type]["failure_count"] += 1

            if timestamp:
                action_tracking[action_type]["timestamps"].append(timestamp)

            if score is not None:
                score_history.append({
                    "score": score,
                    "timestamp": timestamp,
                    "action_type": action_type,
                })

        for data in action_tracking.values():
            data["timestamps"] = data["timestamps"][-window:]

        def query_action_success(action_type: str) -> dict:
            return action_tracking.get(action_type, {
                "success_count": 0,
                "failure_count": 0,
                "timestamps": [],
            })

        def query_score_history(start_idx: int = 0) -> list[dict]:
            return score_history[start_idx:]

        return {
            "action_success_rates": action_tracking,
            "score_history": score_history,
            "query_action_success": query_action_success,
            "query_score_history": query_score_history,
        }

    def _find_active_duplicate(self, action_type: str, target: str, params: dict[str, Any]) -> "AppliedEvolution | None":
        """扫描已应用列表，返回指纹匹配的活跃条目（无则 None）。"""
        fp = self._fingerprint(action_type, target, params)
        for evo in self._applied:
            if evo.status == "active" and (evo.action_type == action_type and evo.target == target and self._fingerprint(evo.action_type, evo.target, evo.params) == fp):
                return evo
        return None

    def is_target_cooling(self, target: str) -> bool:
        """目标是否在冷却期内（供进化循环在提议前查询，避免短时间重复进化同一目标）。"""
        until = self._cooldowns.get(target)
        return bool(until and time.time() < until)

    def set_cooldown(self, target: str, seconds: float) -> None:
        """为目标设置冷却期（秒），并持久化到磁盘。"""
        self._cooldowns[target] = time.time() + seconds
        self._save_cooldowns()

    def _save_cooldowns(self) -> None:
        """将冷却状态写入 cooldowns.json。"""
        try:
            now = time.time()
            active = {t: until for t, until in self._cooldowns.items() if until > now}
            with open(self._cooldown_file, "w", encoding="utf-8") as f:
                json.dump(active, f)
        except OSError:
            logger.debug("[EvolutionStateStore] 冷却持久化写入失败(不影响运行)")

    def _load_cooldowns(self) -> None:
        """从 cooldowns.json 恢复冷却状态，过期条目自动清理。"""
        if not os.path.exists(self._cooldown_file):
            return
        try:
            with open(self._cooldown_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            now = time.time()
            self._cooldowns = {
                str(t): float(until)
                for t, until in data.items()
                if float(until) > now  # 丢弃已过期条目
            }
            # 如果有过期条目被清理，回写干净文件
            if len(self._cooldowns) != len(data):
                self._save_cooldowns()
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            logger.debug("[EvolutionStateStore] 冷却持久化加载失败(不影响运行)")
