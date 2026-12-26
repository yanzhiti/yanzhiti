# -*- coding: utf-8 -*-
"""Gene federation — 跨实例经验飞轮的"上报 + 下发"链路.

《数智觉醒》"智能文明拐点"依赖数据正反馈闭环（网络效应级数据优势）。
``store.aggregate_anonymized`` 已能聚合匿名指纹为共识基因，但还需一个
**同步服务**把各部署点的指纹汇出去、把平台共识基因拉回来回灌本地。

本模块提供：
  * ``GeneFederation``：单实例联邦客户端，周期性（默认 6h）做两件事——
      1. 上行：本地 ``OntologyStore.anon_fingerprint()`` 写入联邦目录
      2. 下行：读取联邦目录中所有指纹，聚合为共识基因，回灌本地
         ``consensus_gene.json`` 供 ``build_preset`` / 运行时读取。
  * 守护线程调度器（复用 ANC 模式：线程而非 asyncio task，独立于事件循环）。

隐私铁律（继承 ANC）：
  * 只上行**匿名指纹**（规则度量 + 关系拓扑哈希），绝不发送业务数据、会话、
    文件内容；指纹由 ``anon_fingerprint`` 在 store 内完成脱敏。
  * 默认关闭（``GENE_FEDERATION_ENABLED`` 明示开启），联邦是"显式 opt-in"。

目录后端可插拔：
  * ``file``（默认）：联邦目录即本地目录（多进程/多容器共享挂载即可形成联邦），
    便于单机演示与自托管；无需外部服务。
  * 未来可加 ``http`` 后端对接中心联邦服务，接口不变。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Optional

from .store import OntologyStore

logger = logging.getLogger(__name__)

DEFAULT_INTERVAL_SECONDS = 6 * 3600
_FEDERATION_DIR = os.path.join(
    os.environ.get("DATA_ROOT", os.path.expanduser("~/.yanzhiti")),
    "gene_federation",
)


class GeneFederation:
    """跨实例基因联邦客户端（单实例视角）。"""

    def __init__(
        self,
        instance_id: Optional[str] = None,
        fed_dir: Optional[str] = None,
        interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    ) -> None:
        self.instance_id = instance_id or os.environ.get(
            "GENE_FEDERATION_ID", f"node-{os.getpid()}"
        )
        self.fed_dir = fed_dir or _FEDERATION_DIR
        self.interval_seconds = interval_seconds
        os.makedirs(self.fed_dir, exist_ok=True)
        self.last_run = ""
        self.last_error = ""

    # -- 上行：导出本实例匿名指纹 ---------------------------------------
    def _push_fingerprint(self, store: OntologyStore) -> str:
        fp = store.anon_fingerprint()
        fp["instance_id"] = self.instance_id
        fp["ts"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        path = os.path.join(self.fed_dir, f"fp_{self.instance_id}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(fp, fh, ensure_ascii=False, indent=2)
        logger.info("federation: pushed fingerprint %s", self.instance_id)
        return path

    # -- 下行：拉取全部指纹 → 聚合共识基因 → 回灌本地 ------------------
    def _pull_consensus(self) -> Optional[OntologyStore]:
        fps: list[dict[str, Any]] = []
        for fn in os.listdir(self.fed_dir):
            if not fn.startswith("fp_") or not fn.endswith(".json"):
                continue
            try:
                with open(os.path.join(self.fed_dir, fn), encoding="utf-8") as fh:
                    fps.append(json.load(fh))
            except Exception as exc:  # noqa: BLE001
                logger.warning("federation: skip bad fingerprint %s: %s", fn, exc)
        if len(fps) < 2:
            # 单实例无法形成共识（需要≥2个节点才算"跨实例"）
            logger.debug(
                "federation: only %d fingerprint(s), skip consensus", len(fps)
            )
            return None
        consensus = OntologyStore.aggregate_anonymized(fps)
        out = os.path.join(self.fed_dir, "consensus_gene.json")
        consensus.save(out)
        logger.info(
            "federation: consensus gene written (%d rules) -> %s",
            len(consensus.dna.rules),
            out,
        )
        return consensus

    # -- 一次完整同步 ----------------------------------------------------
    def sync_once(self, store: Optional[OntologyStore] = None) -> dict[str, Any]:
        try:
            if store is None:
                store = OntologyStore.load_default()
            self._push_fingerprint(store)
            consensus = self._pull_consensus()
            self.last_run = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self.last_error = ""
            return {
                "ok": True,
                "consensus_rules": len(consensus.dna.rules) if consensus else 0,
                "instance_id": self.instance_id,
            }
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            logger.exception("federation: sync_once failed")
            return {"ok": False, "error": str(exc)}

    def load_consensus(self) -> Optional[OntologyStore]:
        out = os.path.join(self.fed_dir, "consensus_gene.json")
        if os.path.exists(out):
            return OntologyStore.load(out)
        return None


class FederationScheduler:
    """周期同步守护线程（与 ANC 同构，独立于事件循环）。"""

    def __init__(self, federation: Optional[GeneFederation] = None) -> None:
        self._fed = federation or GeneFederation()
        self._thread: Optional[threading.Thread] = None
        self._stop = threading.Event()
        self._lock = threading.RLock()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        with self._lock:
            if self.running:
                return True
            if os.environ.get("GENE_FEDERATION_ENABLED", "").lower() not in (
                "1", "true", "yes",
            ):
                logger.debug("federation: disabled (set GENE_FEDERATION_ENABLED=1)")
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._loop, name="gene-fed", daemon=True
            )
            self._thread.start()
            logger.info(
                "federation: scheduler started interval=%ss",
                self._fed.interval_seconds,
            )
            return True

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            self._stop.set()
            thread = self._thread
            self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            logger.info("federation: scheduler stopped")

    def _loop(self) -> None:
        interval = max(60.0, float(self._fed.interval_seconds))
        if self._stop.wait(min(30.0, interval)):
            return
        while not self._stop.is_set():
            try:
                self._fed.sync_once()
            except Exception:  # noqa: BLE001 - 守护线程绝不能死
                logger.exception("federation: iteration failed")
            if self._stop.wait(interval):
                break

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "instance_id": self._fed.instance_id,
            "last_run": self._fed.last_run,
            "last_error": self._fed.last_error,
            "interval_seconds": self._fed.interval_seconds,
            "enabled": os.environ.get("GENE_FEDERATION_ENABLED", "").lower()
            in ("1", "true", "yes"),
        }


_scheduler: Optional[FederationScheduler] = None
_sched_lock = threading.Lock()


def get_federation_scheduler() -> FederationScheduler:
    global _scheduler  # pylint: disable=global-statement
    if _scheduler is None:
        with _sched_lock:
            if _scheduler is None:
                _scheduler = FederationScheduler()
    return _scheduler


def start_gene_federation() -> bool:
    """应用启动钩子。默认关闭，开启失败不影响主流程。"""
    try:
        return get_federation_scheduler().start()
    except Exception:  # noqa: BLE001
        logger.exception("federation: failed to start scheduler")
        return False


def stop_gene_federation() -> None:
    """应用关闭钩子。"""
    try:
        if _scheduler is not None:
            _scheduler.stop()
    except Exception:  # noqa: BLE001
        logger.exception("federation: failed to stop scheduler")


__all__ = [
    "GeneFederation",
    "FederationScheduler",
    "get_federation_scheduler",
    "start_gene_federation",
    "stop_gene_federation",
]
