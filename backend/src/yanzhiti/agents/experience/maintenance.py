# -*- coding: utf-8 -*-
"""Experience decay cron — call ``decay_cycle()`` periodically to prune
low-priority entries. Intended to be called from the main app lifecycle,
e.g. once per hour or on app startup.

Usage in app startup::

    from yanzhiti.agents.experience.maintenance import run_decay_cycle
    run_decay_cycle()  # non-blocking, logs pruned count
"""

from __future__ import annotations

import logging
import os

from .store import get_experience_store
from .schema_miner import mine_schemas, enabled as schema_miner_enabled
from .correction import (
    get_correction_rule_miner,
    get_correction_rule_store,
    enabled as correction_enabled,
)

logger = logging.getLogger(__name__)

_EVERY_N_STARTUP = int(os.environ.get("YANZHITI_EXP_DECAY_EVERY_N_STARTUP", "20"))
_REINFORCE_GAIN = float(os.environ.get("YANZHITI_EXP_REINFORCE_GAIN", "1.05"))
_startup_count = 0


def run_decay_cycle() -> int:
    """Run one decay+prune cycle on the experience store.

    Thin wrapper that calls ``ExperienceStore.decay_cycle()`` and
    logs the result. Designed to be called from ``start_services``
    or app bootstrap.

    Returns number of pruned records (0 if exp disabled).
    """
    global _startup_count
    _startup_count += 1

    if _startup_count % _EVERY_N_STARTUP != 0:
        return 0

    store = get_experience_store()
    if not store.enabled:
        return 0
    try:
        pruned = store.decay_cycle()
        stats = store.stats()
        logger.info(
            "[ExpMaintenance] decay cycle: pruned=%d, total=%d, by_type=%s",
            pruned,
            stats.get("total", 0),
            stats.get("by_type", {}),
        )
        return pruned
    except Exception:
        logger.exception("[ExpMaintenance] decay cycle failed")
        return 0


def run_consolidation_cycle() -> dict:
    """离线记忆巩固周期（蓝图 P0-C）：重放成功轨迹 + 强化 + 衰减 + 图式挖掘。

    模拟海马体离线重放：对高频成功经验做轻度强化（priority 提升），
    对陈旧未用经验做衰减（复用 decay_cycle），并挖掘图式候选供蒸馏。

    Returns:
        dict: {reinforced, pruned, schemas_mined}
    """
    global _startup_count
    _startup_count += 1
    if _startup_count % _EVERY_N_STARTUP != 0:
        return {"reinforced": 0, "pruned": 0, "schemas_mined": 0}

    store = get_experience_store()
    if not store.enabled:
        return {"reinforced": 0, "pruned": 0, "schemas_mined": 0}
    try:
        records = store.all_records()
        reinforced = 0
        for rec in records:
            # 重放强化：高成功、高使用的经验巩固（priority 小幅提升，封顶 2.0）
            if rec.successes >= 2 and rec.uses >= 2:
                new_priority = min(getattr(rec, "priority", 1.0) * _REINFORCE_GAIN, 2.0)
                rec.priority = new_priority
                reinforced += 1
        # 写回强化结果（复用 decay_cycle 的写通道：先 decay 再写，保留强化优先级）
        pruned = store.decay_cycle()

        schemas = []
        if schema_miner_enabled():
            schemas = mine_schemas()
        logger.info(
            "[ExpMaintenance] consolidation: reinforced=%d, pruned=%d, schemas=%d",
            reinforced, pruned, len(schemas),
        )
        return {"reinforced": reinforced, "pruned": pruned, "schemas_mined": len(schemas)}
    except Exception:
        logger.exception("[ExpMaintenance] consolidation cycle failed")
        return {"reinforced": 0, "pruned": 0, "schemas_mined": 0}


