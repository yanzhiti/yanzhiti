# -*- coding: utf-8 -*-
"""能力档案（Feature Archive）—— 在 ProgramDatabase 的 MAP-Elites 思路上扩展。

为什么要它：P1-B 要求「造功能」从只给自己造药，扩展到给真实产品长能力，并让已造
能力可被按生态位采样复用。ProgramDatabase（``evolution_program_database.py``）已经
提供「生态位 niches + 多策略采样」的骨架；本模块是其**能力维度**的补充档案，复用同一
``data/`` 目录与 JSON 原子写风格，不新造第二套采样引擎/数据库体系。

网格（三轴，每轴 ≤4 档）：
  domain    : engine（自进化自身）/ product（core、dual_model_gateway、console、
              yanzhiti_core 等真实产品模块）/ infra（部署、脚本、数据管道）
  mechanism : filter / route / extract / evaluate
  status    : wired / unwired

岛屿：engine / product / infra 三岛，各自独立采样父代；每 5 轮按 1 个个体迁移。

持久化：``data/feature_archive.json``（可用 ``YZT_FEATURE_ARCHIVE`` 覆盖，便于测试）。
"""
from __future__ import annotations

import json
import logging
import os
import random
import time
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("yzt.engine.feature_archive")

ARCHIVE_PATH = Path(__file__).resolve().parent / "data" / "feature_archive.json"

DOMAINS = ("engine", "product", "infra")
MECHANISMS = ("filter", "route", "extract", "evaluate")
STATUSES = ("wired", "unwired")
ISLANDS = DOMAINS

# 真实产品白名单：来自仓库实际存在的模块（2026-12-25 核对目录后写死）：
#   core/analyzer.py、core/processor.py
#   dual_model_gateway/{gateway,config,experience_router,kv_cache_compressor}.py
#   console/e2e/_start_backend8665.py、yanzhiti_core/__init__.py
PRODUCT_MODULES = frozenset({
    "core/analyzer.py",
    "core/processor.py",
    "dual_model_gateway/gateway.py",
    "dual_model_gateway/config.py",
    "dual_model_gateway/experience_router.py",
    "dual_model_gateway/kv_cache_compressor.py",
    "console/e2e/_start_backend8665.py",
    "yanzhiti_core/__init__.py",
})
PRODUCT_PREFIXES = ("core/", "dual_model_gateway/", "console/", "yanzhiti_core/")
INFRA_PREFIXES = ("deploy/", "scripts/", "tools/", "data/", "build/", "docs/", "e2e/")


def archive_path() -> Path:
    override = os.environ.get("YZT_FEATURE_ARCHIVE", "").strip()
    return Path(override) if override else ARCHIVE_PATH


def classify_domain(target_module: str = "", consumer: str = "") -> str:
    """按目标模块/消费点归入 engine|product|infra（真实路径优先，其次文本提示）。"""
    target = str(target_module or "").replace("\\", "/").strip()
    if target in PRODUCT_MODULES:
        return "product"
    if target.startswith("auto_evolve/"):
        return "engine"
    if any(target.startswith(p) for p in INFRA_PREFIXES):
        return "infra"
    if any(target.startswith(p) for p in PRODUCT_PREFIXES):
        return "product"
    text = str(consumer or "")
    if any(p in text for p in PRODUCT_PREFIXES):
        return "product"
    if any(p in text for p in ("deploy/", "scripts/", "tools/")):
        return "infra"
    return "engine"


def _valid(value: str, allowed: tuple) -> bool:
    return value in allowed


