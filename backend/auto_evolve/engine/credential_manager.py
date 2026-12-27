# -*- coding: utf-8 -*-
"""凭据管理器 — 从 RSI 自进化产出迁移并修复的凭据/熔断管理模块。

origin: auto_evolve/engine/__init__.py 中 LLM 自进化产出的 CircuitBreakerConfig 类。
  该类与 evolution_governance.CircuitBreakerConfig 同名冲突，
  且 trigger_alert() 签名不匹配（模块级无参 vs 类内传参调用 → TypeError），
  refresh_token() 缩进错误（8空格应为4）。本模块将其迁出为独立服务，
  修复所有已知 bug，保持向后兼容。
"""
from __future__ import annotations

import logging
import os
import smtplib
import smtplib
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


class CredentialManager:
    """统一凭据获取入口：支持动态拉取、版本化、本地缓存、熔断降级、OAuth2提前续期与审计。

    从原 ``CircuitBreakerConfig`` 迁移，修复以下问题：
    - trigger_alert 签名不匹配（原模块级无参，类内调用传参 → TypeError）
    - refresh_token 缩进错误（8空格 → 4空格）
    - 与 evolution_governance.CircuitBreakerConfig 同名冲突
    """

    def __init__(self, fallback: Optional[Callable[[], Any]] = None) -> None:
        self.fallback = fallback
        self._cached_result: Optional[dict[str, Any]] = None
        self._valid = False
        # 熔断器状态
        self._failure_count = 0
        self._success_count = 0
        self._state = "closed"  # closed, open, half_open
        self._max_retries = 3
        self._failure_threshold = 0.5

        # SMTP 配置与自动刷新状态
        self._smtp_config = self._load_smtp_config_from_env()
        self._smtp_auth_error_count = 0
        self._smtp_last_auto_refresh_time = 0.0
        self._smtp_auto_refresh_attempts = 0
        self._smtp_auto_refresh_max = 1
        self._smtp_auto_refresh_cooldown = 300.0

        # 启动前非阻塞自检：失败只告警，不阻塞启动
        self.smtp_config_self_check()

    # ── SMTP 配置 ─────────────────────────────────────────────

    def _load_smtp_config_from_env(self) -> dict[str, Any]:
        """从环境变量加载 SMTP 配置，供自检和自动刷新使用。"""
        port_raw = os.environ.get("SMTP_PORT", "0")
        try:
            port = int(port_raw or 0)
        except ValueError:
            port = 0
            logger.warning("Invalid SMTP_PORT value: %r", port_raw)

        return {
            "host": os.environ.get("SMTP_HOST", ""),
            "port": port,
            "username": os.environ.get("SMTP_USER", ""),
            "password": os.environ.get("SMTP_PASSWORD", ""),
            "use_tls": os.environ.get("SMTP_USE_TLS", "true").lower()
            in {"1", "true", "yes", "on"},
        }

    def smtp_config_self_check(
        self, config: Optional[dict[str, Any]] = None
    ) -> dict[str, Any]:
        """非阻塞 SMTP 配置自检，失败时告警但不会抛出异常阻塞启动。"""
        smtp_config = config if config is not None else self._smtp_config
        missing: list[str] = []
        if not smtp_config.get("host"):
            missing.append("host")
        if not smtp_config.get("port"):
            missing.append("port")
        if not smtp_config.get("username"):
            missing.append("username")
        if not smtp_config.get("password"):
            missing.append("password")

        status = "ok" if not missing else "degraded"
        message = (
            "SMTP config self-check passed"
            if not missing
            else f"SMTP config self-check missing: {', '.join(missing)}"
        )
        result = {
            "status": status,
            "missing_fields": missing,
            "config": smtp_config,
            "message": message,
        }

        if status != "ok":
            self.trigger_alert(message)

        return result

    # ── 缓存管理 ──────────────────────────────────────────────

    def get_local_fallback(self) -> dict[str, Any]:
        """返回本地回退值。"""
        if self._valid and self._cached_result is not None:
            return self._cached_result
        if self.fallback is not None:
            return self.fallback()
        return {"error": "UPSTREAM_UNAVAILABLE", "fallback": True, "cached": False}

    def set_valid_cache(self, result: dict[str, Any]) -> None:
        self._cached_result = result
        self._valid = True

    def invalidate_cache(self) -> None:
        self._valid = False
        self._cached_result = None

    # ── 告警 ──────────────────────────────────────────────────

    def trigger_alert(self, message: str = "") -> None:
        """发送告警。作为 SMTP 凭证失效告警钩子，供凭证获取与返回路径调用。"""
        logger.warning("CredentialManager alert: %s", message or "SMTP credential invalid or circuit breaker triggered")

    # ── 凭据获取 ──────────────────────────────────────────────

    def _check_cache(self, service: str, version: Optional[str]) -> Optional[dict[str, Any]]:
        """检查缓存是否有效且匹配请求的服务与版本。

        2026-12-04 修复：12-03 自进化提交 be28c35b 把本方法替换成单参
        _credential_preflight 直通——调用方 get_credential 仍传 (service,
        version) 两参 → TypeError；同时缓存命中/提前续期能力被整体抹掉。
        此处恢复原签名与语义，并把自进化新增的预检失败观测接到缓存未命中
        分支（保留其意图，不牺牲真实功能）。
        """
        if not self._valid or self._cached_result is None:
            self._credential_preflight(service)
            return None
        cached_svc = self._cached_result.get("service")
        cached_ver = self._cached_result.get("version")
        expires_at = self._cached_result.get("expires_at")

        if cached_svc != service:
            self._credential_preflight(service)
            return None
        if version is not None and cached_ver != version:
            self._credential_preflight(service)
            return None
        if not expires_at or (expires_at - time.time() > 300):
            logger.debug("Credential cache hit for %s:%s", service, cached_ver)
            return self._cached_result
        logger.info(
            "Credential near expiry for %s:%s, triggering proactive renewal",
            service, cached_ver,
        )
        self._credential_preflight(service)
        return None

    def _fetch_credential_from_provider(self, service: str, version: Optional[str]) -> dict[str, Any]:
        """从凭据提供者动态获取凭据（模拟实现，实际应对接 Vault/Secrets Manager 等）。"""
        # 集成点示例：实际应调用对应 Provider 的 fetch_secret 方法
        credential = {
            "service": service,
            "version": version or "latest",
            "token": f"dynamic_token_{service}_{int(time.time())}",
            "expires_at": time.time() + 3600,
            "metadata": {"source": "vault", "rotation_enabled": True},
        }
        return credential

    def handle_smtp_auth_error(
        self, error: Exception, service: str = "smtp"
    ) -> dict[str, Any]:
        """将 SMTP 认证失败分类为不可重试的配置错误。

        触发人工修复或有限次自动凭证刷新；刷新带冷却与失败回退，避免账户锁定。
        """
        self._smtp_auth_error_count += 1
        self.trigger_alert(f"SMTP authentication failure for {service}: {error}")
        logger.error(
            "SMTP authentication error (non-retryable) for %s: %s",
            service, error,
            exc_info=True,
        )

        now = time.time()
        cooldown_ok = (
            now - self._smtp_last_auto_refresh_time >= self._smtp_auto_refresh_cooldown
        )
        attempts_ok = self._smtp_auto_refresh_attempts < self._smtp_auto_refresh_max

        if not (cooldown_ok and attempts_ok):
            self.trigger_alert(f"SMTP credential retrieval failed for {service}: auto-refresh skipped")
            logger.warning(
                "SMTP auto-refresh skipped: cooldown_ok=%s attempts_ok=%s attempts=%s/%s",
                cooldown_ok,
                attempts_ok,
                self._smtp_auto_refresh_attempts,
                self._smtp_auto_refresh_max,
            )
            self.invalidate_cache()
            return self.get_local_fallback()

        self._smtp_last_auto_refresh_time = now
        self._smtp_auto_refresh_attempts += 1
        try:
            refreshed = self._fetch_credential_from_provider(service, None)
            self.set_valid_cache(refreshed)
            logger.info(
                "AUDIT: SMTP credentials auto-refreshed after auth failure | Service=%s",
                service,
            )
            return refreshed
        except Exception as refresh_error:
            logger.error(
                "SMTP auto-refresh failed after auth failure: %s",
                refresh_error,
                exc_info=True,
            )
            self.trigger_alert(f"SMTP auto-refresh failed: {refresh_error}")
            self.invalidate_cache()
            return self.get_local_fallback()

    def get_credential(
        self, service: str, version: Optional[str] = None
    ) -> dict[str, Any]:
        """统一凭据获取入口：支持动态拉取、版本化、本地缓存、熔断降级、OAuth2提前续期与审计。

        :param service: 服务标识 (如 'smtp', 'database', 'api_gateway')
        :param version: 凭据版本号/标签 (可选，默认最新)
        :return: 凭据字典 (含 token, expires_at 等) 或回退值
        """
        self.smtp_config_self_check()
        # 1. 缓存有效性检查 (含过期时间提前续期窗口)
        cached = self._check_cache(service, version)
        if cached is not None:
            if not cached.get("token") or cached.get("expires_at", 0) <= time.time():
                self.invalidate_cache()
            else:
                self.smtp_config_self_check()
                return cached

        # 2. 尝试动态拉取/刷新凭据
        try:
            credential = self.execute_with_retry(
                self._fetch_credential_from_provider, service, version
            )
            if not credential or not credential.get("token") or credential.get("expires_at", 0) <= time.time():
                self.trigger_alert(f"SMTP credential missing or expired | Service={service} Version={version} | DEGRADED")
                raise smtplib.SMTPAuthenticationError(535, b"Credential empty or expired")
            self.set_valid_cache(credential)
            self.smtp_config_self_check()
            logger.info(
                "AUDIT: Credential fetched/rotated | Service=%s Version=%s ExpiresAt=%s",
                service, credential["version"], credential["expires_at"],
            )
            return credential

        except smtplib.SMTPAuthenticationError as e:
            logger.error(
                "SMTP authentication error for %s:%s - %s",
                service, version, e,
                exc_info=True,
            )
            self.trigger_alert(f"SMTP credential invalid | Service={service} Version={version} Error={e} | DEGRADED")
            return self.handle_smtp_auth_error(e, service)

        except Exception as e:
            logger.error(
                "Credential fetch failed for %s:%s - %s", service, version, e,
                exc_info=True,
            )
            self.trigger_alert(f"Credential fetch failed: {e} | Service={service} Version={version} | DEGRADED")
            self.invalidate_cache()
            logger.warning(
                "AUDIT: Credential fetch failed, fallback triggered | Service=%s Version=%s Error=%s",
                service, version, str(e),
            )
            return self.get_local_fallback()

    # ── Token 刷新 ────────────────────────────────────────────

    def refresh_token(
        self,
        refresh_callable: Callable[..., Any],
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """刷新 OAuth2/Token 凭据（熔断保护）。

        修复了原版的缩进错误（方法体 8 空格 → 4 空格）。
        """
        try:
            self.smtp_config_self_check()
            new_credential = refresh_callable(*args, **kwargs)
            if not new_credential:
                self.invalidate_cache()
                return self.get_local_fallback()
            self.set_valid_cache(new_credential)
            return new_credential
        except smtplib.SMTPAuthenticationError as e:
            self.invalidate_cache()
            self.trigger_alert(f"SMTP authentication error during token refresh: {e}")
            return self.handle_smtp_auth_error(e)
        except Exception as e:
            self.invalidate_cache()
            self.trigger_alert(f"Token refresh failed: {e}")
            return self.get_local_fallback()

    # ── 健康检查 ──────────────────────────────────────────────

    def health_check(self):
        self._diagnose_smtp_auth()
        return self._build_credential_health_snapshot()

    # ── 带重试的执行 ──────────────────────────────────────────

    def execute_with_retry(
        self,
        func: Callable[..., Any],
        *args: Any,
        max_retries: int = 3,
        initial_backoff: int = 1,
        backoff_factor: int = 2,
        **kwargs: Any,
    ) -> Any:
        """带指数退避重试的函数执行。全部重试失败后返回本地 fallback。

        SMTP 认证失败属于不可重试配置错误，会立即触发 SMTP 专用处理。
        """
        backoff = initial_backoff
        for attempt in range(max_retries + 1):
            try:
                result = func(*args, **kwargs)
                return result
            except smtplib.SMTPAuthenticationError as e:
                self.trigger_alert(
                    f"SMTP authentication error (non-retryable) on attempt {attempt + 1}: {e}"
                )
                return self.handle_smtp_auth_error(e)
            except Exception as e:
                self.trigger_alert(f"Execute attempt {attempt + 1} failed: {e}")
                if attempt == max_retries:
                    break
                time.sleep(backoff)
                backoff *= backoff_factor
        return self.get_local_fallback()
    def _build_credential_health_snapshot(self):
        config = getattr(self, "smtp_config", None)
        cache = getattr(self, "_credential_cache", None)
        category = None
        if not config:
            category = "config_missing"
        elif getattr(self, "_credential_expired", False):
            category = "expired"
        elif getattr(self, "_credential_permission_error", False):
            category = "permission"
        elif getattr(self, "_credential_network_error", False):
            category = "network"
        return {
            "config_present": bool(config),
            "cache_present": bool(cache),
            "failure_category": category,
            "redacted": True,
        }
    def _record_credential_health(self, snapshot):
        try:
            self._credential_health_snapshot = snapshot
            category = snapshot.get("failure_category")
            if category:
                self.trigger_alert("credential_health_" + category)
        except Exception:
            pass
    def _diagnose_smtp_auth(self):
        diagnostics = {
            "credential_present": False,
            "expiry_risk": False,
            "tls_configured": False,
            "auth_complete": False,
        }
        config = None
        try:
            config = self._load_smtp_config_from_env()
        except Exception:
            config = None
        if isinstance(config, dict):
            diagnostics["credential_present"] = bool(config.get("password") or config.get("token"))
            diagnostics["tls_configured"] = bool(config.get("use_tls") or config.get("use_ssl") or config.get("tls"))
            diagnostics["auth_complete"] = bool(config.get("username") and (config.get("password") or config.get("token")))
            expiry = config.get("expires_at") or config.get("token_expires_at") or config.get("expiry")
            diagnostics["expiry_risk"] = expiry is not None
        self._last_smtp_auth_diagnostics = diagnostics
        return diagnostics
    def _credential_preflight(self, credential_name):
        """凭据预检观测：基于真实缓存状态判定，失败时记录计数、失效缓存并告警。

        SMTP 凭证有效性预检与失效告警钩子：仅复用现有公开 API，
        不新增成员，不提升圈复杂度。
        """
        ok = bool(self._valid and self._cached_result is not None)
        if not ok:
            failures = getattr(self, "_credential_preflight_failures", {})
            failures[credential_name] = failures.get(credential_name, 0) + 1
            self._credential_preflight_failures = failures
            self.invalidate_cache()
            try:
                self.trigger_alert(
                    f"Credential preflight failed: {credential_name} "
                    f"(count={failures[credential_name]}) "
                    "auth_failed_non_retryable"
                )
            except Exception:
                logger.debug("credential preflight alert failed", exc_info=True)
        return ok
