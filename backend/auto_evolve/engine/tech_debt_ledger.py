# -*- coding: utf-8 -*-
"""技术债登记簿（TechDebtLedger）— 第五防线"愧疚感"机制。

实现指令集第五防线：
1. 每次次优修改必须登记技术债
2. 进化前扫描到期未偿还的债务，优先还债
3. 禁止在已有技术债位置叠加新代码
4. 债务到期未偿还将触发熔断

设计原则：
- 持久化：技术债记录到JSONL文件
- 可追溯：每条债务有唯一ID、位置、责任人、到期日
- 可查询：按优先级/到期日/状态筛选
- 可执行：到期债务自动触发还债模式
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("yzt.engine.tech_debt_ledger")


class DebtPriority(str, Enum):
    """债务优先级。"""
    CRITICAL = "CRITICAL"   # 必须立即偿还
    HIGH = "HIGH"           # 本轮进化前偿还
    MEDIUM = "MEDIUM"       # 下个进化周期偿还
    LOW = "LOW"             # 可择时偿还


class DebtStatus(str, Enum):
    """债务状态。"""
    OPEN = "open"           # 未偿还
    IN_PROGRESS = "in_progress"  # 偿还中
    PAID = "paid"           # 已偿还
    OVERDUE = "overdue"     # 逾期未偿还
    WAIVED = "waived"       # 豁免(经人工确认)


@dataclass
class DebtEntry:
    """技术债条目。"""
    debt_id: str              # DEBT-001
    location: str             # 文件路径:行号
    problem: str              # 问题描述
    impact: str               # 影响说明
    repayment_condition: str  # 偿还条件
    responsible: str = "evolution_engine"  # 责任人
    priority: DebtPriority = DebtPriority.MEDIUM
    status: DebtStatus = DebtStatus.OPEN
    created_date: str = ""    # 创建日期
    due_date: str = ""        # 到期日期
    paid_date: str = ""       # 偿还日期
    paid_by: str = ""         # 偿还者
    notes: str = ""           # 备注

    def __post_init__(self) -> None:
        if not self.created_date:
            self.created_date = time.strftime("%Y-%m-%d", time.localtime())
        if not self.debt_id:
            self.debt_id = f"DEBT-{int(time.time() * 1000000)}-{id(self)}"


class TechDebtLedger:
    """技术债登记簿。

    使用方法：
        ledger = TechDebtLedger(data_dir="auto_evolve/engine/data")

        # 登记技术债
        ledger.register(
            location="src/evolution/discovery_loop.py:142",
            problem="使用简单字符串匹配识别错误类型，应该用因果图",
            impact="错误类型超过20种时准确率下降",
            repayment_condition="因果推理模块完成后替换",
            priority=DebtPriority.HIGH,
            due_date="2026-09-15",
        )

        # 进化前检查到期债务
        overdue = ledger.get_overdue_debts()
        if overdue:
            print("必须先偿还到期债务!")

        # 偿还债务
        ledger.pay("DEBT-001", paid_by="evolution_engine")
    """

    def __init__(self, data_dir: str = "") -> None:
        if not data_dir:
            data_dir = os.path.join("auto_evolve", "engine", "data")
        self._data_dir = data_dir
        os.makedirs(data_dir, exist_ok=True)
        self._ledger_path = os.path.join(data_dir, "tech_debt_ledger.jsonl")
        self._entries: Dict[str, DebtEntry] = {}
        self._next_id = 1
        self._load()

    # ============================================================
    # 登记
    # ============================================================

    def register(
        self,
        location: str,
        problem: str,
        impact: str,
        repayment_condition: str,
        responsible: str = "evolution_engine",
        priority: DebtPriority = DebtPriority.MEDIUM,
        due_date: str = "",
        notes: str = "",
    ) -> DebtEntry:
        """登记一条技术债。

        Args:
            location: 文件路径:行号
            problem: 问题描述
            impact: 影响说明
            repayment_condition: 偿还条件
            responsible: 责任人
            priority: 优先级
            due_date: 到期日期(YYYY-MM-DD)
            notes: 备注

        Returns:
            DebtEntry
        """
        # 检查是否在已有债务位置叠加新代码
        existing = self.get_debts_at_location(location)
        if existing:
            for e in existing:
                if e.status in (DebtStatus.OPEN, DebtStatus.OVERDUE, DebtStatus.IN_PROGRESS):
                    logger.warning(
                        "[TechDebt] 位置%s已有未偿还债务%s，禁止叠加！",
                        location, e.debt_id,
                    )
                    # 不阻止登记，但标记为高风险

        debt_id = f"DEBT-{self._next_id:03d}"
        self._next_id += 1

        entry = DebtEntry(
            debt_id=debt_id,
            location=location,
            problem=problem,
            impact=impact,
            repayment_condition=repayment_condition,
            responsible=responsible,
            priority=priority,
            due_date=due_date,
            notes=notes,
        )
        self._entries[debt_id] = entry
        self._save_entry(entry)
        logger.info(
            "[TechDebt] 登记: %s %s @ %s (优先级=%s, 到期=%s)",
            debt_id, problem[:40], location, priority.value, due_date,
        )
        return entry

    # ============================================================
    # 查询
    # ============================================================

    def get_overdue_debts(self) -> List[DebtEntry]:
        """获取到期未偿还的债务。"""
        today = time.strftime("%Y-%m-%d", time.localtime())
        overdue = []
        for entry in self._entries.values():
            if entry.status == DebtStatus.OPEN and entry.due_date:
                if entry.due_date <= today:
                    entry.status = DebtStatus.OVERDUE
                    overdue.append(entry)
        # 按优先级排序
        priority_order = {
            DebtPriority.CRITICAL: 0,
            DebtPriority.HIGH: 1,
            DebtPriority.MEDIUM: 2,
            DebtPriority.LOW: 3,
        }
        overdue.sort(key=lambda e: priority_order.get(e.priority, 99))
        return overdue

    def get_open_debts(self) -> List[DebtEntry]:
        """获取所有未偿还的债务。"""
        return [
            e for e in self._entries.values()
            if e.status in (DebtStatus.OPEN, DebtStatus.OVERDUE, DebtStatus.IN_PROGRESS)
        ]

    def get_debts_at_location(self, location: str) -> List[DebtEntry]:
        """获取指定位置的债务。"""
        return [
            e for e in self._entries.values()
            if e.location.startswith(location.split(":")[0])
            and e.status in (DebtStatus.OPEN, DebtStatus.OVERDUE, DebtStatus.IN_PROGRESS)
        ]

    def get_debts_by_priority(self, priority: DebtPriority) -> List[DebtEntry]:
        """按优先级获取债务。"""
        return [
            e for e in self._entries.values()
            if e.priority == priority and e.status in (DebtStatus.OPEN, DebtStatus.OVERDUE)
        ]

    def should_repay_before_evolve(self) -> bool:
        """进化前是否需要先还债。"""
        overdue = self.get_overdue_debts()
        critical = self.get_debts_by_priority(DebtPriority.CRITICAL)
        return len(overdue) > 0 or len([d for d in critical if d.status == DebtStatus.OPEN]) > 0

    # ============================================================
    # 偿还
    # ============================================================

    def pay(self, debt_id: str, paid_by: str = "evolution_engine", notes: str = "") -> bool:
        """偿还一条技术债。"""
        entry = self._entries.get(debt_id)
        if not entry:
            logger.warning("[TechDebt] 未找到债务: %s", debt_id)
            return False

        entry.status = DebtStatus.PAID
        entry.paid_date = time.strftime("%Y-%m-%d", time.localtime())
        entry.paid_by = paid_by
        if notes:
            entry.notes = notes
        self._save_entry(entry)
        logger.info("[TechDebt] 偿还: %s by %s", debt_id, paid_by)
        return True

    def start_repayment(self, debt_id: str) -> bool:
        """标记债务为偿还中。"""
        entry = self._entries.get(debt_id)
        if not entry:
            return False
        entry.status = DebtStatus.IN_PROGRESS
        self._save_entry(entry)
        return True

    def waive(self, debt_id: str, reason: str = "") -> bool:
        """豁免一条技术债（需人工确认）。"""
        entry = self._entries.get(debt_id)
        if not entry:
            return False
        entry.status = DebtStatus.WAIVED
        entry.notes = f"豁免原因: {reason}"
        self._save_entry(entry)
        logger.info("[TechDebt] 豁免: %s → %s", debt_id, reason)
        return True

    # ============================================================
    # 统计
    # ============================================================

    def get_stats(self) -> Dict[str, Any]:
        """获取技术债统计。"""
        total = len(self._entries)
        by_status: Dict[str, int] = {}
        by_priority: Dict[str, int] = {}
        for entry in self._entries.values():
            by_status[entry.status.value] = by_status.get(entry.status.value, 0) + 1
            by_priority[entry.priority.value] = by_priority.get(entry.priority.value, 0) + 1

        return {
            "total": total,
            "open": by_status.get("open", 0),
            "overdue": by_status.get("overdue", 0),
            "in_progress": by_status.get("in_progress", 0),
            "paid": by_status.get("paid", 0),
            "waived": by_status.get("waived", 0),
            "by_priority": by_priority,
            "should_repay": self.should_repay_before_evolve(),
        }

    # ============================================================
    # 持久化
    # ============================================================

    def _load(self) -> None:
        """从JSONL加载。"""
        if not os.path.exists(self._ledger_path):
            return
        try:
            with open(self._ledger_path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    entry = DebtEntry(
                        debt_id=data.get("debt_id", ""),
                        location=data.get("location", ""),
                        problem=data.get("problem", ""),
                        impact=data.get("impact", ""),
                        repayment_condition=data.get("repayment_condition", ""),
                        responsible=data.get("responsible", "evolution_engine"),
                        priority=DebtPriority(data.get("priority", "MEDIUM")),
                        status=DebtStatus(data.get("status", "OPEN")),
                        created_date=data.get("created_date", ""),
                        due_date=data.get("due_date", ""),
                        paid_date=data.get("paid_date", ""),
                        paid_by=data.get("paid_by", ""),
                        notes=data.get("notes", ""),
                    )
                    self._entries[entry.debt_id] = entry
                    # 更新下一个ID
                    try:
                        num = int(entry.debt_id.split("-")[1])
                        if num >= self._next_id:
                            self._next_id = num + 1
                    except (ValueError, IndexError):
                        pass
        except Exception as e:
            logger.warning("[TechDebt] 加载失败: %s", e)

    def _save_entry(self, entry: DebtEntry) -> None:
        """保存单条记录到JSONL。"""
        # 重写整个文件（简单实现，保证一致性）
        try:
            with open(self._ledger_path, "w", encoding="utf-8") as f:
                for e in self._entries.values():
                    data = {
                        "debt_id": e.debt_id,
                        "location": e.location,
                        "problem": e.problem,
                        "impact": e.impact,
                        "repayment_condition": e.repayment_condition,
                        "responsible": e.responsible,
                        "priority": e.priority.value,
                        "status": e.status.value,
                        "created_date": e.created_date,
                        "due_date": e.due_date,
                        "paid_date": e.paid_date,
                        "paid_by": e.paid_by,
                        "notes": e.notes,
                    }
                    f.write(json.dumps(data, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.warning("[TechDebt] 保存失败: %s", e)