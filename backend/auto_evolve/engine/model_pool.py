# -*- coding: utf-8 -*-
"""模型池管理器（ModelPool）— 运行时模型可用列表与健康追踪。

核心能力：
  1. 从多个来源（LM Studio / OpenCode / KILO / 环境变量）动态发现可用模型
  2. 健康追踪：每个模型维护连续失败计数、冷却时间、最近成功时间
  3. 自动切换：当前模型失败时自动切换到下一个可用模型
  4. 周期性重探测：定期刷新可用列表，发现新上线模型、移除下线模型
  5. 模型无关：不依赖模型名称硬编码策略，纯运行时探测
  6. 持久化：健康状态跨重启保存/恢复，避免冷启动丢失统计
  7. 周期性自动保存：每 N 次 report_ok/report_fail 自动持久化，计数器跨重启保留

使用方式：
    pool = ModelPool()
    pool.discover()          # 初始发现
    entry = pool.acquire()   # 获取最佳可用模型
    pool.report_ok(entry)    # 报告成功
    pool.report_fail(entry)  # 报告失败（触发冷却+候选切换）
    pool.refresh()           # 周期性重探测
    pool.save_state()        # 持久化健康状态
    pool.load_state()        # 加载历史健康状态
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.model_pool")

# ─── 探测参数（复用 start_rsi.py 的设计） ───

def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, "") or default)
    except (TypeError, ValueError):
        return default


MODELS_LIST_TIMEOUT = _env_float("YZT_LLM_PROBE_MODELS_TIMEOUT", 20.0)
PROBE_TIMEOUT_LOCAL = _env_float("YZT_LLM_PROBE_LOCAL_TIMEOUT", 60.0)
PROBE_TIMEOUT_REMOTE = _env_float("YZT_LLM_PROBE_REMOTE_TIMEOUT", 15.0)

# 免费模型 ID 后缀
OPENCODE_FREE_SUFFIX = ("-free",)
KILO_FREE_SUFFIX = (":free", "/free")
# ⚠️ 实测（2026-10-04）：KILO 免费网关是**匿名**的，与后端 provider 的
# require_api_key=False 一致。带 "Bearer kilo-free" 反被网关拒绝 401，
# 不带 Authorization 头才返回 200（实测 1.4s 出 "OK"）。
# 原硬编码 "Bearer kilo-free" 会让所有 KILO 模型探测失败 → 模型池整池不可用 →
# RSI 进化被迫回退到 opencode。此处改为默认匿名（None）；
# 若将来持有真实 KILO key，用环境变量 YZT_KILO_API_KEY 覆盖。
_KILO_API_KEY = os.environ.get("YZT_KILO_API_KEY", "").strip()
KILO_AUTH_HEADER = f"Bearer {_KILO_API_KEY}" if _KILO_API_KEY else None

# LM Studio API Token（LM Studio ≥0.3 要求 Bearer 认证）
_LMSTUDIO_TOKEN = os.environ.get("LM_API_TOKEN", "") or os.environ.get("YZT_LMSTUDIO_API_KEY", "")
LMSTUDIO_AUTH_HEADER = f"Bearer {_LMSTUDIO_TOKEN}" if _LMSTUDIO_TOKEN else None

# 排除的模型名称模式（嵌入模型等非聊天模型）
_EXCLUDED_MODEL_PATTERNS = ("embed", "embedding", "rerank", "clip", "whisper")

# ─── LM Studio 本地模型（按结构化JSON输出可靠性排序） ───
LMSTUDIO_MODELS = [
    "xingzierai/ruoxianzhi/ruoxianzhi1.0-mini.gguf",
    "qwen3.8-27b",
    "ornith-1.5-9b",
    "huihui-qwen3.8-27b-abliterated",
    "xingzierai/ruoxianzhi/ruoxianzhi-tiny.gguf",
    "qwen-image-2.1-uncensored",
    "spark-x2.5-4b",
    "kicad-mcp-qwen3.5-4b",
    "kicad-gemma4-e2b-v3",
]

# OpenCode 免费模型
OPENCODE_MODELS = [
    "nemotron-3.5-lightning-free",
    "nemotron-3-ultra-free",
    "mimo-v2.5-free",
    "hy3-free",
    "laguna-s-2.1-free",
]

# KILO 免费模型
KILO_MODELS = [
    "kilo-auto/free",  # 用户选中的 Kilo Auto (Free Router) 聚合路由
    "nvidia/nemotron-3.5-lightning:free",
    "nvidia/nemotron-3-ultra-550b-a55b:free",
    "nvidia/nemotron-3-super-120b-a12b:free",
    "minimax/minimax-m3:free",
    "cohere/north-mini-code:free",
    "stepfun/step-3.7-flash:free",
]

# 端点定义
ENDPOINTS = [
    {
        "name": "lmstudio",
        "base_url": "http://localhost:1234/v1",
        "models": LMSTUDIO_MODELS,
        "free_suffix": None,
        "auth_header": LMSTUDIO_AUTH_HEADER,
        "timeout": PROBE_TIMEOUT_LOCAL,
        "priority": 2,  # 本地 LM Studio，低于 KILO（用户指定 KILO 免费模型）
    },
    {
        "name": "opencode",
        "base_url": "https://opencode.ai/zen/v1",
        "models": OPENCODE_MODELS,
        "free_suffix": OPENCODE_FREE_SUFFIX,
        "auth_header": None,
        "timeout": PROBE_TIMEOUT_REMOTE,
        "priority": 1,
    },
    {
        "name": "kilo",
        "base_url": "https://api.kilo.ai/api/gateway",
        "models": KILO_MODELS,
        "free_suffix": KILO_FREE_SUFFIX,
        "auth_header": KILO_AUTH_HEADER,
        "timeout": PROBE_TIMEOUT_REMOTE,
        "priority": 0,  # KILO 免费模型最高优先级（用户指定）
    },
]


class ModelHealth(str, Enum):
    """模型健康状态。"""
    HEALTHY = "healthy"       # 正常可用
    DEGRADED = "degraded"     # 偶尔失败，仍可尝试
    FAILED = "failed"         # 连续失败，冷却中
    UNKNOWN = "unknown"       # 未探测


@dataclass
class ModelEntry:
    """模型池中的单个模型条目。"""
    base_url: str
    model: str
    provider: str
    priority: int = 0
    health: ModelHealth = ModelHealth.UNKNOWN
    consecutive_failures: int = 0
    consecutive_successes: int = 0
    last_success_time: float = 0.0
    last_failure_time: float = 0.0
    last_probe_time: float = 0.0
    cooldown_until: float = 0.0       # 冷却截止时间戳
    total_requests: int = 0
    total_successes: int = 0
    total_failures: int = 0
    auth_header: Optional[str] = None

    @property
    def success_rate(self) -> float:
        if self.total_requests == 0:
            return 0.0
        return self.total_successes / self.total_requests

    @property
    def is_available(self) -> bool:
        """当前是否可用（健康或降级且冷却已过）。"""
        if self.health == ModelHealth.FAILED:
            return time.time() >= self.cooldown_until
        return self.health in (ModelHealth.HEALTHY, ModelHealth.DEGRADED, ModelHealth.UNKNOWN)

    @property
    def sort_key(self) -> tuple:
        """排序键：健康度 → 优先级 → 成功率 → 最近成功时间。"""
        health_order = {
            ModelHealth.HEALTHY: 0,
            ModelHealth.DEGRADED: 1,
            ModelHealth.UNKNOWN: 2,
            ModelHealth.FAILED: 3,
        }
        return (
            health_order.get(self.health, 9),
            self.priority,
            -self.success_rate,
            -self.last_success_time,
        )


class ModelPool:
    """模型池管理器 — 动态发现、健康追踪、自动切换。

    使用方式：
        pool = ModelPool()
        pool.discover()                    # 初始发现
        entry = pool.acquire()             # 获取最佳可用模型
        pool.report_ok(entry)              # 报告成功
        pool.report_fail(entry)            # 报告失败
        pool.refresh()                     # 周期性重探测
    """

    # 公开默认值（供测试和外部引用，EngineConfig 覆盖时作为 fallback）
    FAIL_THRESHOLD = 3
    COOLDOWN_BASE = 60.0
    COOLDOWN_CAP = 1800.0  # 30 分钟
    RECOVER_THRESHOLD = 2
    REFRESH_INTERVAL = 300.0  # 5 分钟
    SAVE_INTERVAL = 50  # 每 50 次 report_ok 周期性保存
    # 环境变量覆盖
    ENV_REFRESH_INTERVAL = "YZT_MODEL_POOL_REFRESH_INTERVAL"
    ENV_SAVE_INTERVAL = "YZT_MODEL_POOL_SAVE_INTERVAL"

    def __init__(self) -> None:
        self._entries: list[ModelEntry] = []
        self._lock = threading.RLock()  # 可重入锁，允许 save_state 在 report_fail 锁内调用
        self._last_refresh_time: float = 0.0
        self._current_entry: Optional[ModelEntry] = None
        self._data_dir: Optional[str] = None  # 延迟从 EngineConfig 获取
        self._config_fail_threshold: Optional[int] = None
        self._config_cooldown_base: Optional[float] = None
        self._config_cooldown_cap: Optional[float] = None
        self._config_recover_threshold: Optional[int] = None
        self._config_refresh_interval: Optional[float] = None
        self._config_save_interval: Optional[int] = None
        self._request_count: int = 0
        # 环境变量覆盖刷新间隔（最高优先级）
        try:
            env_val = os.environ.get(self.ENV_REFRESH_INTERVAL)
            if env_val is not None:
                self._config_refresh_interval = float(env_val)
        except ValueError:
            pass
        # 环境变量覆盖保存间隔（最高优先级）
        try:
            env_val = os.environ.get(self.ENV_SAVE_INTERVAL)
            if env_val is not None:
                self._config_save_interval = int(env_val)
        except ValueError:
            pass

    @property
    def _fail_threshold(self) -> int:
        if self._config_fail_threshold is not None:
            return self._config_fail_threshold
        try:
            from auto_evolve.engine.config import engine_config
            return engine_config().model_pool_fail_threshold
        except Exception:
            return self.FAIL_THRESHOLD

    @property
    def _cooldown_base(self) -> float:
        if self._config_cooldown_base is not None:
            return self._config_cooldown_base
        try:
            from auto_evolve.engine.config import engine_config
            return engine_config().model_pool_cooldown_base
        except Exception:
            return self.COOLDOWN_BASE

    @property
    def _cooldown_cap(self) -> float:
        if self._config_cooldown_cap is not None:
            return self._config_cooldown_cap
        try:
            from auto_evolve.engine.config import engine_config
            return engine_config().model_pool_cooldown_cap
        except Exception:
            return self.COOLDOWN_CAP

    @property
    def _recover_threshold(self) -> int:
        if self._config_recover_threshold is not None:
            return self._config_recover_threshold
        try:
            from auto_evolve.engine.config import engine_config
            return engine_config().model_pool_recover_threshold
        except Exception:
            return self.RECOVER_THRESHOLD

    @property
    def _refresh_interval(self) -> float:
        if self._config_refresh_interval is not None:
            return self._config_refresh_interval
        try:
            from auto_evolve.engine.config import engine_config
            return engine_config().model_pool_refresh_interval
        except Exception:
            return self.REFRESH_INTERVAL

    @property
    def _save_interval(self) -> int:
        if self._config_save_interval is not None:
            return self._config_save_interval
        try:
            from auto_evolve.engine.config import engine_config
            return engine_config().model_pool_save_interval
        except Exception:
            return self.SAVE_INTERVAL

    @property
    def entries(self) -> list[ModelEntry]:
        """当前所有模型条目（快照）。"""
        with self._lock:
            return list(self._entries)

    @property
    def current(self) -> Optional[ModelEntry]:
        """当前活跃模型。"""
        with self._lock:
            return self._current_entry

    def discover(self) -> int:
        """从所有来源探测可用模型，构建模型池。

        Returns:
            发现的可用模型数量。
        """
        new_entries: list[ModelEntry] = []

        # YZT_PROBE_LOCAL_ONLY=1：只探测本地端点（lmstudio），跳过远程 KILO/opencode。
        # 背景：远程 HTTPS 探测在沙箱代理下 ssl.wrap_socket 握手可能永久挂起
        # （实测 faulthandler 栈停在 _probe_entry→urlopen→ssl.wrap_socket），
        # 拖垮整个探测阶段 → 进化长期卡死。用本地模型做主力时无需探测远程。
        _local_only = os.environ.get("YZT_PROBE_LOCAL_ONLY", "") == "1"
        for ep in ENDPOINTS:
            if _local_only and not str(ep["base_url"]).startswith(
                ("http://localhost", "http://127.0.0.1")
            ):
                logger.info("跳过远程端点探测(YZT_PROBE_LOCAL_ONLY): %s", ep["name"])
                continue
            candidates = self._build_candidates(ep)
            for model in candidates:
                entry = ModelEntry(
                    base_url=ep["base_url"],
                    model=model,
                    provider=ep["name"],
                    priority=ep["priority"],
                    auth_header=ep.get("auth_header"),
                )
                # 快速探测
                if self._probe_entry(entry, timeout=ep["timeout"]):
                    entry.health = ModelHealth.HEALTHY
                    entry.last_probe_time = time.time()
                    entry.last_success_time = time.time()
                    new_entries.append(entry)
                    logger.info(
                        "  [POOL+] %s/%s (priority=%d)",
                        ep["name"], model, ep["priority"],
                    )
                else:
                    entry.health = ModelHealth.FAILED
                    entry.last_probe_time = time.time()
                    entry.cooldown_until = time.time() + self._cooldown_base
                    # 仍然加入池中，但标记为不可用（后续 refresh 可能恢复）
                    new_entries.append(entry)

        # 环境变量指定的额外模型
        env_models = self._discover_env_models()
        for entry in env_models:
            if self._probe_entry(entry, timeout=PROBE_TIMEOUT_LOCAL):
                entry.health = ModelHealth.HEALTHY
                entry.last_probe_time = time.time()
                entry.last_success_time = time.time()
                new_entries.append(entry)
                logger.info("  [POOL+] %s/%s (env)", entry.provider, entry.model)

        with self._lock:
            # 首次 discover 且无条目时，加载历史状态作为基础
            if not self._entries:
                historical = self.load_state()
                if historical:
                    self._entries = historical
            # 合并：保留已有条目的健康统计，更新探测结果
            merged = self._merge_entries(self._entries, new_entries)
            self._entries = merged
            self._last_refresh_time = time.time()
            # 持久化：discover 完成后保存最新状态
            self._auto_save()

        available = sum(1 for e in self.entries if e.is_available)
        logger.info("模型池发现完成: %d 个模型, %d 个可用", len(self.entries), available)
        return available

    def refresh(self) -> int:
        """周期性重探测：刷新可用列表，发现新模型，移除下线模型。

        仅在距上次 discover/refresh 超过 refresh_interval 后才执行。
        Returns:
            当前可用模型数量。
        """
        elapsed = time.time() - self._last_refresh_time
        if elapsed < self._refresh_interval:
            logger.debug("距上次刷新仅 %.0fs，跳过重探测", elapsed)
            return sum(1 for e in self.entries if e.is_available)

        logger.info("模型池重探测（距上次 %.0fs）...", elapsed)
        return self.discover()

    def acquire(self) -> Optional[ModelEntry]:
        """获取当前最佳可用模型。

        优先级排序：
        0. YZT_FORCE_MODEL 精确指定（格式 provider/model 或纯 model 名）→ 强制使用
        1. 当前模型仍可用 → 继续使用
        2. 按优先级+健康度+成功率排序选择最佳
        3. 无可用模型 → 返回 None
        """
        with self._lock:
            # YZT_FORCE_MODEL 精确覆盖：用户可指定主模型（如 lmstudio/t1）。
            # 只在环境变量存在时生效；匹配不到仍回退自动选择，不影响其他调用方。
            _force = os.environ.get("YZT_FORCE_MODEL", "").strip()
            if _force:
                _fb = self._entries
                _hit = None
                for e in _fb:
                    if _force == f"{e.provider}/{e.model}" or _force == e.model:
                        _hit = e
                        break
                if _hit is not None:
                    logger.info(
                        "主模型强制指定: YZT_FORCE_MODEL=%s → %s/%s (%s, health=%s)",
                        _force, _hit.provider, _hit.model, _hit.base_url,
                        _hit.health.value,
                    )
                    self._current_entry = _hit
                    return _hit
                logger.warning(
                    "YZT_FORCE_MODEL=%s 未匹配到可用条目，回退自动选择", _force
                )

            # 当前模型仍可用 → 继续使用
            if self._current_entry and self._current_entry.is_available:
                return self._current_entry

            # 排序选择最佳
            available = [e for e in self._entries if e.is_available]
            if not available:
                logger.warning("模型池无可用模型！")
                return None

            available.sort(key=lambda e: e.sort_key)
            self._current_entry = available[0]
            logger.info(
                "模型切换: → %s/%s (health=%s, success_rate=%.1f%%)",
                self._current_entry.provider,
                self._current_entry.model,
                self._current_entry.health.value,
                self._current_entry.success_rate * 100,
            )
            return self._current_entry

    def report_ok(self, entry: ModelEntry) -> None:
        """报告模型调用成功。"""
        with self._lock:
            entry.consecutive_failures = 0
            entry.consecutive_successes += 1
            entry.total_requests += 1
            entry.total_successes += 1
            entry.last_success_time = time.time()

            saved_by_transition = False

            # DEGRADED 恢复为 HEALTHY
            if entry.health == ModelHealth.DEGRADED and entry.consecutive_successes >= self._recover_threshold:
                entry.health = ModelHealth.HEALTHY
                logger.info(
                    "模型恢复: %s/%s DEGRADED → HEALTHY",
                    entry.provider, entry.model,
                )
                # 持久化：恢复状态转换时自动保存
                self._auto_save()
                saved_by_transition = True

            # FAILED 冷却后恢复为 DEGRADED
            if entry.health == ModelHealth.FAILED:
                entry.health = ModelHealth.DEGRADED
                entry.cooldown_until = 0
                logger.info(
                    "模型恢复: %s/%s FAILED → DEGRADED (冷却后成功)",
                    entry.provider, entry.model,
                )
                # 持久化：恢复状态转换时自动保存
                self._auto_save()
                saved_by_transition = True

            # 无状态转换时：周期性自动保存
            if not saved_by_transition:
                self._request_count += 1
                if self._request_count >= self._save_interval:
                    self._auto_save()
                    self._request_count = 0

    def report_fail(self, entry: ModelEntry) -> None:
        """报告模型调用失败，触发健康状态更新和可能的模型切换。"""
        with self._lock:
            entry.consecutive_failures += 1
            entry.consecutive_successes = 0
            entry.total_requests += 1
            entry.total_failures += 1
            entry.last_failure_time = time.time()

            saved_by_transition = False

            if entry.consecutive_failures >= self._fail_threshold:
                # 指数退避冷却
                cooldown = min(
                    self._cooldown_base * (2 ** (entry.consecutive_failures - self._fail_threshold)),
                    self._cooldown_cap,
                )
                entry.cooldown_until = time.time() + cooldown
                entry.health = ModelHealth.FAILED
                logger.warning(
                    "模型失败: %s/%s → FAILED (连续%d次失败, 冷却%.0fs)",
                    entry.provider, entry.model,
                    entry.consecutive_failures, cooldown,
                )
                # 强制切换当前模型
                if self._current_entry and self._current_entry.model == entry.model:
                    self._current_entry = None
                # 持久化：FAILED 状态转换时自动保存
                self._auto_save()
                saved_by_transition = True
            elif entry.consecutive_failures >= 1:
                entry.health = ModelHealth.DEGRADED
                logger.info(
                    "模型降级: %s/%s → DEGRADED (连续%d次失败)",
                    entry.provider, entry.model,
                    entry.consecutive_failures,
                )

            # 无状态转换保存时：周期性自动保存
            if not saved_by_transition:
                self._request_count += 1
                if self._request_count >= self._save_interval:
                    self._auto_save()
                    self._request_count = 0

    def status(self) -> dict:
        """返回模型池状态摘要。"""
        with self._lock:
            entries_info = []
            for e in sorted(self._entries, key=lambda x: x.sort_key):
                entries_info.append({
                    "provider": e.provider,
                    "model": e.model,
                    "health": e.health.value,
                    "available": e.is_available,
                    "success_rate": f"{e.success_rate:.1%}",
                    "consecutive_failures": e.consecutive_failures,
                    "total_requests": e.total_requests,
                })
            current_info = None
            if self._current_entry:
                ce = self._current_entry
                current_info = {
                    "provider": ce.provider,
                    "model": ce.model,
                    "health": ce.health.value,
                }
            return {
                "total_models": len(self._entries),
                "available_models": sum(1 for e in self._entries if e.is_available),
                "current": current_info,
                "entries": entries_info,
                "last_refresh": self._last_refresh_time,
                "request_count": self._request_count,
                "save_interval": self._save_interval,
            }

    # ─── 持久化 ───

    _STATE_FILENAME = "model_pool_state.json"

    def _get_data_dir(self) -> Optional[str]:
        """获取数据目录（延迟从 EngineConfig 获取）。"""
        if self._data_dir is not None:
            return self._data_dir
        try:
            from auto_evolve.engine.config import engine_config
            self._data_dir = engine_config().data_dir
        except Exception:
            return None
        return self._data_dir

    def save_state(self) -> None:
        """将当前模型健康状态持久化到磁盘。

        保存内容：每个条目的健康状态、统计计数、冷却时间。
        用途：跨重启保留健康统计，避免冷启动丢失。
        """
        data_dir = self._get_data_dir()
        if data_dir is None:
            logger.debug("save_state: 无 data_dir，跳过持久化")
            return
        try:
            os.makedirs(data_dir, exist_ok=True)
            with self._lock:
                entries_data = []
                for e in self._entries:
                    entries_data.append({
                        "base_url": e.base_url,
                        "model": e.model,
                        "provider": e.provider,
                        "priority": e.priority,
                        "health": e.health.value,
                        "consecutive_failures": e.consecutive_failures,
                        "consecutive_successes": e.consecutive_successes,
                        "total_requests": e.total_requests,
                        "total_successes": e.total_successes,
                        "total_failures": e.total_failures,
                        "last_success_time": e.last_success_time,
                        "last_failure_time": e.last_failure_time,
                        "last_probe_time": e.last_probe_time,
                        "cooldown_until": e.cooldown_until,
                        "auth_header": e.auth_header,
                    })
                state = {
                    "version": 2,
                    "saved_at": time.time(),
                    "entries": entries_data,
                    "request_count": self._request_count,
                }
            state_path = os.path.join(data_dir, self._STATE_FILENAME)
            with open(state_path, "w", encoding="utf-8") as fh:
                json.dump(state, fh, ensure_ascii=False, indent=2)
            logger.debug("save_state: 已保存 %d 个条目到 %s", len(entries_data), state_path)
        except Exception as exc:
            logger.warning("save_state 失败: %s", exc)

    def load_state(self) -> list[ModelEntry]:
        """从磁盘加载历史模型健康状态。

        Returns:
            恢复的 ModelEntry 列表。文件不存在或损坏时返回空列表。
        用途：discover 前加载，通过 _merge_entries 与探测结果合并，
             保留历史统计同时更新探测状态。
        """
        data_dir = self._get_data_dir()
        if data_dir is None:
            logger.debug("load_state: 无 data_dir，跳过加载")
            return []
        try:
            state_path = os.path.join(data_dir, self._STATE_FILENAME)
            if not os.path.exists(state_path):
                logger.debug("load_state: 状态文件不存在 %s", state_path)
                return []
            with open(state_path, "r", encoding="utf-8") as fh:
                state = json.load(fh)
            if not isinstance(state, dict) or state.get("version") not in (1, 2):
                logger.warning("load_state: 版本不匹配，跳过")
                return []
            entries = []
            for e_data in state.get("entries", []):
                try:
                    health_str = e_data.get("health", "unknown")
                    try:
                        health = ModelHealth(health_str)
                    except ValueError:
                        health = ModelHealth.UNKNOWN
                    entry = ModelEntry(
                        base_url=e_data["base_url"],
                        model=e_data["model"],
                        provider=e_data.get("provider", "unknown"),
                        priority=e_data.get("priority", 0),
                        health=health,
                        consecutive_failures=e_data.get("consecutive_failures", 0),
                        consecutive_successes=e_data.get("consecutive_successes", 0),
                        total_requests=e_data.get("total_requests", 0),
                        total_successes=e_data.get("total_successes", 0),
                        total_failures=e_data.get("total_failures", 0),
                        last_success_time=e_data.get("last_success_time", 0.0),
                        last_failure_time=e_data.get("last_failure_time", 0.0),
                        last_probe_time=e_data.get("last_probe_time", 0.0),
                        cooldown_until=e_data.get("cooldown_until", 0.0),
                        auth_header=e_data.get("auth_header"),
                    )
                    entries.append(entry)
                except (KeyError, TypeError) as exc:
                    logger.debug("load_state: 跳过无效条目: %s", exc)
            # v2 新增：恢复周期性保存计数器（v1 格式默认归零）
            self._request_count = state.get("request_count", 0)
            logger.info("load_state: 从 %s 恢复 %d 个条目", state_path, len(entries))
            return entries
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("load_state 失败: %s", exc)
            return []

    # ─── 内部方法 ───

    def _auto_save(self) -> None:
        """在锁外执行 save_state（避免死锁）。"""
        try:
            self.save_state()
        except Exception as exc:
            logger.debug("_auto_save 失败: %s", exc)

    def _probe_entry(self, entry: ModelEntry, timeout: float = PROBE_TIMEOUT_REMOTE) -> bool:
        """探测单个模型条目是否可用。"""
        try:
            payload = json.dumps({
                "model": entry.model,
                "messages": [{"role": "user", "content": "hi"}],
                "max_tokens": 5,
                "stream": False,
            }, ensure_ascii=False).encode("utf-8")
            headers = {
                "Content-Type": "application/json",
                "User-Agent": "YANZHITI-RSI/1.0",
            }
            if entry.auth_header:
                headers["Authorization"] = entry.auth_header
            req = urllib.request.Request(
                f"{entry.base_url}/chat/completions",
                data=payload,
                headers=headers,
            )
            resp = urllib.request.urlopen(req, timeout=timeout)
            body = json.loads(resp.read().decode("utf-8"))
            choices = body.get("choices") or []
            if not choices:
                return False
            return True
        except Exception:
            return False

    def _build_candidates(self, ep: dict) -> list[str]:
        """合并静态列表与 /models 动态发现结果（保序去重）。"""
        dynamic = self._fetch_remote_model_ids(
            ep["base_url"], ep.get("auth_header"), ep.get("free_suffix"),
        )
        static = ep["models"]
        if dynamic:
            dynamic_set = set(dynamic)
            candidates = (
                [m for m in static if m in dynamic_set]
                + [m for m in static if m not in dynamic_set]
                + [m for m in dynamic if m not in set(static)]
            )
        else:
            candidates = list(static)

        seen = set()
        ordered = []
        for m in candidates:
            if m and m not in seen:
                seen.add(m)
                # 过滤嵌入/重排序等非聊天模型
                m_lower = m.lower()
                if any(p in m_lower for p in _EXCLUDED_MODEL_PATTERNS):
                    continue
                ordered.append(m)
        return ordered

    def _fetch_remote_model_ids(
        self, base_url: str, auth_header: Optional[str] = None,
        free_suffix: Optional[tuple] = None,
    ) -> list[str]:
        """从 /models 端点动态拉取模型 ID 列表。"""
        try:
            headers = {"User-Agent": "YANZHITI-RSI/1.0"}
            if auth_header:
                headers["Authorization"] = auth_header
            req = urllib.request.Request(f"{base_url}/models", headers=headers)
            with urllib.request.urlopen(req, timeout=MODELS_LIST_TIMEOUT) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            ids = [m.get("id", "") for m in data.get("data", []) if m.get("id")]
            # 筛选免费模型
            if free_suffix:
                ids = [m for m in ids if m.endswith(free_suffix)]
            return ids
        except Exception as exc:
            logger.debug("/models 动态发现失败(%s): %s", base_url, exc)
            return []

    def _discover_env_models(self) -> list[ModelEntry]:
        """从环境变量发现额外模型配置。"""
        entries = []
        # YZT_EXTRA_MODELS 格式: "base_url|model|provider,base_url|model|provider"
        extra = os.environ.get("YZT_EXTRA_MODELS", "")
        if not extra:
            return entries
        for item in extra.split(","):
            parts = item.strip().split("|")
            if len(parts) >= 2:
                base_url = parts[0].strip()
                model = parts[1].strip()
                provider = parts[2].strip() if len(parts) > 2 else "custom"
                auth = os.environ.get(f"YZT_EXTRA_AUTH_{provider.upper()}", "")
                entries.append(ModelEntry(
                    base_url=base_url,
                    model=model,
                    provider=provider,
                    priority=10,  # 环境变量模型优先级较低
                    auth_header=auth if auth else None,
                ))
        return entries

    def _merge_entries(
        self, old_entries: list[ModelEntry], new_entries: list[ModelEntry],
    ) -> list[ModelEntry]:
        """合并新旧条目，保留旧条目的健康统计。"""
        old_map = {(e.base_url, e.model): e for e in old_entries}
        merged = []
        for ne in new_entries:
            key = (ne.base_url, ne.model)
            if key in old_map:
                oe = old_map[key]
                # 更新探测结果但保留统计
                old_health = oe.health
                oe.health = ne.health
                # priority 以代码/端点的当前定义为准（ne），不能用历史 oe 的旧值：
                # 否则修改 ENDPOINTS 的 priority（如把 kilo 提为 0）对已存在条目
                # 永远不生效，acquire 仍按过期优先级选中旧模型（实测选中了 2B 的
                # lmstudio/kicad-gemma4-e2b-v3 而非 kilo）。
                oe.priority = ne.priority
                oe.last_probe_time = ne.last_probe_time
                if ne.health == ModelHealth.HEALTHY and old_health != ModelHealth.HEALTHY:
                    oe.last_success_time = ne.last_success_time
                    oe.cooldown_until = 0  # 恢复健康，清除冷却
                elif ne.health == ModelHealth.FAILED:
                    # 探测失败，继承新条目的冷却时间
                    oe.cooldown_until = ne.cooldown_until
                merged.append(oe)
            else:
                merged.append(ne)
        return merged


# ─── 全局单例 ───

_pool_instance: Optional[ModelPool] = None
_pool_lock = threading.Lock()


def get_model_pool() -> ModelPool:
    """获取全局 ModelPool 单例。"""
    global _pool_instance
    with _pool_lock:
        if _pool_instance is None:
            _pool_instance = ModelPool()
        return _pool_instance


def refresh_and_switch_model(
    pool: Optional[ModelPool],
    llm: Any,
    adapter: Any = None,
) -> None:
    """模型池周期性重探测 + 自动切换 + 重新探测模型能力。

    将 refresh → acquire → switch_model → probe_model 流程封装为
    单一调用，消除 start_rsi.py / rsi_daemon.py 中的重复代码。

    Args:
        pool: ModelPool 实例，为 None 时静默返回。
        llm: LLM 客户端（需有 base_url/model/switch_model 属性和方法）。
        adapter: LlmRsiAdapter 实例，为 None 时跳过 probe_model。
    """
    if pool is None or llm is None:
        return
    pool.refresh()
    entry = pool.acquire()
    if entry is None:
        return
    if not hasattr(llm, "switch_model"):
        return
    cur = pool.current
    if cur is None:
        return
    if cur.base_url == llm.base_url and cur.model == llm.model:
        return
    # 模型切换
    logger.info("模型池触发切换: %s/%s → %s/%s",
                llm.base_url.split("//")[-1], llm.model,
                cur.base_url.split("//")[-1], cur.model)
    llm.switch_model(cur.base_url, cur.model, cur.auth_header or "")
    # 切换后重新探测模型能力
    if adapter is not None:
        try:
            profile = adapter.probe_model()
            logger.info("新模型能力画像: json=%s instr=%s strategy=%s",
                        profile.json_reliability.value,
                        profile.instruction_following.value,
                        profile.parser_strategy)
        except Exception:
            pass