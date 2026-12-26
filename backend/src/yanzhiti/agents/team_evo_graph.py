# -*- coding: utf-8 -*-
"""TeamEvoGraph — 团队协作图边权重自学习（jiuwenswarm Symphony 思路落地）。

对标 openJiuwen 的 **Symphony 动态图演化**：以 append-only event log 记录每次
团队协作（成员 A → 成员 B，任务类型，成败），维护一张 overlay 协作图；图上每条
有向边携带 (weight, success_count, fail_count, last_ts)。权重随历史经验累积，
并支持周期性衰减（过时经验让位新经验），路由时用学习到的边权重对候选专家做
加成重排（recommend / rerank_ranked）。

设计约束（与仓库既有模块对齐）：
- 零第三方依赖：存储用标准库 sqlite3（数据目录可配，默认 `~/.yanzhiti/team_evo/`）。
- 线程/协程安全：以进程内锁保护写路径；sqlite 连接以 check_same_thread=False
  打开，配合 WAL，供 asyncio 事件循环内调用。
- 冷启动友好：task_type 无历史时回退到全局入边权重；仍无历史则保持原排名。
- 可观测：stats() / to_dict() 导出，供前端与日志引用。

用法::

    graph = TeamEvoGraph()
    graph.record_event(from_agent="manager", to_agent="coder",
                       task_type="coding", success=True)
    ranked = graph.rerank_ranked(
        [("coder", 0.9), ("analyst", 0.7)], task_type="coding")
    # -> [("coder", ~0.9+bonus), ...]
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Iterable, Optional

from ..constant import EnvVarLoader

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 常量 / 环境可调
# ---------------------------------------------------------------------------

# 学习加成强度：final_score = base_score * (1 + ALPHA * learned_weight)
_ALPHA = EnvVarLoader.get_float("YANZHITI_TEAM_EVO_ALPHA", 0.15,
                                min_value=0.0, max_value=1.0)
# 衰减保留比例（每次 maybe_decay）
_DECAY_FACTOR = EnvVarLoader.get_float("YANZHITI_TEAM_EVO_DECAY", 0.9,
                                       min_value=0.0, max_value=1.0)
# 每 N 条事件触发一次衰减（避免衰减过于频繁）
_DECAY_EVERY = EnvVarLoader.get_int("YANZHITI_TEAM_EVO_DECAY_EVERY", 200,
                                    min_value=1)
# 边权重下限（衰减后低于此值视为陈旧，可清理）
_MIN_WEIGHT = EnvVarLoader.get_float("YANZHITI_TEAM_EVO_MIN_WEIGHT", 0.05,
                                     min_value=0.0)
# 冷启动全局回退的权重上限（避免无历史时加成失控）
_MAX_LEARNED = EnvVarLoader.get_float("YANZHITI_TEAM_EVO_MAX_LEARNED", 1.0,
                                      min_value=0.0, max_value=1.0)
# 拓扑演化：节点超过该时长（秒，默认 30 天）未参与协作即降级为非活跃
_NODE_TTL_SECONDS = EnvVarLoader.get_float("YANZHITI_TEAM_EVO_NODE_TTL",
                                            30 * 24 * 3600,
                                            min_value=0.0)


def _default_db_dir() -> Path:
    """默认数据目录：~/.yanzhiti/team_evo/（可被 YANZHITI_TEAM_EVO_DIR 覆盖）。"""
    override = os.environ.get("YANZHITI_TEAM_EVO_DIR")
    if override:
        return Path(override)
    data_root = os.environ.get("DATA_ROOT", "~/.yanzhiti")
    return Path(data_root).expanduser() / "team_evo"


class TeamEvoGraph:
    """团队协作图：append-only event log + overlay 边权重 + 衰减 + 路由加成。

    Args:
        db_path: sqlite 数据库文件路径；None 时用默认目录下
            ``team_evo.db``。传 ``:memory:`` 用于测试。
    """

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None:
            db_path = _default_db_dir() / "team_evo.db"
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.db_path, check_same_thread=False, timeout=10.0
        )
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()
        self._event_count = self._count_events()
        self._events_since_decay = 0
        logger.info(
            "TeamEvoGraph ready: db=%s events=%d",
            self.db_path, self._event_count,
        )

    # ------------------------------------------------------------------
    # 内部：schema / 查询工具
    # ------------------------------------------------------------------

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS team_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    task_type TEXT NOT NULL DEFAULT '',
                    success INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS team_edges (
                    from_agent TEXT NOT NULL,
                    to_agent TEXT NOT NULL,
                    task_type TEXT NOT NULL DEFAULT '',
                    weight REAL NOT NULL DEFAULT 0.0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    fail_count INTEGER NOT NULL DEFAULT 0,
                    last_ts REAL NOT NULL,
                    PRIMARY KEY (from_agent, to_agent, task_type)
                );
                CREATE INDEX IF NOT EXISTS idx_edges_to
                    ON team_edges (to_agent, task_type);
                CREATE TABLE IF NOT EXISTS team_nodes (
                    agent TEXT PRIMARY KEY,
                    active INTEGER NOT NULL DEFAULT 1,
                    created_ts REAL NOT NULL,
                    last_used_ts REAL NOT NULL
                );
                """
            )
            self._conn.commit()

    def _count_events(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM team_events").fetchone()
        return int(row[0]) if row else 0

    # ------------------------------------------------------------------
    # 写路径
    # ------------------------------------------------------------------

    def record_event(
        self,
        from_agent: str,
        to_agent: str,
        task_type: str = "",
        success: bool = True,
        ts: float | None = None,
    ) -> None:
        """记录一次团队协作事件（append-only），并更新对应边的权重。

        权重更新规则（简单而稳定）：
        - 成功：weight += 1.0
        - 失败：weight -= 0.5（失败经验压低该协作对，但不过度惩罚）

        Args:
            from_agent: 发起/路由成员 id（如 manager）。
            to_agent: 被委派成员 id（如 coder）。
            task_type: 任务类型标签（如 "coding" / "analysis" / "" 全局）。
            success: 本次协作是否成功。
            ts: 事件时间戳；None 用当前 monotonic。
        """
        ts = ts if ts is not None else time.time()
        delta = 1.0 if success else -0.5
        with self._lock:
            self._conn.execute(
                "INSERT INTO team_events (ts, from_agent, to_agent, task_type, success)"
                " VALUES (?, ?, ?, ?, ?)",
                (ts, from_agent, to_agent, task_type, 1 if success else 0),
            )
            self._conn.execute(
                """
                INSERT INTO team_edges (from_agent, to_agent, task_type,
                                        weight, success_count, fail_count, last_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(from_agent, to_agent, task_type) DO UPDATE SET
                    weight = team_edges.weight + excluded.weight,
                    success_count = team_edges.success_count + excluded.success_count,
                    fail_count = team_edges.fail_count + excluded.fail_count,
                    last_ts = excluded.last_ts
                """,
                (
                    from_agent, to_agent, task_type,
                    delta,
                    1 if success else 0,
                    0 if success else 1,
                    ts,
                ),
            )
            # 节点演化：参与协作的成员标记为活跃（增节点 / 保持活跃）
            for agent in (from_agent, to_agent):
                self._conn.execute(
                    """
                    INSERT INTO team_nodes (agent, active, created_ts, last_used_ts)
                    VALUES (?, 1, ?, ?)
                    ON CONFLICT(agent) DO UPDATE SET
                        active = 1,
                        last_used_ts = excluded.last_used_ts
                    """,
                    (agent, ts, ts),
                )
            self._conn.commit()
            self._event_count += 1
            self._events_since_decay += 1
            if self._events_since_decay >= _DECAY_EVERY:
                self.decay()
                self._events_since_decay = 0

    def decay(
        self,
        factor: float | None = None,
        min_weight: float | None = None,
    ) -> int:
        """周期性衰减所有边权重（过时经验让位新经验）。

        Args:
            factor: 保留比例（默认 _DECAY_FACTOR）。
            min_weight: 低于该值的边被删除（默认 _MIN_WEIGHT）。

        Returns:
            被清理的边数。
        """
        factor = _DECAY_FACTOR if factor is None else factor
        min_weight = _MIN_WEIGHT if min_weight is None else min_weight
        with self._lock:
            self._conn.execute(
                "UPDATE team_edges SET weight = weight * ?", (factor,)
            )
            cur = self._conn.execute(
                "DELETE FROM team_edges WHERE weight < ?", (min_weight,)
            )
            self._conn.commit()
            removed = cur.rowcount
            if removed:
                logger.info(
                    "TeamEvoGraph decay: factor=%.2f removed=%d edges",
                    factor, removed,
                )
            return removed

    def prune_inactive_nodes(self, ttl_seconds: float | None = None) -> int:
        """拓扑演化：将长期未参与协作的节点降级为非活跃（软删除）。

        对应 Symphony overlay 的"节点状态在线更新"——低活跃成员在路由中
        被跳过，等价于拓扑上"移除"该节点；当其再次参与协作会被自动复活。

        Args:
            ttl_seconds: 未使用超过该时长（秒）即降级；默认 _NODE_TTL_SECONDS。

        Returns:
            被降级的节点数。
        """
        ttl = _NODE_TTL_SECONDS if ttl_seconds is None else ttl_seconds
        cutoff = time.time() - ttl
        with self._lock:
            cur = self._conn.execute(
                "UPDATE team_nodes SET active = 0 WHERE active = 1 AND last_used_ts < ?",
                (cutoff,),
            )
            self._conn.commit()
            n = cur.rowcount
            if n:
                logger.info("TeamEvoGraph topology: pruned %d inactive node(s)", n)
            return n

    def revive_node(self, agent: str, ts: float | None = None) -> None:
        """拓扑演化：冷启动 / 复活一个节点（新增成员或重新启用）。"""
        ts = ts if ts is not None else time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO team_nodes (agent, active, created_ts, last_used_ts)
                VALUES (?, 1, ?, ?)
                ON CONFLICT(agent) DO UPDATE SET active = 1, last_used_ts = excluded.last_used_ts
                """,
                (agent, ts, ts),
            )
            self._conn.commit()

    def is_node_active(self, agent: str) -> bool:
        """Return True if ``agent`` is an active topology node.

        冷启动语义：从未在 team_nodes 中出现的候选视为活跃（保持原排序），
        只对明确被 prune 降级的节点返回 False。
        """
        row = self._conn.execute(
            "SELECT active FROM team_nodes WHERE agent = ?", (agent,)
        ).fetchone()
        if row is None:
            return True
        return bool(row[0])

    # ------------------------------------------------------------------
    # 读路径（学习到的经验）
    # ------------------------------------------------------------------

    def edge_weight(
        self,
        to_agent: str,
        task_type: str = "",
        from_agent: str | None = None,
    ) -> float:
        """查询某成员的入边权重（团队委派给它的累积经验）。

        Args:
            to_agent: 被委派成员。
            task_type: 任务类型；None/空串时聚合所有类型。
            from_agent: 限定发起者；None 表示聚合所有发起者。
        """
        sql = "SELECT SUM(weight) FROM team_edges WHERE to_agent = ?"
        params: list = [to_agent]
        if task_type:
            sql += " AND task_type = ?"
            params.append(task_type)
        if from_agent:
            sql += " AND from_agent = ?"
            params.append(from_agent)
        row = self._conn.execute(sql, params).fetchone()
        return float(row[0]) if row and row[0] is not None else 0.0

    def learned_weight(self, agent_id: str, task_type: str = "") -> float:
        """冷启动友好的学习权重（0.._MAX_LEARNED 归一化）。

        - 优先 task_type 精确历史（aggregate 后 min(agg, cap)）。
        - 无精确历史时回退到全局（任意 task_type）入边权重。
        - 仍无历史返回 0.0（保持原排名，不加成）。
        """
        precise = self.edge_weight(agent_id, task_type=task_type)
        if precise > 0:
            return min(precise, _MAX_LEARNED)
        fallback = self.edge_weight(agent_id, task_type="")
        if fallback > 0:
            return min(fallback, _MAX_LEARNED)
        return 0.0

    def recommend(
        self,
        task_type: str,
        candidates: Iterable[str],
        top_k: int | None = 3,
    ) -> list[str]:
        """按学习经验推荐最适合承接 ``task_type`` 的成员。

        Args:
            task_type: 任务类型（可为 ""，表示无类型偏好）。
            candidates: 候选成员 id 集合。
            top_k: 返回数量；None 返回全部（按学习权重降序）。

        Returns:
            按 learned_weight 降序的成员列表。
        """
        ranked = sorted(
            (
                (c, self.learned_weight(c, task_type))
                for c in candidates
                if self.is_node_active(c)
            ),
            key=lambda kv: kv[1],
            reverse=True,
        )
        if top_k is None:
            return [c for c, _ in ranked]
        return [c for c, _ in ranked[:top_k]]

    def rerank_ranked(
        self,
        ranked: list[tuple[str, float]],
        task_type: str = "",
    ) -> list[tuple[str, float]]:
        """对基座路由结果做学习加成重排（Symphony overlay 加权）。

        Args:
            ranked: 基座排序 [(agent_id, base_score), ...]，已按分数降序。
            task_type: 任务类型标签。

        Returns:
            新排序：``final = base * (1 + ALPHA * learned)``，降序。
            无学习经验时保持原序（最终分数 = base）。
        """
        boosted: list[tuple[str, float, float]] = []
        for agent_id, base_score in ranked:
            learned = self.learned_weight(agent_id, task_type)
            final = base_score * (1.0 + _ALPHA * learned)
            boosted.append((agent_id, base_score, final))
        boosted.sort(key=lambda t: t[2], reverse=True)
        return [(a, round(f, 4)) for a, _, f in boosted]

    # ------------------------------------------------------------------
    # 观测 / 生命周期
    # ------------------------------------------------------------------

    def stats(self) -> dict:
        """运行统计（供日志/前端）。"""
        with self._lock:
            total_edges = self._conn.execute(
                "SELECT COUNT(*) FROM team_edges"
            ).fetchone()[0]
            total_success = self._conn.execute(
                "SELECT COALESCE(SUM(success_count),0) FROM team_edges"
            ).fetchone()[0]
            total_fail = self._conn.execute(
                "SELECT COALESCE(SUM(fail_count),0) FROM team_edges"
            ).fetchone()[0]
        return {
            "db": self.db_path,
            "events": self._event_count,
            "edges": int(total_edges),
            "success_count": int(total_success),
            "fail_count": int(total_fail),
            "alpha": _ALPHA,
            "decay_factor": _DECAY_FACTOR,
            "decay_every": _DECAY_EVERY,
        }

    def to_dict(self, task_type: str = "") -> dict:
        """导出协作图（供可视化/审计）。"""
        sql = "SELECT from_agent, to_agent, weight, success_count, fail_count, last_ts FROM team_edges"
        params: list = []
        if task_type:
            sql += " WHERE task_type = ?"
            params.append(task_type)
        edges = []
        for row in self._conn.execute(sql, params):
            edges.append(
                {
                    "from": row[0],
                    "to": row[1],
                    "weight": round(float(row[2]), 3),
                    "success": int(row[3]),
                    "fail": int(row[4]),
                    "last_ts": float(row[5]),
                }
            )
        return {"stats": self.stats(), "edges": edges}

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# 模块级单例（进程内共享，SQLite 连接线程安全由 lock 保证）
_DEFAULT_GRAPH: Optional[TeamEvoGraph] = None


def get_team_evo_graph() -> TeamEvoGraph:
    """进程级单例访问器。"""
    global _DEFAULT_GRAPH
    if _DEFAULT_GRAPH is None:
        _DEFAULT_GRAPH = TeamEvoGraph()
    return _DEFAULT_GRAPH


def enabled() -> bool:
    """TeamEvoGraph 总开关（YANZHITI_TEAM_EVO_ENABLED=0 关闭）。"""
    return EnvVarLoader.get_bool("YANZHITI_TEAM_EVO_ENABLED", True)


__all__ = [
    "TeamEvoGraph",
    "enabled",
    "get_team_evo_graph",
]
