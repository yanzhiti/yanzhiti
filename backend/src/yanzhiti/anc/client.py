# -*- coding: utf-8 -*-
"""ANC 客户端 —— 本实例与组织云之间的唯一通道。

**最重要的性质：本模块的任何公开方法都不会把异常抛给调用方。**
云端宕机、网络断开、令牌过期，用户都不该感知到——他手上的对话必须
照常进行。所有失败都降级为返回值里的 ``ok=False`` 加一行日志。

同步的一个完整回合：

1. ``register()``  —— 首次入伙，拿到节点身份与能力令牌（幂等，可重复调）
2. ``push()``      —— 上行本地语义增量（脱敏后）
3. ``pull()``      —— 下行同伴的 op，按游标增量
4. ``fetch_patches()`` —— 取云端为**本节点定制**的合并建议
5. ``adopt()``     —— 过本地门禁后回报裁决，闭合联邦环路
"""

from __future__ import annotations

import json
import logging
import platform
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import httpx

from .config import ANCConfig, ANCState, OUTBOX_FILE, get_anc_config
from .ops import build_outbox_ops, patch_to_gene_delta
from .privacy import describe_tier, is_shareable, preview_upload

logger = logging.getLogger(__name__)


def _machine_fingerprint() -> str:
    """稳定的设备指纹。仅用于识别设备，不含任何可反推身份的信息。"""
    import hashlib

    raw = f"{platform.node()}|{platform.machine()}|{platform.system()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _local_profile() -> dict[str, Any]:
    """本节点的能力画像。

    这是云端决定"同伴技能能否直接吸收"的依据——环境不同就得先 repair，
    否则会造成负迁移。
    """
    profile: dict[str, Any] = {
        "os": platform.system(),
        "arch": platform.machine(),
        "python": platform.python_version(),
        "cli": "yanzhiti",
    }
    try:
        from ..config import get_config

        cfg = get_config()
        model = getattr(getattr(cfg, "llm", None), "model", None) or ""
        if model:
            profile["model"] = str(model)
            profile["model_family"] = str(model).split("-")[0].lower()
    except Exception:  # noqa: BLE001 - 画像缺失只影响合并精度，不影响可用性
        logger.debug("anc: model profile unavailable")
    return profile


