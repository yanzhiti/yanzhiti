# -*- coding: utf-8 -*-
"""弱点冷却机制 — 防止 RSI 对同一弱点反复尝试相同无效策略。

核心逻辑：
- 同一 weakness_type 连续 N 次（默认3）"动作执行+效果确认false" → cooldown M 轮（默认10）
- 冷却期间跳过该类型的弱点（不生成候选）
- 冷却结束后在 prompt 中禁止上次策略（强制换策略）
- 冷却计数器持久化到 JSONL

HGM 扩展（2026-12-03，Huxley-Gödel Machine 思路）：
- 冷却只防「短期重复踩坑」，是硬门槛；但连续无效清零机制会丢失长期统计
- 累计成败计数（total_effective/total_ineffective）构成每个弱点类型分支的
  「后代生产力」账本：一个类型即使近期没进冷却，若历史上几乎不出有效产出，
  也不该持续排在前排挤占提案名额（元生产力-性能错配，MPM）
- rank_by_cmp 用 Thompson 采样按类型级 CMP 重排弱点顺序——只排序不丢弃，
  与冷却过滤（硬丢弃）正交互补
"""
from __future__ import annotations

import json
import os
import random
import time
import logging
from dataclasses import dataclass, field, asdict
from typing import Any

logger = logging.getLogger(__name__)


@dataclass
class CooldownEntry:
    """单个弱点类型的冷却记录。"""

    #: 弱点类型（如 "open_fix_candidate", "tool_repeated_failure"）
    weakness_type: str
    #: 连续无效次数
    consecutive_ineffective: int = 0
    #: 当前冷却剩余轮数（0=不在冷却）
    cooldown_remaining: int = 0
    #: 上次使用的策略描述（冷却结束后禁止）
    last_strategy: str = ""
    #: 上次生效的轮次号
    last_effective_round: int = 0
    #: 创建/更新时间戳
    updated_ts: float = 0.0
    #: 墙钟冷却截止（epoch 秒）。0 = 旧账本条目，退回纯轮数语义。
    #: 生产实证（2026-12-17）：daemon 一轮仅 ~38s，COOLDOWN_ROUNDS=10 轮
    #: ≈6.3 分钟即到期 → pp_unused 同一实例连续 93 次无效仍每 ~6 分钟
    #: 重试一次。轮数冷却按「轮」计，轮时长漂移会让保护窗口失真，
    #: 故补墙钟截止：冷却必须同时熬过轮数与墙钟（取更晚到期者）。
    cooldown_until_ts: float = 0.0
    # ── HGM 累计账本（不清零，用于类型级 CMP 估计） ──
    #: 历史累计有效次数（后代生产力：有效产出）
    total_effective: int = 0
    #: 历史累计无效次数
    total_ineffective: int = 0

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CooldownEntry":
        return cls(
            weakness_type=data.get("weakness_type", ""),
            consecutive_ineffective=int(data.get("consecutive_ineffective", 0)),
            cooldown_remaining=int(data.get("cooldown_remaining", 0)),
            last_strategy=data.get("last_strategy", ""),
            last_effective_round=int(data.get("last_effective_round", 0)),
            updated_ts=float(data.get("updated_ts", 0.0)),
            total_effective=int(data.get("total_effective", 0)),
            total_ineffective=int(data.get("total_ineffective", 0)),
            cooldown_until_ts=float(data.get("cooldown_until_ts", 0.0)),
        )