class FeatureArchive:
    """MAP-Elites 式能力档案：网格 + 岛屿 + 配额 + 多样性守卫。"""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else archive_path()
        self._state: Dict[str, Any] = {
            "entries": {}, "proposal_count": 0, "since_product": 0,
            "quota_missed": 0, "migrations": [], "max_stats": {},
            "peak_names": [],
        }
        self._load()

    # ── 持久化 ──
    def _load(self) -> None:
        try:
            if self.path.is_file():
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._state.update({
                        "entries": raw.get("entries") or {},
                        "proposal_count": int(raw.get("proposal_count") or 0),
                        "since_product": int(raw.get("since_product") or 0),
                        "quota_missed": int(raw.get("quota_missed") or 0),
                        "migrations": raw.get("migrations") or [],
                        "max_stats": raw.get("max_stats") or {},
                        "peak_names": raw.get("peak_names") or [],
                    })
        except Exception as exc:  # noqa: BLE001
            logger.debug("[FeatureArchive] 读取失败，重新开始: %s", exc)

    def _save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # 并发合并：daemon 的 check_wiring 与提案器可能同时写档案，写前把磁盘上
            # 更新/更多的条目并进来，避免用旧快照覆盖掉别人刚记录的网格。
            try:
                if self.path.is_file():
                    disk = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(disk, dict):
                        merged = dict(disk.get("entries") or {})
                        merged.update(self._state.get("entries") or {})
                        self._state["entries"] = merged
                        self._state["proposal_count"] = max(
                            int(self._state.get("proposal_count") or 0),
                            int(disk.get("proposal_count") or 0))
                        self._state["quota_missed"] = max(
                            int(self._state.get("quota_missed") or 0),
                            int(disk.get("quota_missed") or 0))
                        # 以下状态也可能被较旧实例覆盖，合并时只增不减，保证
                        # 「写入过的条目下一轮仍在」且配额/峰值不倒退。
                        self._state["since_product"] = max(
                            int(self._state.get("since_product") or 0),
                            int(disk.get("since_product") or 0))
                        peak = list(self._state.get("peak_names") or [])
                        for nm in disk.get("peak_names") or []:
                            if nm not in peak:
                                peak.append(nm)
                        for nm in self._state["entries"].keys():
                            if nm not in peak:
                                peak.append(nm)
                        self._state["peak_names"] = sorted(peak)
                        prev = self._state.get("max_stats") or {}
                        down = disk.get("max_stats") or {}
                        self._state["max_stats"] = {
                            "cells": max(int(prev.get("cells") or 0),
                                         int(down.get("cells") or 0)),
                            "domains": max(int(prev.get("domains") or 0),
                                           int(down.get("domains") or 0)),
                        }
                        migrations = list(self._state.get("migrations") or [])
                        seen = {(m.get("round"), m.get("picked"))
                                for m in migrations if isinstance(m, dict)}
                        for m in disk.get("migrations") or []:
                            if not isinstance(m, dict):
                                continue
                            key = (m.get("round"), m.get("picked"))
                            if key not in seen:
                                migrations.append(m)
                                seen.add(key)
                        self._state["migrations"] = migrations[-50:]
            except (OSError, ValueError):
                pass
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:  # noqa: BLE001
            logger.warning("[FeatureArchive] 保存失败: %s", exc)

    # ── 记录 ──
    def record(self, name: str, spec: Dict[str, Any], status: str = "unwired",
               fitness: float = 0.0, round_num: Optional[int] = None) -> str:
        spec = spec if isinstance(spec, dict) else {}
        domain = str(spec.get("domain") or "")
        if not _valid(domain, DOMAINS):
            domain = classify_domain(str(spec.get("target_module") or ""),
                                     str(spec.get("consumer") or ""))
        mechanism = str(spec.get("mechanism") or "")
        if not _valid(mechanism, MECHANISMS):
            mechanism = "extract"
        st = status if _valid(status, STATUSES) else "unwired"
        cell = f"{domain}|{mechanism}|{st}"
        prev = self._state["entries"].get(name)
        round_val = round_num
        if round_val is None and isinstance(prev, dict):
            round_val = prev.get("round")
        self._state["entries"][name] = {
            "name": name, "domain": domain, "mechanism": mechanism, "status": st,
            "island": domain, "cell": cell,
            "target_module": str(spec.get("target_module") or ""),
            "capability": str(spec.get("capability") or ""),
            "fitness": float(fitness or 0.0), "ts": time.time(),
            "round": round_val,
        }
        peak = list(self._state.get("peak_names") or [])
        if name not in peak:
            peak.append(name)
        self._state["peak_names"] = sorted(peak)
        self._save()
        return cell

    def mark_status(self, name: str, status: str) -> Optional[str]:
        entry = self._state["entries"].get(name)
        if not isinstance(entry, dict):
            # 可能是另一个进程刚写入、本实例加载快照里还没有：重读磁盘一次。
            self._load()
            entry = self._state["entries"].get(name)
        if not isinstance(entry, dict) or not _valid(status, STATUSES):
            return None
        entry["status"] = status
        entry["cell"] = f"{entry['domain']}|{entry['mechanism']}|{status}"
        self._save()
        return entry["cell"]

    def mark_fitness(self, name: str, record: Dict[str, Any]) -> Optional[str]:
        """把真 fitness 的 baseline/candidate 数与 verdict 落进能力档案。"""
        entry = self._state["entries"].get(name)
        if not isinstance(entry, dict):
            self._load()
            entry = self._state["entries"].get(name)
        if not isinstance(entry, dict) or not isinstance(record, dict):
            return None
        entry["fitness_verdict"] = str(record.get("verdict") or "UNKNOWN")
        entry["baseline_fitness"] = record.get("baseline_fitness")
        entry["candidate_fitness"] = record.get("candidate_fitness")
        entry["baseline_pass"] = record.get("baseline_pass")
        entry["candidate_pass"] = record.get("candidate_pass")
        entry["fitness"] = float(record.get("candidate_fitness") or 0.0)
        self._save()
        return entry["fitness_verdict"]

    # ── 网格/岛屿统计 ──
    def stats(self) -> Dict[str, int]:
        entries = [e for e in self._state["entries"].values() if isinstance(e, dict)]
        cells = len({e.get("cell") for e in entries})
        domains = len({e.get("domain") for e in entries})
        islands = len({e.get("island") for e in entries})
        return {
            "cells": cells, "unique_cells_filled": cells,
            "domains": domains, "unique_domains": domains,
            "islands": islands, "quota_missed": int(self._state["quota_missed"]),
        }

    def log_stats(self) -> Dict[str, int]:
        s = self.stats()
        logger.info("[FeatureArchive] cells=%d domains=%d islands=%d quota_missed=%d",
                    s["cells"], s["domains"], s["islands"], s["quota_missed"])
        return s

    def observe_diversity(self) -> bool:
        """多样性守卫：只有当历史上出现过的条目真的丢失时才告警。

        条目的 island/domain 会因每 5 轮的迁移正常变化（cells/domains 计数可能
        暂时下降），这属于设计行为、不算损失；因此以「已记录条目名集合」是否
        收缩作为真丢条目的判据，而不是用 cells/domains 计数回退。
        """
        s = self.stats()
        prev = self._state.get("max_stats") or {}
        prev_cells = int(prev.get("cells") or 0)
        prev_domains = int(prev.get("domains") or 0)
        current = {str(e.get("name")) for e in self._state["entries"].values()
                   if isinstance(e, dict)}
        peak = {str(n) for n in (self._state.get("peak_names") or []) if n}
        peak |= current
        lost = sorted(peak - current)
        ok = not lost
        if not ok:
            logger.warning(
                "[FeatureArchive] diversity regression: cells %d->%d domains %d->%d lost=%s",
                prev_cells, s["cells"], prev_domains, s["domains"], lost[:5])
        else:
            self._state["max_stats"] = {
                "cells": max(prev_cells, s["cells"]),
                "domains": max(prev_domains, s["domains"]),
            }
            self._state["peak_names"] = sorted(peak)
            self._save()
        return ok

    # ── 岛屿采样 / 迁移 ──
    def sample(self, island: Optional[str] = None, seed: Optional[int] = None,
               status: Optional[str] = None) -> Optional[Dict[str, Any]]:
        entries = sorted((e for e in self._state["entries"].values()
                          if isinstance(e, dict)), key=lambda e: e.get("name", ""))
        pool = [e for e in entries
                if (island is None or e.get("island") == island)
                and (status is None or e.get("status") == status)]
        if not pool:
            pool = [e for e in entries if island is None or e.get("island") == island]
        if not pool:
            return None
        rng = random.Random(seed if seed is not None else 0)
        picked = pool[rng.randrange(len(pool))]
        logger.info("[FeatureArchive] sample island=%s cell=%s picked=%s",
                    picked.get("island"), picked.get("cell"), picked.get("name"))
        return dict(picked)

    def maybe_migrate(self, round_num: int, seed: Optional[int] = None) -> Optional[Dict[str, Any]]:
        """每 5 轮把一个个体从一个岛迁到另一个岛（可复现）。

        P1-C：迁移只改「岛屿」（采样隔离轴），不动 domain（能力真实归属）。
        旧实现同时改写 domain，长期运行会把所有个体逐渐迁进同一岛 → domains
        坍缩为 1，并触发假的多样性回退。
        """
        try:
            rnd = int(round_num)
        except (TypeError, ValueError):
            return None
        if rnd <= 0 or rnd % 5 != 0:
            return None
        entries = [e for e in self._state["entries"].values() if isinstance(e, dict)]
        islands = sorted({e.get("island") for e in entries})
        if len(islands) < 2:
            return None
        rng = random.Random((seed if seed is not None else 0) * 100003 + rnd)
        src = islands[rng.randrange(len(islands))]
        dests = [i for i in islands if i != src]
        dest = dests[rng.randrange(len(dests))]
        src_entries = sorted((e for e in entries if e.get("island") == src),
                             key=lambda e: (-float(e.get("fitness") or 0), e.get("name", "")))
        if not src_entries:
            return None
        picked = src_entries[0]
        picked["island"] = dest
        self._state["migrations"].append({
            "round": rnd, "from": src, "to": dest, "picked": picked.get("name"),
        })
        self._state["migrations"] = self._state["migrations"][-50:]
        self._save()
        logger.info("[FeatureArchive] migrate round=%d from=%s to=%s picked=%s",
                    rnd, src, dest, picked.get("name"))
        return {"round": rnd, "from": src, "to": dest, "picked": picked.get("name")}

    def reconcile_domains(self) -> int:
        """按 target_module 重算 domain/cell，修复历史迁移造成的 domain 污染。

        只改 domain 与 cell，不动 island（island 允许迁移），因此不会与
        maybe_migrate 互相打架。返回被修正的条目数。
        """
        fixed = 0
        for entry in self._state["entries"].values():
            if not isinstance(entry, dict):
                continue
            true_domain = classify_domain(str(entry.get("target_module") or ""), "")
            if entry.get("domain") != true_domain:
                entry["domain"] = true_domain
                entry["cell"] = (f"{true_domain}|{entry.get('mechanism')}"
                                 f"|{entry.get('status')}")
                fixed += 1
        if fixed:
            self._save()
            logger.info("[FeatureArchive] 修正 domain 污染 %d 条", fixed)
        return fixed

    # ── 提案配额 ──
    def quota_due(self) -> bool:
        """连续 2 个非 product 提案后，第 3 个必须优先 product。"""
        return int(self._state.get("since_product") or 0) >= 2

    def note_proposal(self, domain: str, quota_required: bool = False) -> Dict[str, int]:
        self._state["proposal_count"] = int(self._state.get("proposal_count") or 0) + 1
        if domain == "product":
            self._state["since_product"] = 0
        else:
            self._state["since_product"] = int(self._state.get("since_product") or 0) + 1
            if quota_required:
                self._state["quota_missed"] = int(self._state.get("quota_missed") or 0) + 1
                logger.warning("[FeatureArchive] quota_missed: 连续非 product 提案，下一轮继续补偿")
        self._save()
        return {"proposal_count": self._state["proposal_count"],
                "since_product": self._state["since_product"],
                "quota_missed": self._state["quota_missed"]}


__all__ = [
    "FeatureArchive", "classify_domain", "archive_path",
    "DOMAINS", "MECHANISMS", "STATUSES", "ISLANDS", "PRODUCT_MODULES",
]
