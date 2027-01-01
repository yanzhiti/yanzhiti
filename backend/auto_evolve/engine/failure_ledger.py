"""FailureLedger —— 进化失败的知识账本（阶段 2，2026-12-07）。

**要解决的问题**（实测事故）：
进化系统在导师目标「真删除 ``json_parser.py::_try_llm_repair_layer``」上
连续重试 **104 次**、跨 3 天，每次都用"掏空方法体"这同一个招数。
每一���都被门 3.13 正确拦下并回滚 —— **但系统里查不到"这条路走过
104 次"的任何证据**。于是下一轮仍然可以原样再提一次。

根因是**记账的粒度不对**：
- ``evo_state.ineffective_targets`` 按 ``(action_type, target)`` 二元组记账，
  而"掏空"与"真删除"的 action_type **相同**（都是 ``improve_own_code``）
  → 真删除方案也被连带阻断；
- 门禁拦截后的**回滚不进账本** → 硬门拦了 104 次，系统一无所知；
- **没有任何策略级失败记忆** → 没有"这个改法已被证明无效，别再提了"，
  也没有"第 N 次失败后必须换策略"的升级规则。

**本模块提供什么**：
一条 **失败指纹**（target + 动作指纹 + 拒绝理由类别）→ 计数 + 首次/最近时间。
计数本身就构成"这条路走过 N 次"的证据，配合 :meth:`FailureLedger.should_escalate`
实现"连续失败 N 次后强制换策略类别"。

**为什么放在独立文件**：账本是**跨轮持久状态**，与进化循环的其它状态
（``evo_state`` 记动作信用、``archive`` 记提案树）职责不同 ——
``evo_state`` 记"这个动作有没有用"，本模块记"这条路 we've 走过几次、为什么死的"。

设计约束（沿用项目既有铁律）：
- **append-only**：失败记录只追加，不改写 —— 证据要可回溯；
- **永不抛异常**：账本故障不得影响进化主流程；
- **无 git 依赖**：纯文件账本，避免与常驻自进化循环的 git 提交互相干扰。
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.failure_ledger")

#: 账本文件名（放在进化状态同目录）
LEDGER_FILENAME = "evolution_failure_ledger.jsonl"

#: 拒绝理由 → 类别映射。键是理由里的特征子串（小写匹配）。
#:
#: **为什么要分类**：原始拒绝理由是一整句话（"掏空/假删除检查失败: ..."），
#: 直接用它做键会因为参数不同而产生上千个几乎相同的键，统计不出
#: "这类失败发生过几次"。归类后才能回答"掏空类失败发生过 N 次"。
REASON_CATEGORIES: tuple[tuple[str, str], ...] = (
    # 外科编辑空产出（single_shot:empty;per_member:empty）—— 无有效 diff，
    # 与门禁拒绝不同，必须单独归类才能做持久死路冷却。
    ("无有效产出", "empty_output"),
    ("empty_output", "empty_output"),
    # 门 3.13 —— 掏空 / 假删除。
    # ⚠️ 顺序要紧：门 3.13 的文案是"掏空/假删除检查失败: ..."，两种形态
    # 共用同一前缀。故先判**更具体的**信号（"仍存在"/"必须删除"→假删除），
    # 再判"掏空"→掏空。否则假删除会被归成掏空，统计出错。
    ("仍存在", "fake_deletion"),
    ("必须删除", "fake_deletion"),
    ("要求删除", "fake_deletion"),
    ("目标文件已成功修改", "mentor_deletion"),
    ("掏空", "hollowing"),
    ("假删除", "fake_deletion"),
    # 门 3.12 —— 新增符号无消费者
    ("死代码", "dead_code"),
    ("消费者", "dead_code"),
    # 门 3.10 —— 能力空心化
    ("空心化", "capability_hollowing"),
    # 门 3.7 —— 函数体完整性
    ("函数体完整性", "hollow_body"),
    # 门 3.9 —— 结构退化
    ("结构退化", "structural_degradation"),
    # 导师删除硬门
    ("导师删除", "mentor_deletion"),
    # 内容保全 / 未定义符号
    ("内容保全", "content_preservation"),
    ("未定义符号", "undefined_symbol"),
    # 真 fitness
    ("fitness", "fitness"),
    ("退化", "regression"),
    # 幻觉目标
    ("不存在", "nonexistent_target"),
    # 通用
    ("超时", "timeout"),
    ("失败", "generic_failure"),
)

#: 动作类型 → 策略类别。**策略类别是"换招"的粒度**：
#: 同一策略类别下的失败重试无意义，必须换类别。
#:
#: 2026-12-07 实测事故：掏空与真删除的 action_type 都是 ``improve_own_code``，
#: 若按 action_type 判重，真删除方案会被连带拉黑 —— 所以这里用**更细的
#: 策略类别**，让"掏空"与"真删除"落到不同类别。
#:
#: ⚠️ ``improve_own_code``（agent 自主改源码）与 ``modify_source_diff``
#: （带精确 diff 的外科式修改）**必须分开**：前者是"让弱模型自己想改法"，
#: 后者是"按指令执行指定 diff"。实测 104 次重试用的是前者，而唯一成功的
#: 那次用的是后者 —— 把两者混为一谈会让"换招"判断失灵。
ACTION_STRATEGIES: dict[str, str] = {
    "improve_own_code": "agent_code_edit",
    # 兜底推断出的 ``code_edit`` 必须与 ``improve_own_code`` 归到同一策略
    # 类别。2026-12-08 生产账本实测：25 条 agent_dev 后台大改进失败全被
    # `_record_failure` 从自由文本描述推断成 ``code_edit``（描述里不含任何
    # 已知动作关键字），而主循环闸门用 ``improve_own_code``→``agent_code_edit``
    # 查询 → 策略名对不上，账本写了却读不到（同一目标 auto_integrate.py
    # 连败 15 次仍反复触发）。两者都是"agent 自主改源码"，归同类后闸门
    # 与提示注入才能一致地看到这些失败。
    "code_edit": "agent_code_edit",
    "modify_source": "surgical_code_edit",
    "modify_source_diff": "surgical_code_edit",
    "create_skill": "skill_authoring",
    "update_prompt": "prompt_tuning",
    "update_config": "config_tweak",
    "add_retry_rule": "resilience",
    "enhance_observation": "observation",
}

#: 从拒绝理由里抽取"动作指纹"的正则 —— 抓出具体改了哪个符号/文件，
#: 让"掏空 A 方法"与"掏空 B 方法"落到不同的指纹。
#:
#: ⚠️ 第一条必须允许**带扩展名的文件路径**在左侧（``json_parser.py::bar``），
#: 否则左侧含点号就不匹配 → 符号名整个丢失（实测：抽出的是
#: "json_parser.py" 而不是 "json_parser.py::_try_llm_repair_layer"）。
_FINGERPRINT_PATTERNS = (
    re.compile(
        r"([A-Za-z0-9_./-]*[A-Za-z0-9_-]\.[A-Za-z0-9]+)\s*::\s*([A-Za-z_][A-Za-z0-9_]{2,})"
    ),
    re.compile(r"([A-Za-z_][A-Za-z0-9_]{2,})\s*::\s*([A-Za-z_][A-Za-z0-9_]{2,})"),
    re.compile(r"def\s+([A-Za-z_][A-Za-z0-9_]{2,})"),
    re.compile(r"([A-Za-z_][A-Za-z0-9_]{2,})\s*\(\s*self"),
    re.compile(r"([A-Za-z0-9_./-]+\.py)"),
)


def classify_reason(reason: str) -> str:
    """把拒绝理由归类。

    Args:
        reason: 原始拒绝理由（可能是整句中文）

    Returns:
        类别标识；无匹配时返回 ``"other"``
    """
    if not reason:
        return "other"
    low = reason.lower()
    for needle, category in REASON_CATEGORIES:
        if needle.lower() in low:
            return category
    return "other"


def action_fingerprint(action: str, target: str, reason: str = "") -> str:
    """计算**动作指纹**：这次尝试到底动了什么。

    组成：``策略类别 | 目标 | 关键符号 | 拒绝类别``

    关键符号从理由文本里抽取（``foo.py::bar`` / ``def bar`` / ``bar(self)``）。
    抽取不到时用目标本身兜底。

    这样"掏空 ``json_parser.py`` 的 ``_try_llm_repair_layer``"与
    "掏空 ``retry_policy.py`` 的 ``_backoff``"是**不同指纹**，
    前者被拒不会牵连后者；而同一个指纹反复出现就说明"这条路走过 N 次"。
    """
    if not action and not target and not reason:
        return ""
    strategy = ACTION_STRATEGIES.get(action, action or "unknown")
    symbols: list[str] = []
    for pat in _FINGERPRINT_PATTERNS:
        for m in pat.findall(reason or ""):
            if isinstance(m, tuple):
                # 分组捕获（如 ``foo.py::bar``）—— 必须整体保留，
                # 否则 "json_parser.py::_try_llm_repair_layer" 会被拆成
                # "json_parser.py"，丢掉最关键的符号名。
                joined = "::".join(x for x in m if x)
                if joined:
                    symbols.append(joined)
            else:
                symbols.append(m)
    # 去重且保持顺序
    seen: set[str] = set()
    ordered: list[str] = []
    for s in symbols:
        if s and s not in seen:
            seen.add(s)
            ordered.append(s)
    symbol_part = ",".join(ordered[:3]) if ordered else ""
    category = classify_reason(reason)
    return f"{strategy}|{target}|{symbol_part}|{category}"


class FailureLedger:
    """进化失败账本：append-only 的失败指纹计数与查询。

    用法：
        ledger = FailureLedger(data_dir)
        fp = ledger.record(target=..., action=..., reason=...)
        if ledger.should_escalate(target=..., max_attempts=3):
            ...  # 强制换策略
    """

    def __init__(self, data_dir: str) -> None:
        self.data_dir = data_dir
        self.path = os.path.join(data_dir, LEDGER_FILENAME)
        self._records: list[dict] = []
        self._load()

    # ── 持久化 ─────────────────────────────────────────────
    def _load(self) -> None:
        """加载历史失败记录（损坏行跳过，不抛异常）。"""
        self._records = []
        if not os.path.exists(self.path):
            return
        try:
            with open(self.path, "r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    if isinstance(item, dict):
                        self._records.append(item)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FailureLedger] 加载失败（忽略）: %s", exc)

    def _append(self, record: dict) -> None:
        try:
            os.makedirs(self.data_dir, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, ensure_ascii=False) + "\n")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FailureLedger] 落盘失败（不影响进化）: %s", exc)

    # ── 写入 ───────────────────────────────────────────────
    def record(
        self,
        target: str,
        action: str,
        reason: str,
        round_no: Optional[int] = None,
        extra: Optional[dict] = None,
    ) -> str:
        """记一次失败，返回动作指纹。

        **永不抛异常** —— 账本故障不得阻断进化主流程。

        Args:
            target: 目标文件/符号
            action: 动作类型（如 ``improve_own_code``）
            reason: 拒绝理由（门禁返回的原文）
            round_no: 进化轮次
            extra: 附加信息（如提案名、gate 名称）

        Returns:
            动作指纹字符串
        """
        try:
            fp = action_fingerprint(action, target, reason)
            rec = {
                "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "round": round_no,
                "target": target,
                "action": action,
                "strategy": ACTION_STRATEGIES.get(action, action or "unknown"),
                "category": classify_reason(reason),
                "reason": (reason or "")[:400],
                "fingerprint": fp,
            }
            if extra:
                rec["extra"] = extra
            self._records.append(rec)
            self._append(rec)
            logger.info(
                "[FailureLedger] 记录失败: fp=%s（目标 %s 已失败 %d 次）",
                fp, target, self.count(fp),
            )
            return fp
        except Exception as exc:  # noqa: BLE001
            logger.warning("[FailureLedger] 记录失败（忽略）: %s", exc)
            return ""

    # ── 查询 ───────────────────────────────────────────────
    def count(self, fingerprint: str) -> int:
        """某个动作指纹累计失败次数。"""
        if not fingerprint:
            return 0
        return sum(
            1 for r in self._records
            if r.get("fingerprint") == fingerprint
        )

    def target_count(self, target: str) -> int:
        """某目标累计失败次数（跨所有策略）。"""
        if not target:
            return 0
        return sum(1 for r in self._records if r.get("target") == target)

    def strategy_counts(self, target: str) -> dict[str, int]:
        """某目标下各**策略类别**的失败次数。

        「换招」判断的依据：若某一类别已失败多次而其它类别为 0，
        说明一直在用同一招 —— 应强制换类别。
        """
        out: dict[str, int] = {}
        for r in self._records:
            if r.get("target") != target:
                continue
            s = str(r.get("strategy", "unknown"))
            out[s] = out.get(s, 0) + 1
        return out

    def category_counts(self, target: str) -> dict[str, int]:
        """某目标下各**拒绝类别**的失败次数。"""
        out: dict[str, int] = {}
        for r in self._records:
            if r.get("target") != target:
                continue
            c = str(r.get("category", "other"))
            out[c] = out.get(c, 0) + 1
        return out

    def should_escalate(
        self, target: str, action: str, max_attempts: int = 3,
    ) -> bool:
        """是否应当**强制换策略**。

        判据（阶段 2.3，2026-12-07）：
        同一目标 + 同一策略类别连续失败达到 ``max_attempts`` 次
        → 必须换招。

        **为什么是"同一策略类别"而不是"同一目标"**：同一目标下换招是
        正常的（先试 A 方案失败，再试 B 方案）；只有**连续用同一招**
        才是空转。实测事故正是如此：104 次全是"掏空"这一招。

        Args:
            target: 目标
            action: 本次准备使用的动作类型
            max_attempts: 阈值（默认 3）

        Returns:
            True → 必须换策略类别
        """
        try:
            strategy = ACTION_STRATEGIES.get(action, action or "unknown")
            counts = self.strategy_counts(target)
            return counts.get(strategy, 0) >= max_attempts
        except Exception:  # noqa: BLE001
            return False

    def known_strategies(self, target: str) -> list[str]:
        """某目标下已失败过的策略类别（供提示注入与换招选择）。"""
        return sorted(self.strategy_counts(target).keys())

    def recent(self, limit: int = 10) -> list[dict]:
        """最近若干条失败记录。"""
        return self._records[-limit:]

    def summary(self) -> dict:
        """账本概览（用于仪表盘与诊断）。"""
        by_cat: dict[str, int] = {}
        by_target: dict[str, int] = {}
        for r in self._records:
            by_cat[str(r.get("category", "other"))] = (
                by_cat.get(str(r.get("category", "other")), 0) + 1
            )
            t = str(r.get("target", ""))
            by_target[t] = by_target.get(t, 0) + 1
        top = sorted(by_target.items(), key=lambda kv: -kv[1])[:10]
        return {
            "total": len(self._records),
            "by_category": by_cat,
            "top_targets": top,
            "path": self.path,
        }