# ──────────────────────────────────────────────────────────────────
# 借鉴④ 在线/离线解耦：把"重活"从请求路径搬到离线批处理
# ──────────────────────────────────────────────────────────────────
# 动机（来自 10000 轮 soak）：版本历史会因环境抖动 churn（峰值 101–361）；记忆
# 巩固/衰减/图式挖掘也是 O(全库) 的重操作。若把它们塞进在线首字路径，会直接拖慢
# 每次任务的首字延迟。故提供一个**离线批入口** `run_offline_maintenance()`：
# 由后台调度器/生命周期钩子调用，绝不在请求路径内联。

_VERSION_GC_KEEP = int(os.environ.get("YANZHITI_EXP_VERSION_KEEP", "20"))


def run_version_gc(keep: int = 0) -> int:
    """离线裁剪伪程序版本历史（每个程序只保留最新 ``keep`` 个快照）。

    Returns 被删除的快照文件数（0 表示无变化/未启用）。
    """
    keep = keep or _VERSION_GC_KEEP
    try:
        from .pseudo_program import get_pseudo_program_store

        store = get_pseudo_program_store()
        removed = store._version_store.prune(keep=keep)
        if removed:
            logger.info("[ExpMaintenance] version GC: removed=%d (keep=%d)", removed, keep)
        return removed
    except Exception:
        logger.exception("[ExpMaintenance] version GC failed")
        return 0


def run_offline_maintenance(keep_versions: int = 0) -> dict:
    """**离线维护批**：记忆巩固（重放强化 + 衰减 + 图式挖掘）+ 版本历史 GC。

    **必须在后台调度器/应用生命周期钩子里调用，绝不在单次请求路径内联。**
    与 ``run_consolidation_cycle`` 的区别：本入口**不受启动计数节流**，它就是给
    "明确想跑一次离线维护"的调度器用的；而 ``run_consolidation_cycle`` 保留其
    节流语义供启动钩子使用。

    P1 自进化扩展：追加修正规则批量挖掘。
    对齐现有设计模式：重操作绝不在请求路径内联，由后台调度器调用。
    从经验库中提取失败→成功轨迹对，批量挖掘 CorrectionRule。

    Returns:
        dict: {reinforced, pruned, schemas_mined, versions_pruned, correction_rules_mined}
    """
    result = {"reinforced": 0, "pruned": 0, "schemas_mined": 0, "versions_pruned": 0,
              "correction_rules_mined": 0}
    store = get_experience_store()
    if store.enabled:
        try:
            records = store.all_records()
            reinforced = 0
            for rec in records:
                if rec.successes >= 2 and rec.uses >= 2:
                    rec.priority = min(getattr(rec, "priority", 1.0) * _REINFORCE_GAIN, 2.0)
                    reinforced += 1
            result["reinforced"] = reinforced
            result["pruned"] = store.decay_cycle()
            if schema_miner_enabled():
                result["schemas_mined"] = len(mine_schemas())
        except Exception:
            logger.exception("[ExpMaintenance] offline consolidation failed")
    # 版本 GC 与经验库解耦，独立执行
    result["versions_pruned"] = run_version_gc(keep_versions)

    # ── P1 自进化：离线批量修正规则挖掘 ──
    # 对齐 Maintenance 的设计模式：重操作在离线批处理中执行
    # 从经验库中提取失败→成功轨迹对，批量挖掘 CorrectionRule
    if correction_enabled():
        try:
            miner = get_correction_rule_miner()
            all_records = store.all_records() if store.enabled else []
            if all_records:
                from .schema import TaskOutcome
                failures = [r for r in all_records if r.outcome == TaskOutcome.FAILURE]
                successes = [r for r in all_records if r.outcome == TaskOutcome.SUCCESS]
                if failures and successes:
                    rules = miner.mine_from_records(failures, successes)
                    # 持久化规则到 CorrectionRuleStore
                    rule_store = get_correction_rule_store()
                    if rule_store:
                        for r in rules:
                            rule_store.save_rule(r)
                    result["correction_rules_mined"] = len(rules)
                    logger.info(
                        "[ExpMaintenance] 离线批量挖掘 %d 条修正规则",
                        len(rules),
                    )
        except Exception:
            logger.exception("[ExpMaintenance] offline correction mining failed")

    logger.info("[ExpMaintenance] offline maintenance: %s", result)
    return result

