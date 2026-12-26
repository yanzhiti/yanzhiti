# -*- coding: utf-8 -*-
"""GUARD 式防退化回归门 —— RSI 采纳链路的行为级回归检查（Soft-HURT 简化实现）。

思想来源（2026-12-13 论文学习落地）：
- GUARD: Stabilizing Recursive Self-Improvement with Regret Guidance
  (arXiv:2611.23476，谷歌云研究团队)：
  * 执行前列清单（本文：执行前对本次变更将触碰的 .py 文件逐个快照）；
  * 执行后逐项对比，把检查项分为 新引入退步 / 修复 / 预存在缺口 / 稳定；
  * 新引入退步 → 拒绝 + 外科回滚 + 拒绝原因留档（供后续轮诊断复用）；
  * 论文消融：去掉门控准确率 -10.35pp，门控是防退化的主承重墙；
  * "阻断性错误严格归零"——语法/解析破坏属于阻断级，一律拒绝。
- RSI-Prime (arXiv:2611.23138) 的教训：「执行没报错不代表选择正确」——
  单看动作产出文案（_has_substantive_action）会漏掉行为级退化，
  本门在文案级判据之上补行为级判据。

与现有 BenchmarkGate 的关系：BenchmarkGate 面向固定 L0~L3 基准套件，
但在生产采纳链路中从未被调用（死链，2026-12-13 巡检确认）。
本模块面向「本次变更实际触碰的文件」做动态逐文件对比，由
RSILoopController._adopt_and_archive 在执行前后真实调用。

为什么不用 importlib 导入检查：守护进程是常驻单进程，importlib 会命中
已缓存模块、反映不出文件变更；且导入执行任意进化产物有副作用风险。
因此采用 py-compile + ast 符号清单两项纯结构检查（毫秒级、无副作用）。
"""
from __future__ import annotations

import ast
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Iterable, Optional

logger = logging.getLogger("yzt.engine.regression_gate")

#: 删除类意图关键词（与 rsi_loop._enforce_mentor_deletion_goal 对齐）：
#: 提案明确要求删除/移除时，符号消失不算回归（掏空检测另有专门门）。
_DELETION_KEYWORDS: tuple = ("删除", "移除", "死代码")

#: 每次决策留档的最大回归条目数（防止超长行撑爆 JSONL）
_MAX_REGRESSIONS_LOGGED = 10