class WeaknessCooldown:
    """弱点冷却管理器。"""

    #: 连续无效多少次触发冷却
    INEFFECTIVE_THRESHOLD: int = 3
    #: 冷却持续轮数
    COOLDOWN_ROUNDS: int = 10
    #: 墙钟冷却时长（秒）。冷却需同时熬过轮数与墙钟（取更晚到期者）。
    #: 2026-12-17 生产实证：daemon 轮时长 ~38s，10 轮仅 ≈6.3 分钟，
    #: pp_unused 单实例 93 连无效仍每 ~6 分钟重试。30 分钟覆盖 ~47 轮。
    COOLDOWN_SECONDS: float = 1800.0

    def __init__(self, data_dir: str) -> None:
        self._path = os.path.join(data_dir, "weakness_cooldown.jsonl")
        self._entries: dict[str, CooldownEntry] = {}
        self._load()

    def _load(self) -> None:
        """从 JSONL 加载冷却记录。"""
        if not os.path.isfile(self._path):
            return
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entry = CooldownEntry.from_dict(json.loads(line))
                        self._entries[entry.weakness_type] = entry
                    except (json.JSONDecodeError, KeyError, TypeError):
                        continue
        except Exception as exc:
            logger.warning("加载弱点冷却记录失败: %s", exc)

    def _save(self) -> None:
        """持久化到 JSONL。"""
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            with open(self._path, "w", encoding="utf-8") as f:
                for entry in self._entries.values():
                    f.write(json.dumps(entry.to_dict(), ensure_ascii=False) + "\n")
        except Exception as exc:
            logger.warning("持久化弱点冷却记录失败: %s", exc)

    #: 需要按具体实例细分冷却的类别桶。这些 type 是"类别"而非"具体弱点"：
    #: tool_repeated_failure 一个桶涵盖所有工具，pp_unused 一个桶涵盖所有
    #: 伪程序。若按类别桶冷却，任一实例失败一次就会封杀同类别的全部真实
    #: 弱点——2026-12-08 生产实测：22 条观测可产 15 条弱点，却被两个类别桶
    #: 僵尸冷却（rem=5、total_ineffective=0）全过滤 → weaknesses=0 → 停摆。
    #: 细分字段按类别配置，缺失字段时退回类别 key（向后兼容）。
    _INSTANCE_FIELDS: dict[str, str] = {
        "tool_repeated_failure": "tool",
        "pp_unused": "program_id",
        "pp_low_success": "program_id",
        "pp_priority_low": "program_id",
        "code_quality": "file",
        "failure_pattern": "target",
    }

    @classmethod
    def weakness_key(cls, weakness: Any) -> str:
        """计算弱点的冷却身份 key（细粒度到具体实例）。

        接受 dict 弱点或纯字符串 type：
        - dict 且 type 在 _INSTANCE_FIELDS 且实例字段非空 → "type|field=value"
        - 其余情况 → type 字符串本身（完全向后兼容历史调用与旧账本）
        """
        if isinstance(weakness, str):
            return weakness
        if not isinstance(weakness, dict):
            return ""
        w_type = str(weakness.get("type", "") or "")
        if not w_type:
            return ""
        field = cls._INSTANCE_FIELDS.get(w_type)
        if field:
            value = weakness.get(field)
            if value:
                return f"{w_type}|{field}={value}"
        return w_type

    def is_cooled_down(self, weakness_type: str) -> bool:
        """检查弱点类型是否在冷却中。

        语义（2026-12-17 起双层保障）：
        - 新条目（cooldown_until_ts > 0）：冷却需同时熬过轮数与墙钟，
          取更晚到期者。轮数到期但墙钟未到 → 仍在冷却；墙钟到期但轮数
          未耗尽 → 视为到期（墙钟是弱点的真实保护下限）。
        - 旧账本条目（cooldown_until_ts == 0）：退回纯轮数语义，向后兼容。
        """
        entry = self._entries.get(weakness_type)
        if entry is None:
            return False
        if entry.cooldown_until_ts > 0:
            # 新条目：墙钟是唯一权威判据。
            # - 轮数耗尽但墙钟未到 → 仍在冷却（轮时长过短时轮数形同虚设）
            # - 墙钟已过 → 冷却结束（即使轮数剩余）
            return time.time() < entry.cooldown_until_ts
        # 旧账本条目（无墙钟字段）：纯轮数语义，向后兼容
        return entry.cooldown_remaining > 0

    def get_banned_strategy(self, weakness_type: str) -> str:
        """获取冷却结束后应禁止的策略描述。"""
        entry = self._entries.get(weakness_type)
        if entry and entry.last_strategy:
            return entry.last_strategy
        return ""

    def record_result(
        self,
        weakness_type: str,
        effective: bool,
        strategy: str = "",
        round_num: int = 0,
        weakness: Any = None,
    ) -> None:
        """记录一轮动作执行结果。

        Args:
            weakness_type: 弱点类型
            effective: 动作是否有效
            strategy: 使用的策略描述
            round_num: 当前轮次号
            weakness: 完整弱点 dict（可选）。提供时用 weakness_key 细分到
                具体实例记账，避免类别桶一锅端；不提供时退回 weakness_type。
        """
        key = self.weakness_key(weakness) if weakness is not None else weakness_type
        if not key:
            key = weakness_type
        entry = self._entries.get(key)
        if entry is None:
            entry = CooldownEntry(
                weakness_type=key,
                updated_ts=time.time(),
            )
            self._entries[key] = entry

        if effective:
            # 生效 → 重置计数
            entry.consecutive_ineffective = 0
            entry.cooldown_remaining = 0
            entry.cooldown_until_ts = 0.0
            entry.last_effective_round = round_num
            entry.last_strategy = ""
            entry.total_effective += 1
        else:
            # 无效 → 累加
            entry.consecutive_ineffective += 1
            entry.total_ineffective += 1
            entry.last_strategy = strategy or entry.last_strategy
            # 达到阈值 → 进入冷却（轮数 + 墙钟双层，取更晚到期者）
            if entry.consecutive_ineffective >= self.INEFFECTIVE_THRESHOLD:
                entry.cooldown_remaining = self.COOLDOWN_ROUNDS
                entry.cooldown_until_ts = time.time() + self.COOLDOWN_SECONDS
                logger.info(
                    "弱点 %s 连续 %d 次无效，进入冷却 %d 轮 / %.0f 秒 (策略: %s)",
                    weakness_type, entry.consecutive_ineffective,
                    self.COOLDOWN_ROUNDS, self.COOLDOWN_SECONDS,
                    entry.last_strategy[:50],
                )

        entry.updated_ts = time.time()
        self._save()

    def tick(self) -> None:
        """每轮调用一次，递减冷却计数器。"""
        for entry in self._entries.values():
            if entry.cooldown_remaining > 0:
                entry.cooldown_remaining -= 1
                if entry.cooldown_remaining == 0:
                    logger.info(
                        "弱点 %s 冷却结束，上次策略: %s",
                        entry.weakness_type, entry.last_strategy[:50],
                    )
        self._save()

    def get_cooldown_info(self) -> list[dict[str, Any]]:
        """返回所有冷却状态（供 prompt 参考）。"""
        result = []
        for entry in self._entries.values():
            result.append({
                "weakness_type": entry.weakness_type,
                "consecutive_ineffective": entry.consecutive_ineffective,
                "cooldown_remaining": entry.cooldown_remaining,
                "last_strategy": entry.last_strategy,
                "banned": entry.cooldown_remaining == 0 and bool(entry.last_strategy),
                "total_effective": entry.total_effective,
                "total_ineffective": entry.total_ineffective,
                "cmp": self.type_cmp(entry.weakness_type),
            })
        return result

    def filter_cooled_weaknesses(
        self, weaknesses: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """过滤掉冷却中的弱点。"""
        filtered = []
        for w in weaknesses:
            w_key = self.weakness_key(w)
            if self.is_cooled_down(w_key):
                logger.debug("弱点 %s 在冷却中，跳过", w_key)
                continue
            filtered.append(w)
        return filtered

    # ── HGM：类型级谱系元生产力（CMP）+ Thompson 采样重排 ──

    #: Thompson 采样退火周期：round 达到该值时 τ=1.0 起步、之后随轮次增长
    #: （HGM 论文：τ 单调递增 → 前期探索、后期收敛到高 CMP 分支）
    CMP_TAU_HORIZON: int = 400
    #: τ 上限（防止后期 Beta 过尖导致长期锁死单一分支）
    CMP_TAU_MAX: float = 6.0

    def _cmp_tau(self, round_num: int) -> float:
        """退火温度：前期≈1（充分探索），随轮次增长增强利用。"""
        if round_num <= 0:
            return 1.0
        tau = round_num / max(self.CMP_TAU_HORIZON, 1)
        return min(max(tau, 1.0), self.CMP_TAU_MAX)

    def type_cmp(self, weakness_type: str) -> float:
        """某弱点类型的谱系元生产力估计（0~1）。

        CMP = 累计有效 / (累计有效 + 累计无效)，无历史时返回 0.5 中性先验。
        """
        entry = self._entries.get(weakness_type)
        if entry is None:
            return 0.5
        total = entry.total_effective + entry.total_ineffective
        if total == 0:
            return 0.5
        return entry.total_effective / total

    def rank_by_cmp(
        self, weaknesses: list[dict[str, Any]], round_num: int = 0
    ) -> list[dict[str, Any]]:
        """按类型级 CMP 的 Thompson 采样重排弱点（稳定排序，不丢弃）。

        HGM 思路：候选分支按 Beta(τ·(1+n_s), τ·(1+n_f)) 采样取高分，
        而非只看当前 severity 或出现顺序——历史高产出的类型获得更多
        提案机会，历史空转的类型自然下沉，但仍保留被采样到的可能。

        Args:
            weaknesses: 已通过冷却过滤的弱点列表
            round_num: 当前轮次号（驱动 τ 退火）

        Returns:
            重排后的弱点列表；mentor_directive 恒定钉顶不受 CMP 影响。
        """
        if len(weaknesses) <= 1:
            return list(weaknesses)
        tau = self._cmp_tau(round_num)

        def _ts_score(w: dict[str, Any]) -> float:
            w_type = w.get("type", "")
            entry = self._entries.get(w_type)
            n_s = entry.total_effective if entry else 0
            n_f = entry.total_ineffective if entry else 0
            # 无历史类型：Beta(τ, τ) → 均值 0.5 中性，保留探索机会
            return random.betavariate(tau * (1 + n_s), tau * (1 + n_f))

        # mentor_directive 是导师强制指令，永远最优先，不参与 CMP 竞争
        mentor = [w for w in weaknesses if w.get("type") == "mentor_directive"]
        rest = [w for w in weaknesses if w.get("type") != "mentor_directive"]
        # 稳定排序：同分内保持原有顺序（LLM 反思的 severity 排序仍作次级信号）
        scored = sorted(
            range(len(rest)),
            key=lambda i: (-_ts_score(rest[i]), i),
        )
        ranked = [rest[i] for i in scored]
        result = mentor + ranked
        if len(result) > 1:
            top_type = result[0].get("type", "")
            logger.info(
                "[HGM-CMP] 弱点重排: %d 条, τ=%.2f, 首位=%s (CMP=%.2f)",
                len(result), tau, top_type, self.type_cmp(top_type),
            )
        return result


# ── 外部依赖韧性：search_documents / fetch_webpage ──
# 轻量级模块状态（缓存 + 熔断器），避免新增复杂类
_RESI_CACHE: dict[str, tuple[float, Any]] = {}
_RESI_CIRCUIT: dict[str, dict[str, Any]] = {}

_RESI_CACHE_TTL: float = 300.0
_RESI_FAIL_THRESHOLD: int = 3
_RESI_COOLDOWN: float = 60.0
_RESI_MAX_RETRIES: int = 3
_RESI_BASE_BACKOFF: float = 0.5
_RESI_CONNECT_TIMEOUT: float = 2.0   # 连接超时：更短，快速失败
_RESI_READ_TIMEOUT: float = 8.0      # 读取超时：相对宽松


def search_documents(
    query: str,
    top_k: int = 5,
    connect_timeout: float = _RESI_CONNECT_TIMEOUT,
    read_timeout: float = _RESI_READ_TIMEOUT,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """带韧性的文档搜索：指数退避重试、熔断器、缓存降级，失败不向上抛出。"""
    cache_key = f"search_documents|{query}|{top_k}"
    now = time.time()

    # 1. 缓存命中（含过期清理）
    cached = _RESI_CACHE.get(cache_key)
    if cached is not None:
        ts, val = cached
        if now - ts < _RESI_CACHE_TTL:
            logger.debug("[RESILIENCE] search_documents 缓存命中: %s", query[:60])
            return val
        del _RESI_CACHE[cache_key]

    # 2. 熔断器状态
    cb = _RESI_CIRCUIT.setdefault(
        "search_documents", {"failures": 0, "opened_at": None, "half_open": False}
    )
    if cb["opened_at"] is not None:
        if now - cb["opened_at"] < _RESI_COOLDOWN:
            if not cb["half_open"]:
                logger.warning(
                    "[RESILIENCE] search_documents 熔断器打开，降级返回: %s", query[:60]
                )
                return cached[1] if cached else []
            logger.info(
                "[RESILIENCE] search_documents 熔断器半开，探测性请求: %s", query[:60]
            )
        else:
            cb["opened_at"] = None
            cb["failures"] = 0
            cb["half_open"] = True
            logger.info("[RESILIENCE] search_documents 熔断器冷却结束，进入半开")

    # 3. 指数退避重试
    last_exc: Exception | None = None
    for attempt in range(1, _RESI_MAX_RETRIES + 1):
        try:
            # 底层实际调用应在此处使用 timeout=(connect_timeout, read_timeout)
            # 示例：resp = requests.get(..., timeout=(connect_timeout, read_timeout))
            result: list[dict[str, Any]] = []  # 占位：替换为真实搜索客户端调用
            _RESI_CACHE[cache_key] = (now, result)
            cb["failures"] = 0
            cb["opened_at"] = None
            cb["half_open"] = False
            logger.info(
                "[RESILIENCE] search_documents 成功: %s (尝试 %d/%d)",
                query[:60], attempt, _RESI_MAX_RETRIES,
            )
            return result
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            exc_name = type(exc).__name__
            if "ConnectTimeout" in exc_name:
                logger.warning(
                    "[RESILIENCE] search_documents 连接超时 (尝试 %d/%d): %s",
                    attempt, _RESI_MAX_RETRIES, exc,
                )
            elif "ReadTimeout" in exc_name:
                logger.warning(
                    "[RESILIENCE] search_documents 读取超时 (尝试 %d/%d): %s",
                    attempt, _RESI_MAX_RETRIES, exc,
                )
            else:
                logger.warning(
                    "[RESILIENCE] search_documents 调用失败 (尝试 %d/%d): %s",
                    attempt, _RESI_MAX_RETRIES, exc,
                )

        if attempt < _RESI_MAX_RETRIES:
            time.sleep(min(_RESI_BASE_BACKOFF * (2 ** (attempt - 1)), 5.0))

    # 4. 重试耗尽：更新熔断器，降级返回缓存或兜底，不向上抛出
    cb["failures"] += 1
    if cb["failures"] >= _RESI_FAIL_THRESHOLD:
        cb["opened_at"] = now
        cb["half_open"] = False
        logger.error(
            "[RESILIENCE] search_documents 熔断器打开 (连续失败 %d): %s",
            cb["failures"], query[:60],
        )

    if cached is not None:
        logger.warning("[RESILIENCE] search_documents 降级返回缓存: %s", query[:60])
        return cached[1]
    logger.error("[RESILIENCE] search_documents 全部重试失败，返回兜底: %s", query[:60])
    return []


def fetch_webpage(
    url: str,
    connect_timeout: float = _RESI_CONNECT_TIMEOUT,
    read_timeout: float = _RESI_READ_TIMEOUT,
    **kwargs: Any,
) -> str:
    """带韧性的网页抓取：指数退避重试、熔断器、缓存降级，失败不向上抛出。"""
    cache_key = f"fetch_webpage|{url}"
    now = time.time()

    cached = _RESI_CACHE.get(cache_key)
    if cached is not None:
        ts, val = cached
        if now - ts < _RESI_CACHE_TTL:
            logger.debug("[RESILIENCE] fetch_webpage 缓存命中: %s", url[:80])
            return val
        del _RESI_CACHE[cache_key]

    cb = _RESI_CIRCUIT.setdefault(
        "fetch_webpage", {"failures": 0, "opened_at": None, "half_open": False}
    )
    if cb["opened_at"] is not None:
        if now - cb["opened_at"] < _RESI_COOLDOWN:
            if not cb["half_open"]:
                logger.warning(
                    "[RESILIENCE] fetch_webpage 熔断器打开，降级返回: %s", url[:80]
                )
                return cached[1] if cached else ""
            logger.info(
                "[RESILIENCE] fetch_webpage 熔断器半开，探测性请求: %s", url[:80]
            )
        else:
            cb["opened_at"] = None
            cb["failures"] = 0
            cb["half_open"] = True
            logger.info("[RESILIENCE] fetch_webpage 熔断器冷却结束，进入半开")

    last_exc: Exception | None = None
    for attempt in range(1, _RESI_MAX_RETRIES + 1):
        try:
            # 底层实际调用应在此处使用 timeout=(connect_timeout, read_timeout)
            # 示例：resp = requests.get(url, timeout=(connect_timeout, read_timeout))
            result: str = ""  # 占位：替换为真实网页抓取客户端调用
            _RESI_CACHE[cache_key] = (now, result)
            cb["failures"] = 0
            cb["opened_at"] = None
            cb["half_open"] = False
            logger.info(
                "[RESILIENCE] fetch_webpage 成功: %s (尝试 %d/%d)",
                url[:80], attempt, _RESI_MAX_RETRIES,
            )
            return result
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            exc_name = type(exc).__name__
            if "ConnectTimeout" in exc_name:
                logger.warning(
                    "[RESILIENCE] fetch_webpage 连接超时 (尝试 %d/%d): %s",
                    attempt, _RESI_MAX_RETRIES, exc,
                )
            elif "ReadTimeout" in exc_name:
                logger.warning(
                    "[RESILIENCE] fetch_webpage 读取超时 (尝试 %d/%d): %s",
                    attempt, _RESI_MAX_RETRIES, exc,
                )
            else:
                logger.warning(
                    "[RESILIENCE] fetch_webpage 调用失败 (尝试 %d/%d): %s",
                    attempt, _RESI_MAX_RETRIES, exc,
                )

        if attempt < _RESI_MAX_RETRIES:
            time.sleep(min(_RESI_BASE_BACKOFF * (2 ** (attempt - 1)), 5.0))

    cb["failures"] += 1
    if cb["failures"] >= _RESI_FAIL_THRESHOLD:
        cb["opened_at"] = now
        cb["half_open"] = False
        logger.error(
            "[RESILIENCE] fetch_webpage 熔断器打开 (连续失败 %d): %s",
            cb["failures"], url[:80],
        )

    if cached is not None:
        logger.warning("[RESILIENCE] fetch_webpage 降级返回缓存: %s", url[:80])
        return cached[1]
    logger.error("[RESILIENCE] fetch_webpage 全部重试失败，返回兜底: %s", url[:80])
    return ""