# -*- coding: utf-8 -*-
"""元进化门 (MetaEvolutionGate) —— 引擎自进化的安全闸门。

背景：原先 safety_classifier.is_rsi_self_modify() 将所有引擎文件标记为不可修改，
导致 daemon "只能改业务代码，不能改自己的进化机制"——进化引擎本身停滞。

本模块将引擎文件分两类：
1. **宪法文件** (CONSTITUTION_FILES)：安全/守卫/管线基础设施——绝对不可修改（防wireheading）
2. **元可进化文件**：进化机制逻辑（rsi_loop/llm_rsi/discovery_loop 等）——
   在元进化规则约束下可被 daemon 修改。

元进化规则（廉价前置检查，全量回归由门 5.9 真 fitness 裁判兜底）：
- M-CONSTITUTION: 宪法文件 → 拒绝
- M-COMPLEXITY: 修改函数 CC 有界增加（cc ≤ max(base+tolerance, base*ratio)）；
  新增函数 CC≤MAX_CYCLOMATIC_NEW
- M-DIFF-SIZE: 单次 diff 行数≤MAX_DIFF_LINES（强制渐进）
- M-RATE-LIMIT: 引擎修改最小间隔 + 每日上限

快速自进化模式：通过环境变量放宽参数（启动脚本配置，无需改代码）——
YZT_META_MAX_DIFF_LINES / YZT_META_MIN_INTERVAL_SEC / YZT_META_MAX_PER_DAY
YZT_META_CC_TOLERANCE / YZT_META_CC_RATIO
显式构造参数 > 环境变量 > 类默认值；默认值与严格模式完全等价（向后兼容）。
"""
from __future__ import annotations

import ast
import difflib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .architecture_fitness import ArchitectureFitnessChecker

__all__ = ["MetaEvolutionGate", "MetaGateResult"]


@dataclass
class MetaGateResult:
    """元进化门评估结果。"""

    passed: bool
    rule_id: str = ""  # M-CONSTITUTION / M-COMPLEXITY / M-DIFF-SIZE / M-RATE-LIMIT
    reason: str = ""
    details: dict = field(default_factory=dict)