class RegressionGate:
    """执行前快照 → 执行后逐文件对比 → 新退步即拒绝。"""

    def __init__(self, data_dir: str = "", project_root: str = "") -> None:
        if project_root:
            self._root = Path(project_root)
        else:
            # 与 rsi_loop._rollback_executed_change 同一推导：
            # auto_evolve/engine/regression_gate.py → 仓库根
            self._root = Path(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__))
            )))
        self._data_dir = data_dir or str(self._root / "auto_evolve" / "engine" / "data")
        self._ledger_path = os.path.join(self._data_dir, "regression_gate_decisions.jsonl")
        self._pending_files: list[str] = []
        # 执行前检查点的 manager（GitCheckpoint）。CheckpointInfo 只是数据快照，
        # 回滚必须经由 manager；pre_checkpoint() 缓存它供 rollback_pre_checkpoint 使用。
        self._checkpoint_mgr: Any = None

    # ------------------------------------------------------------------
    # 目标提取
    # ------------------------------------------------------------------

    def py_targets(self, actions: Iterable[Any]) -> list[str]:
        """从动作列表（dict 或带 .target 属性的对象、或纯字符串）提取
        仓库相对路径形式的 .py 目标文件清单。"""
        files: list[str] = []
        for a in actions or []:
            if isinstance(a, dict):
                raw = a.get("target", "")
            elif isinstance(a, str):
                raw = a
            else:
                raw = getattr(a, "target", "")
            rel = str(raw or "").replace("\\", "/").strip()
            if rel.startswith("./"):
                rel = rel[2:]
            if rel.endswith(".py") and rel not in files:
                files.append(rel)
        return files

    # ------------------------------------------------------------------
    # 快照（执行前）与检查点
    # ------------------------------------------------------------------

    def snapshot(self, files: list[str]) -> dict[str, dict[str, Any]]:
        """对目标文件逐个做结构快照（语法可编译性 + 顶层符号清单 + 行数）。"""
        self._pending_files = [f for f in (files or []) if f]
        states: dict[str, dict[str, Any]] = {}
        for rel in self._pending_files:
            states[rel] = self._file_state(rel)
        return states

    @property
    def pending_files(self) -> list[str]:
        return list(self._pending_files)

    def pre_checkpoint(self, files: list[str]) -> Optional[Any]:
        """执行前创建 GitCheckpoint（作用域限本次将触碰的文件）。

        返回 CheckpointInfo 或 None（创建失败/非 git 仓库/外来暂存拒绝）。
        调用方在门拒绝时用它做外科回滚；None 时降级为"只判失败不回滚"。
        """
        try:
            from .git_checkpoint import GitCheckpoint
            _ck = GitCheckpoint(project_root=str(self._root))
            _info = _ck.create_checkpoint(
                description="regression-gate pre-exec",
                files=[f for f in (files or []) if f],
            )
            if _info is not None:
                # 缓存 manager：CheckpointInfo 无 rollback 方法，回滚必须走它。
                self._checkpoint_mgr = _ck
            return _info
        except Exception as exc:  # noqa: BLE001
            logger.warning("[回归门] 执行前检查点创建失败: %s", exc)
            return None

    def rollback_pre_checkpoint(
        self, checkpoint: Optional[Any], files: Optional[list[str]] = None,
    ) -> bool:
        """用创建 pre_checkpoint 的 manager 做外科回滚。

        修复 ``CheckpointInfo.rollback`` AttributeError：CheckpointInfo 是数据类，
        没有 rollback 方法；此前 rsi_loop 误把数据对象当 manager 调用，异常被
        except 吞掉 → 回滚静默失败 → 失败候选源码残留污染下一轮。
        """
        if checkpoint is None or self._checkpoint_mgr is None:
            return False
        try:
            return bool(self._checkpoint_mgr.rollback(
                checkpoint, files=files or self.pending_files,
            ))
        except Exception as exc:  # noqa: BLE001
            logger.error("[回归门] 回滚异常: %s", exc)
            return False

    # ------------------------------------------------------------------
    # 评估（执行后）
    # ------------------------------------------------------------------

    def evaluate(self, before: dict[str, dict[str, Any]], files: list[str],
                 proposal_text: str = "") -> dict[str, Any]:
        """执行后逐文件对比快照，产出 GUARD 式判定。

        Returns:
            {
              accepted: bool,           # 无新引入退步
              net_gain: int,            # 修复数 - 退步数（Soft-HURT 记账用）
              regressions: [...],       # 新引入退步（kind: syntax_broken/symbol_removed）
              improvements: [...],      # 修复（原语法坏 → 现语法好）
              files: [...],             # 本次对比的文件（回滚作用域）
            }
        """
        after = self.snapshot(files)
        deletion_intent = any(kw in (proposal_text or "") for kw in _DELETION_KEYWORDS)

        regressions: list[dict[str, str]] = []
        improvements: list[dict[str, str]] = []
        for rel in self._pending_files:
            b = before.get(rel) or {"exists": False, "syntax_ok": False,
                                    "symbols": [], "error": ""}
            a = after.get(rel) or {"exists": False, "syntax_ok": False,
                                   "symbols": [], "error": ""}
            if not b["exists"] and not a["exists"]:
                continue
            if not a["exists"]:
                # 执行前存在、执行后消失：文件被删除——只有删除类意图允许
                if deletion_intent:
                    continue
                regressions.append({
                    "file": rel, "kind": "file_removed",
                    "detail": "非删除类意图导致目标文件消失",
                })
                continue
            if not b["syntax_ok"] and a["syntax_ok"]:
                improvements.append({"file": rel, "kind": "syntax_repaired",
                                     "detail": b.get("error", "")[:120]})
                continue
            if not b["syntax_ok"] and not a["syntax_ok"]:
                continue  # 预存在缺口，不归咎本次变更
            if b["syntax_ok"] and not a["syntax_ok"]:
                regressions.append({
                    "file": rel, "kind": "syntax_broken",
                    "detail": str(a.get("error", ""))[:160],
                })
                continue
            # 两侧语法均 OK → 符号清单对比（GUARD 的逐项检查）
            removed = sorted(set(b["symbols"]) - set(a["symbols"]))
            if removed and not deletion_intent:
                regressions.append({
                    "file": rel, "kind": "symbol_removed",
                    "detail": "顶层符号消失（能力空心化风险）: " + ", ".join(removed[:5]),
                })

        net_gain = len(improvements) - len(regressions)
        # GUARD: 阻断性错误严格归零——任何新引入退步都不接受，
        # 即使 net_gain > 0（ breaking + 修复并存 → 拒绝，回滚保旧版）。
        accepted = len(regressions) == 0
        return {
            "accepted": accepted,
            "net_gain": net_gain,
            "regressions": regressions,
            "improvements": improvements,
            "files": list(self._pending_files),
        }

    # ------------------------------------------------------------------
    # 决策留档（GUARD：拒绝记录复用于后续诊断）
    # ------------------------------------------------------------------

    def record_decision(self, decision: dict[str, Any], rolled_back: bool) -> None:
        """把一次门决策追加进 regression_gate_decisions.jsonl。永不抛异常。"""
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "round": decision.get("round", 0),
            "target": decision.get("target", ""),
            "accepted": bool(decision.get("accepted")),
            "net_gain": decision.get("net_gain", 0),
            "regressions": decision.get("regressions", [])[:_MAX_REGRESSIONS_LOGGED],
            "improvements": decision.get("improvements", [])[:_MAX_REGRESSIONS_LOGGED],
            "files": decision.get("files", []),
            # step2: 真 fitness 结构化裁决必须随门决策落盘，否则无法追查
            # 「门放行了什么、行为级裁决又说了什么」的方向性遗憾。
            "fitness": decision.get("fitness") or {},
            "rolled_back": bool(rolled_back),
        }
        try:
            os.makedirs(self._data_dir, exist_ok=True)
            with open(self._ledger_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.debug("[回归门] 决策留档失败（忽略）: %s", exc)

    # ------------------------------------------------------------------
    # 内部：单文件结构快照
    # ------------------------------------------------------------------

    def _file_state(self, rel: str) -> dict[str, Any]:
        state: dict[str, Any] = {
            "file": rel, "exists": False, "syntax_ok": False,
            "symbols": [], "lines": 0, "error": "",
        }
        full = self._root / rel
        if not full.exists() or not full.is_file():
            return state
        state["exists"] = True
        try:
            src = full.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"读取失败: {exc}"
            return state
        state["lines"] = src.count("\n") + 1
        try:
            compile(src, rel, "exec")
            state["syntax_ok"] = True
        except SyntaxError as exc:
            state["error"] = f"SyntaxError: {exc.msg} (line {exc.lineno})"
            return state
        except (ValueError, TypeError) as exc:
            state["error"] = f"compile 异常: {exc}"
            return state
        try:
            tree = ast.parse(src)
            symbols: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    symbols.add(node.name)
            state["symbols"] = sorted(symbols)
        except Exception as exc:  # noqa: BLE001
            state["error"] = f"ast.parse 异常: {exc}"
        return state