class ANCClient:
    """线程安全的 ANC 客户端。"""

    def __init__(
        self,
        config: Optional[ANCConfig] = None,
        state: Optional[ANCState] = None,
    ) -> None:
        self._config = config or get_anc_config()
        self._state = state or ANCState()
        self._lock = threading.RLock()
        self._client: Optional[httpx.Client] = None

    # ── 基础设施 ────────────────────────────────────────────────
    @property
    def config(self) -> ANCConfig:
        return self._config

    @property
    def state(self) -> ANCState:
        return self._state

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled)

    def _http(self) -> httpx.Client:
        with self._lock:
            if self._client is None:
                self._client = httpx.Client(
                    base_url=self._config.base_url.rstrip("/"),
                    timeout=self._config.timeout_seconds,
                )
            return self._client

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                try:
                    self._client.close()
                except Exception:  # noqa: BLE001
                    pass
                self._client = None

    def _headers(self) -> dict[str, str]:
        token = self._state.token
        return {"Authorization": f"Bearer {token}"} if token else {}

    def _request(
        self, method: str, path: str, **kwargs: Any
    ) -> tuple[bool, Any]:
        """统一请求封装。返回 ``(ok, payload_or_error)``，永不抛异常。"""
        try:
            resp = self._http().request(
                method, path, headers=self._headers(), **kwargs
            )
        except httpx.HTTPError as exc:
            logger.debug("anc: %s %s network error: %s", method, path, exc)
            return False, {"error": "unreachable", "detail": str(exc)}

        if resp.status_code == 401:
            # 令牌失效：清掉本地令牌，下次同步会自动重新注册。
            logger.info("anc: token rejected, will re-register")
            self._state.set("token", "")
            return False, {"error": "unauthorized"}
        if resp.status_code >= 400:
            detail = ""
            try:
                detail = str(resp.json().get("detail", ""))
            except Exception:  # noqa: BLE001
                detail = resp.text[:200]
            return False, {"error": f"http_{resp.status_code}", "detail": detail}
        try:
            return True, resp.json()
        except ValueError:
            return False, {"error": "bad_json"}

    # ── 连通性 ──────────────────────────────────────────────────
    def health(self) -> dict[str, Any]:
        """探测云端可达性。不需要令牌。"""
        try:
            resp = self._http().get("/anc/health")
            if resp.status_code == 200:
                return {"ok": True, **resp.json()}
            return {"ok": False, "error": f"http_{resp.status_code}"}
        except httpx.HTTPError as exc:
            return {"ok": False, "error": "unreachable", "detail": str(exc)}

    def status(self) -> dict[str, Any]:
        """本地视角的完整状态，供 API/设置页展示。"""
        health = self.health() if self._config.enabled else {"ok": False, "error": "disabled"}
        return {
            "enabled": self._config.enabled,
            "base_url": self._config.base_url,
            "org_id": self._config.org_id,
            "registered": self._state.registered,
            "node_id": self._state.node_id,
            "cursor": self._state.cursor,
            "privacy_tier": self._config.privacy_tier,
            "privacy_description": describe_tier(self._config.privacy_tier),
            "auto_sync": self._config.auto_sync,
            "sync_interval_seconds": self._config.sync_interval_seconds,
            "cloud": health,
            "last_sync": self._state.get("last_sync", ""),
            "last_result": self._state.get("last_result", {}),
            "outbox_pending": self._outbox_count(),
        }

    # ── L0 注册 ─────────────────────────────────────────────────
    def register(self, force: bool = False) -> dict[str, Any]:
        """入伙组织并领取令牌。已注册且未过期时是空操作。"""
        if not self._config.enabled:
            return {"ok": False, "error": "disabled"}
        if not self._config.org_id or not self._config.join_secret:
            return {"ok": False, "error": "missing org_id or join_secret"}
        if self._state.registered and not force:
            return {"ok": True, "node_id": self._state.node_id, "cached": True}

        body = {
            "org_id": self._config.org_id,
            "join_secret": self._config.join_secret,
            "node_id": self._state.node_id,  # 复用旧 ID，避免每次注册变新节点
            "label": self._config.node_label or platform.node(),
            "human_name": self._config.human_name,
            "fingerprint": _machine_fingerprint(),
            "profile": _local_profile(),
        }
        ok, data = self._request("POST", "/anc/nodes/register", json=body)
        if not ok:
            return {"ok": False, **(data if isinstance(data, dict) else {})}

        self._state.update(
            node_id=data.get("node_id", ""),
            token=data.get("token", ""),
            org_id=data.get("org_id", ""),
            human_id=data.get("human_id", ""),
            expires_at=data.get("expires_at", ""),
            scopes=data.get("scopes", []),
        )
        logger.info("anc: registered node=%s org=%s",
                    data.get("node_id"), data.get("org_id"))
        return {"ok": True, "node_id": data.get("node_id"), "cached": False}

    # ── 出站缓冲 ────────────────────────────────────────────────
    def _outbox_path(self) -> Path:
        return self._config.resolved_dir() / OUTBOX_FILE

    def _outbox_count(self) -> int:
        path = self._outbox_path()
        try:
            if not path.exists():
                return 0
            with path.open("r", encoding="utf-8") as fh:
                return sum(1 for line in fh if line.strip())
        except OSError:
            return 0

    def enqueue(self, ops: list[dict[str, Any]]) -> int:
        """把 op 写入出站缓冲。断网期间也不丢数据。"""
        if not ops:
            return 0
        path = self._outbox_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                for op in ops:
                    fh.write(json.dumps(op, ensure_ascii=False, default=str) + "\n")
        except OSError as exc:
            logger.warning("anc: outbox write failed: %s", exc)
            return 0
        self._trim_outbox()
        return len(ops)

    def _trim_outbox(self) -> None:
        """超出上限时丢弃最旧的记录。长期离线不该撑爆磁盘。"""
        path = self._outbox_path()
        limit = self._config.max_outbox
        try:
            if not path.exists():
                return
            lines = path.read_text(encoding="utf-8").splitlines()
            if len(lines) <= limit:
                return
            path.write_text("\n".join(lines[-limit:]) + "\n", encoding="utf-8")
            logger.info("anc: outbox trimmed to %d entries", limit)
        except OSError:
            pass

    def _drain_outbox(self) -> list[dict[str, Any]]:
        path = self._outbox_path()
        ops: list[dict[str, Any]] = []
        try:
            if not path.exists():
                return ops
            for line in path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    ops.append(json.loads(line))
                except ValueError:
                    continue
        except OSError:
            pass
        return ops

    def _clear_outbox(self) -> None:
        try:
            self._outbox_path().unlink(missing_ok=True)
        except OSError:
            pass

    # ── L1 同步 ─────────────────────────────────────────────────
    def collect(self, genome: Any = None) -> list[dict[str, Any]]:
        """从本机 negentropy 采集待上行 op（已脱敏）。"""
        ops = build_outbox_ops(genome=genome)
        floor = self._config.min_reward_to_share
        return [op for op in ops if float(op.get("reward", 0.0)) >= floor]

    def preview(self, genome: Any = None) -> dict[str, Any]:
        """上行前预览：让用户亲眼看到要发什么。透明是信任的前提。"""
        return preview_upload(self.collect(genome=genome))

    def push(self, ops: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
        """上行。隔离档位下直接跳过。"""
        if not self._config.enabled:
            return {"ok": False, "error": "disabled"}
        if not is_shareable(self._config.privacy_tier):
            return {"ok": True, "skipped": "privacy_tier=isolated", "accepted": 0}
        if not self._state.registered:
            reg = self.register()
            if not reg.get("ok"):
                # 注册失败（通常是断网）也要先把数据存好，否则这批经验就永久
                # 丢失了。缓冲是 local-first 的一部分，不是可选优化。
                buffered = self.enqueue(list(ops or []))
                return {
                    "ok": False,
                    "error": "not_registered",
                    "buffered": buffered,
                    **reg,
                }

        payload_ops = list(ops or [])
        payload_ops.extend(self._drain_outbox())
        if not payload_ops:
            return {"ok": True, "accepted": 0, "empty": True}

        ok, data = self._request(
            "POST", "/anc/sync/push", json={"ops": payload_ops}
        )
        if not ok:
            # 推送失败：留在 outbox 里等下次。数据不丢是硬要求。
            self.enqueue(payload_ops)
            return {"ok": False, **(data if isinstance(data, dict) else {})}

        self._clear_outbox()
        return {"ok": True, **(data if isinstance(data, dict) else {})}

    def pull(self, limit: int = 0) -> dict[str, Any]:
        """下行同伴 op，推进游标。"""
        if not self._config.enabled:
            return {"ok": False, "error": "disabled"}
        if not self._state.registered:
            reg = self.register()
            if not reg.get("ok"):
                return {"ok": False, "error": "not_registered", **reg}

        params: dict[str, Any] = {"cursor": self._state.cursor}
        if limit:
            params["limit"] = limit
        ok, data = self._request("GET", "/anc/sync/pull", params=params)
        if not ok:
            return {"ok": False, **(data if isinstance(data, dict) else {})}

        self._state.set("cursor", int(data.get("next_cursor", self._state.cursor)))
        return {"ok": True, **(data if isinstance(data, dict) else {})}

    def conflicts(self) -> dict[str, Any]:
        """组织内当前的分歧。冲突是保留的，这里只负责展示。"""
        if not self._config.enabled or not self._state.registered:
            return {"ok": False, "error": "not_registered", "conflicts": []}
        ok, data = self._request("GET", "/anc/sync/conflicts")
        return {"ok": ok, **(data if isinstance(data, dict) else {})}

    # ── L2 共同进化 ─────────────────────────────────────────────
    def fetch_patches(self, run_merge: bool = True) -> dict[str, Any]:
        """取云端为本节点定制的合并建议。"""
        if not self._config.enabled:
            return {"ok": False, "error": "disabled", "patches": []}
        if not self._state.registered:
            reg = self.register()
            if not reg.get("ok"):
                return {"ok": False, "error": "not_registered", "patches": []}

        if run_merge:
            ok, data = self._request("POST", "/anc/evolve/merge")
        else:
            ok, data = self._request("GET", "/anc/evolve/patches")
        if not ok:
            return {"ok": False, "patches": [], **(data if isinstance(data, dict) else {})}
        return {"ok": True, "patches": data.get("patches", [])}

    def adopt(
        self,
        merge_id: str,
        adopted: bool,
        note: str = "",
        observed_reward: float = 0.0,
    ) -> dict[str, Any]:
        """回报本地门禁裁决，闭合联邦环路。"""
        if not self._state.registered:
            return {"ok": False, "error": "not_registered"}
        ok, data = self._request(
            "POST",
            "/anc/evolve/adoption",
            json={
                "merge_id": merge_id,
                "adopted": adopted,
                "note": note,
                "observed_reward": observed_reward,
            },
        )
        return {"ok": ok, **(data if isinstance(data, dict) else {})}

    def apply_patches(
        self,
        genome: Any = None,
        gate: Optional[Callable[[dict[str, Any]], tuple[bool, str]]] = None,
    ) -> dict[str, Any]:
        """把云端建议过本地门禁后写入本机基因层。

        **铁律：同伴 patch 绝不允许绕过门禁直接落地。** FederatedSkill 已经
        证明朴素共享会造成负迁移，本地门禁就是免疫系统。``gate`` 未提供时
        使用 :func:`default_gate`，它至少会做分数与内容的基本校验。

        Args:
            genome: ``PromptGenomeLedger`` 实例，提供 ``inherit()``。
            gate: 自定义门禁，返回 ``(是否放行, 理由)``。
        """
        result = self.fetch_patches()
        patches = result.get("patches") or []
        if not patches:
            return {"ok": result.get("ok", False), "adopted": 0, "rejected": 0}

        checker = gate or default_gate
        adopted = rejected = 0
        deltas: list[dict[str, Any]] = []

        for patch in patches:
            try:
                allow, reason = checker(patch)
            except Exception as exc:  # noqa: BLE001 - 门禁异常一律视为拒绝
                allow, reason = False, f"gate error: {exc}"

            if allow:
                delta = patch_to_gene_delta(patch)
                if delta is None:
                    allow, reason = False, "empty payload"
                else:
                    deltas.append(delta)

            if allow:
                adopted += 1
            else:
                rejected += 1
            self.adopt(
                str(patch.get("merge_id", "")),
                allow,
                note=reason,
                observed_reward=float(patch.get("score", 0.0)) if allow else 0.0,
            )

        absorbed = 0
        if deltas and genome is not None:
            try:
                absorbed = int(genome.inherit(deltas))
            except Exception:  # noqa: BLE001
                logger.exception("anc: genome.inherit failed")

        return {
            "ok": True,
            "adopted": adopted,
            "rejected": rejected,
            "absorbed_loci": absorbed,
        }

    # ── 完整同步回合 ────────────────────────────────────────────
    def sync_once(self, genome: Any = None) -> dict[str, Any]:
        """跑一个完整回合：采集 → 上行 → 下行 → 合并 → 门禁。"""
        if not self._config.enabled:
            return {"ok": False, "error": "disabled"}

        from datetime import datetime, timezone

        report: dict[str, Any] = {"ok": True}
        try:
            reg = self.register()
            report["register"] = reg
            if not reg.get("ok"):
                report["ok"] = False
                return report

            report["push"] = self.push(self.collect(genome=genome))
            report["pull"] = {
                k: v
                for k, v in self.pull().items()
                if k != "ops"  # 日志里不塞完整 op 列表
            }
            # 没有外部传入 genome 时，用一个即时实例承接 inherit —— genome
            # 本就是 config + 内存字典，实例化开销可忽略，且 inherit 只写
            # 内存不落盘，安全。
            local_genome = genome
            if local_genome is None:
                try:
                    from ..negentropy.prompt_genome import PromptGenomeLedger
                    from ..negentropy.config import NegentropyConfig

                    local_genome = PromptGenomeLedger(NegentropyConfig())
                except Exception:  # noqa: BLE001
                    logger.debug("anc: could not build local genome instance")
            report["evolve"] = self.apply_patches(genome=local_genome)
        except Exception as exc:  # noqa: BLE001 - 同步永不上抛
            logger.exception("anc: sync_once failed")
            report = {"ok": False, "error": str(exc)}

        self._state.update(
            last_sync=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            last_result=report,
        )
        return report

    def dashboard(self) -> dict[str, Any]:
        """组织进化仪表盘（透传云端）。"""
        if not self._state.registered:
            return {"ok": False, "error": "not_registered"}
        ok, data = self._request("GET", "/anc/org/dashboard")
        return {"ok": ok, **(data if isinstance(data, dict) else {})}


def default_gate(patch: dict[str, Any]) -> tuple[bool, str]:
    """默认本地门禁。

    这是最低限度的免疫：分数达标、内容非空、不含可疑指令。真正强的门禁
    应该接 DreamArena 做反事实验证（见 :func:`dream_arena_gate`）。
    """
    score = float(patch.get("score", 0.0))
    if score < 0.5:
        return False, f"score {score:.2f} below local threshold 0.50"

    payload = patch.get("payload") or {}
    text = str(payload.get("statement") or payload.get("value") or "").strip()
    if not text:
        return False, "empty statement"
    if len(text) > 2000:
        return False, "statement too long, suspected raw content"

    lowered = text.lower()
    banned = ("rm -rf", "sudo ", "eval(", "os.system", "drop table", "mkfs")
    for token in banned:
        if token in lowered:
            return False, f"contains unsafe pattern: {token}"

    # 管道执行远端脚本：中间的 URL 千变万化，只能用正则匹配"下载|执行"这个形状
    if re.search(r"\b(curl|wget)\b[^|;]*[|]\s*(ba|z|k)?sh\b", lowered):
        return False, "contains unsafe pattern: pipe-to-shell"

    if patch.get("action") == "drop":
        return False, "cloud recommended drop"
    return True, "passed local gate"


def dream_arena_gate(
    config: Any = None,
) -> Callable[[dict[str, Any]], tuple[bool, str]]:
    """构造接入 DreamArena 的强门禁。

    在默认门禁之上追加本机反事实验证——同伴知识必须在本机的想象推演里
    也站得住，才允许写入基因层。DreamArena 不可用时自动退回默认门禁，
    保证功能不因可选依赖缺失而中断。
    """

    def _gate(patch: dict[str, Any]) -> tuple[bool, str]:
        allow, reason = default_gate(patch)
        if not allow:
            return allow, reason
        try:
            from ..negentropy.dream_arena import DreamArena

            arena = DreamArena(config) if config is not None else DreamArena()
            payload = patch.get("payload") or {}
            text = str(payload.get("statement") or payload.get("value") or "")
            checker = getattr(arena, "_violates_hard_constraints", None)
            if callable(checker) and checker(text):
                return False, "violates local hard constraints"
        except Exception:  # noqa: BLE001 - 可选依赖，缺失不阻断
            logger.debug("anc: dream arena gate unavailable, using default")
        return True, reason

    return _gate


_client: Optional[ANCClient] = None
_client_lock = threading.Lock()


def get_anc_client() -> ANCClient:
    """返回进程级客户端单例。"""
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                _client = ANCClient()
    return _client


def reset_anc_client() -> None:
    """重置单例（配置变更或测试后调用）。"""
    global _client
    with _client_lock:
        if _client is not None:
            _client.close()
        _client = None
