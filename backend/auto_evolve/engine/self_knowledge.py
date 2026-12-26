# -*- coding: utf-8 -*-
"""元认知自感知层（SelfKnowledge）。

让 RSI 在"观测 → 反思"前能回看自己进化过的历史，从而：
- 知道自己**已经采纳/拒绝**过什么（避免重复犯错 / 重复造轮子）；
- 知道哪些进化方向是**有效**的（从 chest effectiveness 提炼方向建议）；
- 知道**上一轮**真实改了什么源码（git 提交），让下一轮反思站在增量上迭代，
  而不是从头再看整个代码库。

本层是"观测进化的方法 + 产出"的固化载体：RSI 读 archive / evo_state / git 历史
这三个已持久化的产物，把它聚合成一条注入 prompt 的 **self_knowledge** 观测，并
落盘 `data_dir/self_knowledge.json` 供前端、自身与后续轮次回看。

设计原则：
- 纯只读、no_raise：任何读取异常都吞掉并降级为"无历史"，绝不打断主循环。
- 全部产物都来自已固化的存储（archive / evo_state / git log / 我们写的 json），
  不引入新的可变状态，天然幂等。
"""
from __future__ import annotations

import json
import logging
import os
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.self_knowledge")


class SelfKnowledge:
    """从进化产物中聚合"自感知"信息。

    参数：
        data_dir: 引擎数据目录（archive/evo_state 的 jsonl 也存这里）。
        project_root: 项目根目录（用于读 git 提交历史，缺省则跳过）。
    """

    def __init__(self, data_dir: str | None = None, project_root: str | None = None) -> None:
        if data_dir is None:
            try:
                from .config import engine_config
                data_dir = engine_config().data_dir
            except Exception:
                data_dir = os.path.join(os.path.dirname(__file__), "data")
        self.data_dir = data_dir
        if project_root is None:
            # 默认项目根 = 本文件上两级（auto_evolve/engine -> 仓库根）
            project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.project_root = project_root
        # 懒加载 store，失败时降级为空
        self._archive: Any = None
        self._evo_state: Any = None

    # ------------------------------------------------------------------
    # 存储接入
    # ------------------------------------------------------------------
    def _get_store(self, which: str) -> Any:
        """懒加载 archive / evo_state store；失败返回 None（降级只读）。"""
        if which == "archive":
            if self._archive is None:
                try:
                    from .archive import EvolutionArchive
                    self._archive = EvolutionArchive(self.data_dir)
                except Exception as exc:
                    logger.warning("self_knowledge: archive 不可用: %s", exc)
                    self._archive = False
            return self._archive if self._archive else None
        if which == "evo_state":
            if self._evo_state is None:
                try:
                    from .evo_state import EvolutionStateStore
                    self._evo_state = EvolutionStateStore(self.data_dir)
                except Exception as exc:
                    logger.warning("self_knowledge: evo_state 不可用: %s", exc)
                    self._evo_state = False
            return self._evo_state if self._evo_state else None
        return None

    # ------------------------------------------------------------------
    # 聚合
    # ------------------------------------------------------------------
    def inject(self, observations: Optional[list[dict]] = None) -> dict[str, Any]:
        """生成 self_knowledge 观测块，供 rsi_loop._observe 加入观测列表。

        Returns:
            {
              "source": "self_knowledge",
              "self_knowledge": [...最近采纳/拒绝...],
              "directions": [...有效方向建议...],
              "recent_effects": [...最近进化有效性...],
              "last_evolve": [上一轮 [yzt-evolve] 源码提交摘要...],
              "summary": 一句话总览（可入 prompt / 落盘）
            }
        """
        base: dict[str, Any] = {
            "source": "self_knowledge",
            "self_knowledge": [],
            "directions": [],
            "recent_effects": [],
            "last_evolve": [],
            "summary": "",
        }
        try:
            lookback = self._lookback_n()
            kv = self._collect_history(lookback)
            base["self_knowledge"] = kv["history"]
            base["directions"] = kv["directions"]
            base["recent_effects"] = kv["effects"]
            base["last_evolve"] = self._last_evolve_commits(6)
            base["summary"] = self._compose_summary(base)
            self.persist(base)
        except Exception as exc:
            logger.warning("self_knowledge.inject 降级: %s", exc)
        return base

    def summarize(self) -> dict[str, Any]:
        """独立入口：仅汇总当前自感知（不依赖 observations），供外部/前端回看。"""
        return self.inject(None)

    def _lookback_n(self) -> int:
        try:
            from .config import engine_config
            return int(engine_config().self_knowledge_lookback_n)
        except Exception:
            return 15

    def _collect_history(self, lookback: int) -> dict[str, Any]:
        """读取 archive + evo_state，返回 history/directions/effects。"""
        history: list[dict[str, Any]] = []
        directions: list[dict[str, Any]] = []
        effects: list[dict[str, Any]] = []

        archive = self._get_store("archive")
        if archive is not None:
            try:
                entries = archive.all_entries() or []
                recent = [e for e in entries if isinstance(e, dict)][-lookback:]
                for ent in recent:
                    history.append({
                        "adopted": bool(ent.get("adopted")),
                        "target": ent.get("target") or "",
                        "proposal": ent.get("proposal") or ent.get("weakness") or "",
                        "validation": ent.get("validation") or "",
                        "experience": ent.get("experience") or "",
                        "attribution": ent.get("attribution") or "",
                        "ts": ent.get("ts") or "",
                    })
                # 有效方向：从已采纳且带 positive experience 的条目提炼目标域
                adopted = [e for e in entries if isinstance(e, dict) and e.get("adopted")][-lookback:]
                dom: dict[str, dict[str, Any]] = {}
                for ent in adopted:
                    tgt = str(ent.get("target") or "unknown")
                    d = dom.setdefault(tgt, {"target": tgt, "count": 0, "holders": []})
                    d["count"] += 1
                    exp = ent.get("experience") or ""
                    if isinstance(exp, dict):
                        exp = json.dumps(exp, ensure_ascii=False)[:160]
                    if exp and exp not in d["holders"]:
                        d["holders"].append(exp)
                for d in sorted(dom.values(), key=lambda x: -x["count"])[:8]:
                    directions.append({
                        "domain": d["target"],
                        "support": d["count"],
                        "experience": "; ".join(d["holders"][:2]),
                    })
            except Exception as exc:
                logger.warning("self_knowledge: archive 读取降级: %s", exc)

        evo_state = self._get_store("evo_state")
        if evo_state is not None:
            try:
                summary = evo_state.summary() or {}
                effects.append({
                    "total_evolutions": summary.get("total_evolutions", 0),
                    "active": summary.get("active", 0),
                    "ineffective": summary.get("ineffective", 0),
                    "overall_effectiveness": summary.get("overall_effectiveness", 0.0),
                    "by_type": summary.get("by_type", {}),
                })
            except Exception as exc:
                logger.warning("self_knowledge: evo_state 读取降级: %s", exc)

        return {"history": history, "directions": directions, "effects": effects}

    def _last_evolve_commits(self, limit: int) -> list[str]:
        """读取最近 [yzt-evolve] 源码提交标题（git log），了解上一轮真正改了什么。"""
        try:
            import subprocess
            out = subprocess.run(
                ["git", "log", f"--format=%h %s", "--grep=yzt-evolve", "-n", str(limit)],
                cwd=self.project_root,
                capture_output=True, text=True, timeout=10,
                encoding="utf-8", errors="replace",
            )
            if out.returncode != 0:
                return []
            lines = [ln.strip() for ln in out.stdout.splitlines() if ln.strip()]
            return lines[-limit:]
        except Exception:
            return []

    def _compose_summary(self, base: dict) -> str:
        parts = []
        hist = base.get("self_knowledge") or []
        adopted = sum(1 for h in hist if h.get("adopted"))
        if hist:
            parts.append(f"近段 archive: {adopted}/{len(hist)} 采纳")
        eff = (base.get("recent_effects") or [{}])[0]
        if eff.get("total_evolutions"):
            parts.append(
                f"共{eff['total_evolutions']}次进化, 总体有效性={eff.get('overall_effectiveness')}, "
                f"无效={eff.get('ineffective')}"
            )
        dirs = base.get("directions") or []
        if dirs:
            parts.append("有效方向: " + ", ".join(f"{d['domain']}(x{d['support']})" for d in dirs[:3]))
        last = base.get("last_evolve") or []
        if last:
            parts.append("上轮源码改动: " + last[0].split(" ", 1)[-1][:40])
        return "；".join(parts) or "自进化历史为空（尚未有采纳记录）"

    # ------------------------------------------------------------------
    # 落盘（产出固化）
    # ------------------------------------------------------------------
    def persist(self, payload: dict[str, Any]) -> str:
        """把当轮自感知快照写到 data_dir/self_knowledge.json（幂等覆盖）。

        供前端 / 后续轮次回看"每轮观测到了什么"，实现自感知的可审计闭环。
        Returns 落盘路径；失败返回 ""。
        """
        try:
            from .config import engine_config
            fname = engine_config().self_knowledge_filename
        except Exception:
            fname = "self_knowledge.json"
        os.makedirs(self.data_dir, exist_ok=True)
        path = os.path.join(self.data_dir, fname)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            logger.info("self_knowledge 已落盘: %s", path)
            return path
        except Exception as exc:
            logger.warning("self_knowledge 落盘失败: %s", exc)
            return ""