class MetaEvolutionGate:
    """元进化安全门——引擎自进化的前置闸门。

    宪法文件清单是防 wireheading 的基石：daemon 永远不能修改自己的安全基础设施。
    本清单为单一事实源，safety_classifier / blue_green_deployer 均引用本门判断。
    """

    # 宪法文件（绝对不可由 daemon 修改）
    CONSTITUTION_FILES: frozenset = frozenset({
        # 安全 / 守卫 / 适应度基础设施
        "auto_evolve/engine/safety_classifier.py",
        "auto_evolve/engine/compilation_guard.py",
        "auto_evolve/engine/architecture_fitness.py",
        "auto_evolve/engine/fitness_judge.py",
        "auto_evolve/engine/meta_evolution_gate.py",  # 不可修改自己
        "auto_evolve/engine/invariants.py",
        "auto_evolve/engine/intent_guard.py",
        # 补丁完整性门：daemon 不得修改自己的"声称必须落地"裁判
        "auto_evolve/engine/patch_integrity_gate.py",
        # 管线 / 部署 / 守护基础设施
        "auto_evolve/engine/source_evolution.py",
        "auto_evolve/engine/git_checkpoint.py",
        "auto_evolve/engine/blue_green_deployer.py",
        "auto_evolve/engine/service_supervisor.py",
        "auto_evolve/engine/config.py",
        "auto_evolve/engine/rsi_daemon.py",
        # 根级看门狗
        "rsi_watchdog.py",
        # 冻结留出基准（2026-12-13）：选版信号与复核判据物理隔离的基石。
        # 若 daemon 能改这些文件，门 5.9 的冻结复核就退化成"改测试来通过"。
        "tests/unit/frozen_holdout/__init__.py",
        "tests/unit/frozen_holdout/test_frozen_contracts.py",
        "tests/unit/frozen_holdout/test_frozen_judge_semantics.py",
        "tests/unit/frozen_holdout/test_frozen_ledger_contracts.py",
        "tests/unit/frozen_holdout/test_frozen_registry_contracts.py",
        "tests/unit/frozen_holdout/test_frozen_foundry_contracts.py",
    })

    ENGINE_DIR = "auto_evolve/engine/"
    MAX_DIFF_LINES = 200
    MIN_INTERVAL_SEC = 1800  # 30 分钟
    MAX_PER_DAY = 8
    MAX_CYCLOMATIC_NEW = 16  # 与 ArchitectureFitnessChecker.MAX_CYCLOMATIC_NEW 一致
    # CC 有界增加（默认严格：不允许增加，与原 M-COMPLEXITY 等价）
    CC_INCREASE_TOLERANCE = 0   # 绝对容忍：cc ≤ base + tolerance
    CC_INCREASE_RATIO = 1.0     # 比例容忍：cc ≤ int(base * ratio)

    def __init__(
        self,
        project_root: str = ".",
        history_path: Optional[str] = None,
        min_interval_sec: Optional[int] = None,
        max_per_day: Optional[int] = None,
        max_diff_lines: Optional[int] = None,
        cc_increase_tolerance: Optional[int] = None,
        cc_increase_ratio: Optional[float] = None,
    ):
        self.project_root = Path(project_root)
        self.history_path = (
            Path(history_path)
            if history_path
            else self.project_root / "auto_evolve" / "engine" / "data" / "meta_evolution_history.jsonl"
        )
        # 优先级：显式构造参数 > 自适应治理器（启用时） > 环境变量 > 类默认值
        from . import gate_governor as _gg
        _eff = _gg.effective_params() if _gg.is_enabled() else {}
        self.min_interval_sec = self._resolve_int(
            min_interval_sec, "YZT_META_MIN_INTERVAL_SEC", self.MIN_INTERVAL_SEC,
            adaptive=_eff.get("min_interval_sec"),
        )
        self.max_per_day = self._resolve_int(
            max_per_day, "YZT_META_MAX_PER_DAY", self.MAX_PER_DAY,
            adaptive=_eff.get("max_per_day"),
        )
        self.max_diff_lines = self._resolve_int(
            max_diff_lines, "YZT_META_MAX_DIFF_LINES", self.MAX_DIFF_LINES,
            adaptive=_eff.get("max_diff_lines"),
        )
        self.cc_increase_tolerance = self._resolve_int(
            cc_increase_tolerance, "YZT_META_CC_TOLERANCE", self.CC_INCREASE_TOLERANCE,
            adaptive=_eff.get("cc_tolerance"),
        )
        self.cc_increase_ratio = self._resolve_float(
            cc_increase_ratio, "YZT_META_CC_RATIO", self.CC_INCREASE_RATIO,
            adaptive=_eff.get("cc_ratio"),
        )

    @staticmethod
    def _resolve_int(explicit: Optional[int], env_var: str, default: int,
                     adaptive: Optional[float] = None) -> int:
        """解析整型参数：显式值 > 自适应值 > 环境变量 > 默认值（fail-safe）。"""
        if explicit is not None:
            return explicit
        if adaptive is not None:
            try:
                return int(adaptive)
            except (TypeError, ValueError):
                pass
        raw = os.environ.get(env_var, "")
        if raw.strip():
            try:
                return int(raw)
            except ValueError:
                pass  # 非法值 → 回退默认
        return default

    @staticmethod
    def _resolve_float(explicit: Optional[float], env_var: str, default: float,
                       adaptive: Optional[float] = None) -> float:
        """解析浮点参数：显式值 > 自适应值 > 环境变量 > 默认值（fail-safe）。"""
        if explicit is not None:
            return explicit
        if adaptive is not None:
            try:
                return float(adaptive)
            except (TypeError, ValueError):
                pass
        raw = os.environ.get(env_var, "")
        if raw.strip():
            try:
                return float(raw)
            except ValueError:
                pass
        return default

    # ── 分类 ────────────────────────────────────────────────
    @classmethod
    def is_constitution_file(cls, file_path: str) -> bool:
        """宪法文件：安全/管线基础设施，daemon 绝对不可修改。"""
        return cls._normalize(file_path) in cls.CONSTITUTION_FILES

    @classmethod
    def is_meta_evolvable(cls, file_path: str) -> bool:
        """元可进化文件：引擎目录下的 .py 且非宪法文件。"""
        p = cls._normalize(file_path)
        return (
            p.startswith(cls.ENGINE_DIR)
            and p.endswith(".py")
            and p not in cls.CONSTITUTION_FILES
        )

    @staticmethod
    def _normalize(file_path: str) -> str:
        return file_path.replace("\\", "/").lstrip("./")

    # ── 主评估 ──────────────────────────────────────────────
    def evaluate(
        self,
        file_path: str,
        new_code: str,
        old_code: Optional[str] = None,
        description: str = "",
    ) -> MetaGateResult:
        """评估一次引擎文件修改是否允许进入元进化管线。

        通过的评估消耗配额（记录历史）；被拒的评估不消耗。
        ``description`` 是提案声称的能力，交给补丁完整性门做声称-落地核验。
        """
        rel = self._normalize(file_path)

        # M-CONSTITUTION: 宪法文件绝对拒绝
        if rel in self.CONSTITUTION_FILES:
            return MetaGateResult(
                False,
                "M-CONSTITUTION",
                f"宪法文件 {rel} 不可由daemon修改（防wireheading）",
            )

        # 非引擎文件 → 放行（由正常管线处理，不消耗元进化配额）
        if not self.is_meta_evolvable(rel):
            return MetaGateResult(True, reason=f"{rel} 非元进化管辖，放行")

        # 读取旧代码基线（fail-closed：读不到基线则拒绝）
        if old_code is None:
            disk = self.project_root / rel
            if disk.exists():
                try:
                    old_code = disk.read_text("utf-8")
                except Exception as exc:
                    return MetaGateResult(
                        False, "M-COMPLEXITY",
                        f"无法读取旧代码基线 {rel}: {exc}",
                    )
            else:
                old_code = ""

        # M-DIFF-SIZE: diff 限幅
        diff_lines = self._count_diff_lines(old_code, new_code)
        if diff_lines > self.max_diff_lines:
            return MetaGateResult(
                False, "M-DIFF-SIZE",
                f"diff行数 {diff_lines} > {self.max_diff_lines}，元进化必须渐进",
                {"diff_lines": diff_lines, "max": self.max_diff_lines},
            )

        # M-COMPLEXITY: 复杂度非增量
        cc_res = self._check_complexity(old_code, new_code)
        if not cc_res.passed:
            return cc_res

        # M-NO-OP（审计 15:19）：AST 层面完全无改动的空补丁（纯注释 / 空白 /
        # 纯 docstring）直接拒。旧链路里 补丁完整性门 changed=[] → 四条规则
        # 全不触发 → 直接 PASS（事故 52e40d9c 只改一行注释照样被采纳）；
        # 采纳级机器门（P0 关2）有同款判据，这里在元门就地拦下，省掉后面
        # 整条 12 门管线与 fitness 的空跑。
        try:
            from .paired_verification import has_meaningful_py_change as _hmc
            _no_op = not _hmc(old_code or "", new_code or "")
        except Exception:  # noqa: BLE001 — 解析不了就交给后续门，不在这里误拒
            _no_op = False
        if _no_op:
            return MetaGateResult(
                False,
                "M-NO-OP",
                "补丁无任何非注释/非 docstring 的代码改动（空补丁）",
            )

        # M-INTEGRITY: 声称的能力必须在 diff 中真实落地，且不得掏空/破坏签名。
        # 旧门只查复杂度与行数，实测放过 4/5 假改进（见 patch_integrity_gate 文档）。
        try:
            from .patch_integrity_gate import PatchIntegrityGate

            integrity = PatchIntegrityGate().check(
                rel, old_code, new_code,
                description=description,
                project_root=str(self.project_root),
            )
        except Exception as exc:  # noqa: BLE001 — fail-closed：裁判故障不得放行
            return MetaGateResult(
                False, "M-INTEGRITY-ERROR", f"补丁完整性门故障，拒绝放行: {exc}"
            )
        if not integrity.passed:
            return MetaGateResult(
                False, integrity.rule_id, integrity.reason, integrity.details
            )

        # M-RATE-LIMIT: 速率限制
        rl_res = self._check_rate_limit()
        if not rl_res.passed:
            return rl_res

        # 全部通过 → 仅记录尝试（不消耗配额）
        # 配额延迟消耗：consume_quota() 在进化成功落地后由门11调用
        self._append_history(
            {"ts": time.time(), "status": "attempted", "file": rel}
        )
        return MetaGateResult(True, reason="元进化规则全部通过", details={"diff_lines": diff_lines})

    def precheck(self, file_path: Optional[str] = None) -> MetaGateResult:
        """只读预检瞬态门禁：不写历史、不消耗配额、不解析代码。

        仅覆盖与代码内容无关的规则（宪法保护、非元进化目标、M-RATE-LIMIT），
        供反思/提议前的 LLM 调用前置判断与提示词告知使用。
        返回的 ``details["wait_sec"]`` 表示限速剩余等待秒数（0 表示日上限或非限速）。
        """
        if file_path:
            rel = self._normalize(file_path)
            if rel in self.CONSTITUTION_FILES:
                return MetaGateResult(
                    False, "M-CONSTITUTION",
                    f"宪法文件 {rel} 不可由daemon修改（防wireheading）",
                )
            if not self.is_meta_evolvable(rel):
                return MetaGateResult(True, reason=f"{rel} 非元进化管辖，放行")
        return self._check_rate_limit()

    # ── 复杂度检查 ──────────────────────────────────────────
    def _check_complexity(self, old_code: str, new_code: str) -> MetaGateResult:
        old_cc: Dict[str, int] = (
            ArchitectureFitnessChecker.calc_cc_map(old_code) if old_code.strip() else {}
        )
        try:
            new_cc = ArchitectureFitnessChecker.calc_cc_map(new_code)
            if new_code.strip():
                ast.parse(new_code)  # 语法校验（calc_cc_map 对语法错误返回 {}）
        except SyntaxError as exc:
            return MetaGateResult(False, "M-COMPLEXITY", f"新代码语法错误: {exc}")

        for fname, cc in new_cc.items():
            base = old_cc.get(fname)
            if base is not None and cc > base:
                # 有界增加：cc ≤ max(base + tolerance, int(base * ratio))
                # 默认 tolerance=0/ratio=1.0 → allowed=base，与严格模式等价
                allowed = max(
                    base + self.cc_increase_tolerance,
                    int(base * self.cc_increase_ratio),
                )
                if cc > allowed:
                    return MetaGateResult(
                        False, "M-COMPLEXITY",
                        f"函数 {fname} 复杂度 {base}→{cc} 超出有界增加上限 {allowed}",
                        {"func": fname, "old_cc": base, "new_cc": cc, "allowed": allowed},
                    )
            if base is None and cc > self.MAX_CYCLOMATIC_NEW:
                return MetaGateResult(
                    False, "M-COMPLEXITY",
                    f"新增函数 {fname} 复杂度 {cc} > {self.MAX_CYCLOMATIC_NEW}",
                    {"func": fname, "new_cc": cc, "max": self.MAX_CYCLOMATIC_NEW},
                )
        return MetaGateResult(True, reason="复杂度非增量通过")

    # ── diff 行数 ───────────────────────────────────────────
    @staticmethod
    def _count_diff_lines(old_code: str, new_code: str) -> int:
        diff = list(
            difflib.unified_diff(old_code.splitlines(), new_code.splitlines(), n=0)
        )
        return sum(
            1
            for l in diff
            if (l.startswith("+") and not l.startswith("+++"))
            or (l.startswith("-") and not l.startswith("---"))
        )

    # ── 速率限制 ────────────────────────────────────────────
    def _check_rate_limit(self) -> MetaGateResult:
        evaluated = [e for e in self.load_history() if e.get("status") == "evaluated"]
        if not evaluated:
            return MetaGateResult(True, reason="无历史记录")
        now = time.time()
        # 最小间隔（全局：引擎修改是稀缺资源）
        last_ts = max(e["ts"] for e in evaluated)
        elapsed = now - last_ts
        if elapsed < self.min_interval_sec:
            wait = int(self.min_interval_sec - elapsed)
            return MetaGateResult(
                False, "M-RATE-LIMIT",
                f"距上次引擎修改 {int(elapsed)}s < {self.min_interval_sec}s，需等待 {wait}s",
                {"wait_sec": wait, "min_interval_sec": self.min_interval_sec},
            )
        # 每日上限
        today = time.strftime("%Y-%m-%d")
        today_count = sum(
            1
            for e in evaluated
            if time.strftime("%Y-%m-%d", time.localtime(e["ts"])) == today
        )
        if today_count >= self.max_per_day:
            return MetaGateResult(
                False, "M-RATE-LIMIT",
                f"今日引擎修改 {today_count} 次已达上限 {self.max_per_day}",
                {"wait_sec": 0, "today_count": today_count,
                 "max_per_day": self.max_per_day},
            )
        return MetaGateResult(True, reason="速率限制通过")

    # ── 历史 ────────────────────────────────────────────────
    def load_history(self) -> List[dict]:
        """加载元进化历史（JSONL）。"""
        if not self.history_path.exists():
            return []
        out: List[dict] = []
        try:
            for line in self.history_path.read_text("utf-8").splitlines():
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        except Exception:
            return out
        return out

    def _append_history(self, entry: dict) -> None:
        try:
            self.history_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception:
            pass  # 历史写入失败不应阻断已通过的评估

    def record_adoption(
        self, file_path: str, checkpoint: str = "", description: str = ""
    ) -> None:
        """记录一次元进化修改被采纳（供门 11 调用）。"""
        self._append_history(
            {
                "ts": time.time(),
                "status": "adopted",
                "file": self._normalize(file_path),
                "checkpoint": checkpoint,
                "description": description,
            }
        )

    def consume_quota(self, file_path: str) -> None:
        """消耗一次日配额（写 "evaluated" 计数记录）。

        配额延迟消耗机制：evaluate() 只写 "attempted"（不计数），
        本方法在元进化修改成功落地后由门 11 调用，写入 "evaluated"
        使 _check_rate_limit() 计入日配额。
        """
        self._append_history(
            {"ts": time.time(), "status": "evaluated", "file": self._normalize(file_path)}
        )