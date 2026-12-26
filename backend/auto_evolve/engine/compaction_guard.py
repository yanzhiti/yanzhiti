# -*- coding: utf-8 -*-
"""记忆压缩可靠性检测（CompactionGuard）。

借鉴早期 EDA 原型项目 negentropy/compaction_detector.py 的设计：上下文被压缩后，
用户早前注入的「关键指令」可能在不经意间被静默丢弃，导致后续行为偏离。
本模块提供：

1. 分层：把压缩内容按 memory layer（episodic/semantic/procedural）分类，便于选择性压缩。
2. 校验：压缩后对「压缩前标记集合」与「压缩后保留集合」做差集，给出
   静默丢失的标记录，写入失败统计数据。
3. 选择性压缩检查：对比 before/after，识别关键指令是否被完整保留。
4. 锚定：把关键指令以「不可压缩锚」形式重新注入，降低再次丢失概率。

no_raise：校验失败不影响主链路（由调用方吞异常并打日志）。
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .config import engine_config
from .store import utc_now_iso

logger = logging.getLogger("yzt.engine.compaction_guard")


def _ensure_str(value: Any, default: str = "") -> str:
    """将输入转为字符串，若失败则返回 default 并记录警告。"""
    if value is None:
        return default
    if isinstance(value, str):
        return value
    try:
        return str(value)
    except Exception as exc:  # noqa: BLE001
        logger.warning("字符串转换失败: %r, error=%s", value, exc)
        return default


@dataclass
class CompactionReport:
    """一次压缩可靠性报告。"""

    session_id: str
    marker_before: list[str] = field(default_factory=list)
    marker_after: list[str] = field(default_factory=list)
    lost: list[str] = field(default_factory=list)
    keep_rate: float = 1.0
    before_count: int = 0
    after_count: int = 0
    layer: str = "semantic"
    ts: str = field(default_factory=utc_now_iso)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "lost": self.lost,
            "keep_rate": self.keep_rate,
            "before_count": self.before_count,
            "after_count": self.after_count,
            "layer": self.layer,
            "ts": self.ts,
        }


class CompactionGuard:
    """关键指令压缩守卫。

    核心逻辑：
    1. `extract_markers(text)`：提取 critical markers（形如 `[CRITICAL] <key>`）。
    2. `check(session_id, before, after)`：对照 before/after 的 markers 差集，
       得出 `lost` 列表与 `keep_rate`。供 orchestrator 在压缩后回调。
    3. `classify_memory_layer(text)`：把文本按关键词归入 episodic/semantic/procedural，
       供选择性压缩策略参考。
    4. `selective_compaction_check(session_id, before, after)`：返回一个 report，
       把丢失的关键标记整理成可读摘要（调用方据此决定是否重注入）。
    """

    def __init__(self, data_dir: Optional[str] = None):
        self.data_dir = data_dir or engine_config().data_dir
        try:
            os.makedirs(self.data_dir, exist_ok=True)
        except Exception:
            pass
        self.proposals: list[Any] = []
        self.fingerprints: dict[str, Any] = {}
        self.scores: dict[str, float] = {}
        self.failures: list[str] = []
        self.seen: set[str] = set()
        self._loss_log: list[dict[str, Any]] = []
        self.markers: dict[str, Any] = {}
        self.config = engine_config()

    # ---------- 标记提取 ----------

    @staticmethod
    def extract_markers(text: str) -> list[str]:
        """提取文本中的 critical marker key（`[CRITICAL] <key>`）。

        遇到下一个 `[CRITICAL]` 或换行即截断，避免把多个标记吞并为一个 key。
        """
        text = _ensure_str(text)
        if not text:
            return []
        marker = engine_config().critical_marker or "[CRITICAL]"
        esc = re.escape(marker)
        pat = re.compile(
            esc + r"\s*(?P<key>.*?)(?=(?:" + esc + r")|\n|$)"
        )
        keys: list[str] = []
        seen: set[str] = set()
        for m in pat.finditer(text):
            key = m.group("key").strip()
            if key and key not in seen:
                seen.add(key)
                keys.append(key)
        return keys

    # ---------- 记忆分层（选择性压缩） ----------

    @staticmethod
    def classify_memory_layer(text: str) -> str:
        """把文本内容按 memory layer 分类。

        - procedural：涉及工具执行步骤/指令序列
        - episodic：涉及具体会话/事件的描述
        - semantic：其余可泛化知识，默认
        """
        text = _ensure_str(text)
        if not text:
            return "semantic"
        low = text.lower()
        if any(k in low for k in ("步骤", "tool ", "exec", "指令", "操作", "procedure")):
            return "procedural"
        if any(k in low for k in ("session", "会话", "对话", "round", "轮", "用户说", "episodic")):
            return "episodic"
        return "semantic"

    @staticmethod
    def classify_marker_layer(key: str) -> str:
        """按 marker key 关键词推断应归入哪一层。"""
        key = _ensure_str(key)
        if any(k in key for k in ("exec", "tool", "cmd", "步骤")):
            return "procedural"
        if any(k in key for k in ("session", "user", "对话")):
            return "episodic"
        return "semantic"

    # ---------- 校验 ----------

    def check(self, session_id: str, before_text: str, after_text: str) -> CompactionReport:
        """压缩后校验：反差 before/after 的关键标记。"""
        before_text = _ensure_str(before_text)
        after_text = _ensure_str(after_text)
        before_m = self.extract_markers(before_text)
        after_m = self.extract_markers(after_text)
        before_set, after_set = set(before_m), set(after_m)
        lost = list(before_set - after_set)
        keep_rate = 1.0
        if before_set:
            keep_rate = len(before_set & after_set) / len(before_set)
        report = CompactionReport(
            session_id=session_id,
            marker_before=list(before_m),
            marker_after=list(after_m),
            lost=lost,
            keep_rate=keep_rate,
            before_count=len(before_m),
            after_count=len(after_m),
            layer=self.classify_memory_layer(before_text),
        )
        if lost:
            self.failures.extend(lost)
            self._loss_log.append(report.to_dict())
            logger.warning("压缩静默丢失关键标记 %d 个: %s", len(lost), lost)
        else:
            logger.debug("压缩校验通过，未丢失关键标记 (keep_rate=%.2f)", keep_rate)
        return report

    def selective_compaction_check(self, session_id: str, before: str, after: str) -> Optional[CompactionReport]:
        """选择性压缩检查：识别哪些 critical marker 在压缩中被丢弃。"""
        try:
            return self.check(session_id, before, after)
        except Exception as exc:  # noqa: BLE001
            logger.warning("selective_compaction_check 异常: %s", exc)
            return CompactionReport(session_id=session_id, lost=[])

    def anchors(self, text: str) -> list[str]:
        """把文本中的关键指令转成「不可压缩锚」列表（供重新注入）。"""
        text = _ensure_str(text)
        marker = engine_config().critical_marker or "[CRITICAL]"
        return [f"{marker} {k}" for k in self.extract_markers(text)]

    # ---------- 导出 ----------

    def reports(self) -> dict[str, Any]:
        proposal_ids = set()
        for p in self.proposals:
            try:
                pid = getattr(p, "id", "")
                if pid:
                    proposal_ids.add(pid)
            except Exception as exc:  # noqa: BLE001
                logger.debug("获取 proposal id 失败: %s", exc)
        return {
            "compressed": len(self.proposals),
            "duplicates_resurrected": len(self.seen & proposal_ids),
            "score_drift": 0.0,
            "loss_count": len(self.failures),
            "recent_losses": self._loss_log[-10:],
        }

    def summary(self) -> dict[str, Any]:
        """飞轮快照用的压缩守卫摘要（JSON 友好）。"""
        ok = len([f for f in self.failures if f]) == 0
        return {
            "layer_classifier": True,
            "markers_failed": list(dict.fromkeys(self.failures))[:20],
            "loss_count": len(self.failures),
            "recent_losses": self._loss_log[-10:],
            "healthy": ok,
        }

    def active_markers(self):
        """Return IDs of markers that have been recently touched."""
        threshold = getattr(self.config, 'active_threshold', 10)
        active_ids = []
        for marker in self.markers.values():
            if not isinstance(marker, dict):
                # 非字典类型视为简单对象，尝试 getattr
                last = getattr(marker, 'last_accessed', 0)
                mid = getattr(marker, 'id', '')
            else:
                last = marker.get('last_accessed', 0)
                mid = marker.get('id', '')
            if last > threshold:
                active_ids.append(mid)
        return active_ids