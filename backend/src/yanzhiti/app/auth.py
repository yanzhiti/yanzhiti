# -*- coding: utf-8 -*-
"""Authentication module: password hashing, JWT tokens, and FastAPI middleware.

Multi-tenant multi-user design:
- Users are scoped to tenants (organizations)
- Each tenant can have multiple users with different roles (admin, member, viewer)
- JWT tokens include tenant_id and user role for authorization
- Single-user backward compatibility: when no tenant is specified, uses 'default' tenant

Uses only Python stdlib (hashlib, hmac, secrets) to avoid adding new dependencies.
Password is stored as a salted SHA-256 hash in auth.json under SECRET_DIR.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Optional, Dict, Any, List

from fastapi import Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

from ..constant import SECRET_DIR, EnvVarLoader
from ..security.secret_store import (
    AUTH_SECRET_FIELDS,
    decrypt_dict_fields,
    encrypt_dict_fields,
    is_encrypted,
)

logger = logging.getLogger(__name__)

AUTH_FILE = SECRET_DIR / "auth.json"

# Token validity: 7 days (default)
TOKEN_EXPIRY_SECONDS = 7 * 24 * 3600

# Maximum token validity: 100 years (for "permanent" tokens)
TOKEN_EXPIRY_MAX = 100 * 365 * 24 * 3600

# Default tenant for backward compatibility
DEFAULT_TENANT = "default"

# Paths that do NOT require authentication
_PUBLIC_PATHS: frozenset[str] = frozenset(
    {
        "/api/auth/login",
        "/api/auth/status",
        "/api/auth/register",
        "/api/auth/tenants",
        "/api/version",
        "/api/settings/language",
        "/api/settings/upload-limit",
        "/api/frontend_plugin",
        "/api/health",
        # 健康探针必须公开：前端 BackendOfflineBanner 用不带 token 的裸 fetch
        # 探活，局域网来源（非 allow_no_auth_hosts 白名单主机）若需鉴权会
        # 收到 401，被误判为"后端服务连接失败"。
        "/api/healthz",
    },
)

# Prefixes that do NOT require authentication (static assets)
_PUBLIC_PREFIXES: tuple[str, ...] = (
    "/assets/",
    "/logo.png",
    "/yanzhiti-symbol.svg",
    "/api/frontend_plugin/",
)


# ---------------------------------------------------------------------------
# Helpers (reuse SECRET_DIR patterns from envs/store.py)
# ---------------------------------------------------------------------------


def _chmod_best_effort(path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _prepare_secret_parent(path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    _chmod_best_effort(path.parent, 0o700)


# ---------------------------------------------------------------------------
# Password hashing (salted SHA-256, no external deps)
# ---------------------------------------------------------------------------


def _hash_password(
    password: str,
    salt: Optional[str] = None,
) -> tuple[str, str]:
    """Hash *password* with *salt*.  Returns ``(hash_hex, salt_hex)``."""
    if salt is None:
        salt = secrets.token_hex(16)
    h = hashlib.sha256((salt + password).encode("utf-8")).hexdigest()
    return h, salt


def verify_password(password: str, stored_hash: str, salt: str) -> bool:
    """Verify *password* against a stored hash."""
    h, _ = _hash_password(password, salt)
    return hmac.compare_digest(h, stored_hash)


# ---------------------------------------------------------------------------
# Token generation / verification (HMAC-SHA256, no PyJWT needed)
# ---------------------------------------------------------------------------


def _get_jwt_secret() -> str:
    """Return the signing secret, creating one if absent."""
    data = _load_auth_data()
    secret = data.get("jwt_secret", "")
    if not secret:
        secret = secrets.token_hex(32)
        data["jwt_secret"] = secret
        _save_auth_data(data)
    return secret


def create_token(
    username: str,
    tenant_id: str = DEFAULT_TENANT,
    role: str = "member",
    user_id: Optional[str] = None,
    expiry_seconds: Optional[int] = None,
) -> str:
    """Create an HMAC-signed token: ``base64(payload).signature``.

    Args:
        username: The username to encode in the token.
        tenant_id: The tenant ID this user belongs to.
        role: User role in the tenant (admin, member, viewer).
        user_id: Optional unique user ID.
        expiry_seconds: Custom expiry time in seconds.
            Use -1 or 0 for permanent tokens.
            Defaults to TOKEN_EXPIRY_SECONDS (7 days).
    """
    import base64

    if expiry_seconds is None:
        expiry_seconds = TOKEN_EXPIRY_SECONDS
    elif expiry_seconds <= 0:
        # Permanent token: 100 years
        expiry_seconds = TOKEN_EXPIRY_MAX
    else:
        # Cap at maximum allowed expiry
        expiry_seconds = min(expiry_seconds, TOKEN_EXPIRY_MAX)

    secret = _get_jwt_secret()
    # Generate unique token ID (jti) for revocation support
    token_id = secrets.token_hex(16)
    payload = json.dumps(
        {
            "sub": username,
            "tid": tenant_id,
            "role": role,
            "uid": user_id or username,
            "exp": int(time.time()) + expiry_seconds,
            "iat": int(time.time()),
            "jti": token_id,  # JWT ID for individual revocation
        },
    )
    payload_b64 = base64.urlsafe_b64encode(payload.encode()).decode()
    sig = hmac.new(
        secret.encode(),
        payload_b64.encode(),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_token(token: str) -> Optional[Dict[str, Any]]:
    """Verify *token*, return payload dict if valid, ``None`` otherwise.

    Also checks if the token has been revoked (appears in the revocation list).
    """
    import base64

    try:
        parts = token.split(".", 1)
        if len(parts) != 2:
            return None
        payload_b64, sig = parts
        secret = _get_jwt_secret()
        expected_sig = hmac.new(
            secret.encode(),
            payload_b64.encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(sig, expected_sig):
            return None
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        if payload.get("exp", 0) < time.time():
            return None

        # Check if token is revoked
        jti = payload.get("jti")
        if jti and _is_token_revoked(jti):
            return None

        return payload
    except (json.JSONDecodeError, KeyError, ValueError, TypeError) as exc:
        logger.debug("Token verification failed: %s", exc)
        return None


# ---------------------------------------------------------------------------
# Auth data persistence (auth.json in SECRET_DIR)
# ---------------------------------------------------------------------------


def _load_auth_data() -> dict:
    """Load ``auth.json`` from ``SECRET_DIR``.

    Returns the parsed dict, or a sentinel with ``_auth_load_error``
    set to ``True`` when the file exists but cannot be read/parsed so
    that callers can fail closed instead of silently bypassing auth.

    Encrypted fields (``jwt_secret``) are transparently decrypted.
    Legacy plaintext values trigger an automatic re-encryption.
    """
    if AUTH_FILE.is_file():
        try:
            with open(AUTH_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)

            needs_rewrite = any(
                isinstance(data.get(field), str)
                and data.get(field)
                and not is_encrypted(data[field])
                for field in AUTH_SECRET_FIELDS
            )
            data = decrypt_dict_fields(data, AUTH_SECRET_FIELDS)
            if needs_rewrite:
                try:
                    _save_auth_data(data)
                except Exception as enc_err:
                    logger.debug(
                        "Deferred plaintext→encrypted migration for"
                        " auth.json: %s",
                        enc_err,
                    )
            return data
        except (json.JSONDecodeError, OSError) as exc:
            logger.error("Failed to load auth file %s: %s", AUTH_FILE, exc)
            return {"_auth_load_error": True}
    return {}


def _save_auth_data(data: dict) -> None:
    """Save ``auth.json`` to ``SECRET_DIR`` with restrictive permissions.

    Sensitive fields (``jwt_secret``) are encrypted before writing.
    """
    _prepare_secret_parent(AUTH_FILE)
    encrypted_data = encrypt_dict_fields(data, AUTH_SECRET_FIELDS)
    with open(AUTH_FILE, "w", encoding="utf-8") as f:
        json.dump(encrypted_data, f, indent=2, ensure_ascii=False)
    _chmod_best_effort(AUTH_FILE, 0o600)


# ---------------------------------------------------------------------------
# Token revocation (blacklist management)
# ---------------------------------------------------------------------------


def _is_token_revoked(jti: str) -> bool:
    """Check if a token ID (jti) is in the revocation list.

    Uses O(1) dict lookup via revoked_tokens_meta for performance.
    """
    data = _load_auth_data()
    meta = data.get("revoked_tokens_meta", {})
    return jti in meta


def _add_to_revocation_list(jti: str, exp: int) -> None:
    """Add a token ID to the revocation list with its expiry time.

    Uses revoked_tokens_meta dict for O(1) lookups. The revoked_tokens list
    is kept for backwards compatibility but not used for membership checks.
    """
    data = _load_auth_data()
    if data.get("_auth_load_error"):
        return

    # Initialize revoked_tokens_meta if not present
    if "revoked_tokens_meta" not in data:
        data["revoked_tokens_meta"] = {}

    # O(1) check using dict
    if jti not in data["revoked_tokens_meta"]:
        data["revoked_tokens_meta"][jti] = exp

        # Also add to list for backwards compatibility
        if "revoked_tokens" not in data:
            data["revoked_tokens"] = []
        data["revoked_tokens"].append(jti)

    _save_auth_data(data)


def _clean_expired_revocations() -> None:
    """
    Remove expired tokens from the revocation list to prevent unbounded growth.
    """
    data = _load_auth_data()
    if data.get("_auth_load_error"):
        return

    revoked = data.get("revoked_tokens", [])
    meta = data.get("revoked_tokens_meta", {})
    current_time = int(time.time())

    # Remove expired tokens
    cleaned_revoked = []
    cleaned_meta = {}

    for jti in revoked:
        exp = meta.get(jti, 0)
        if exp > current_time:
            cleaned_revoked.append(jti)
            cleaned_meta[jti] = exp

    if len(cleaned_revoked) < len(revoked):
        data["revoked_tokens"] = cleaned_revoked
        data["revoked_tokens_meta"] = cleaned_meta
        _save_auth_data(data)
        logger.info(
            "Cleaned %d expired tokens from revocation list",
            len(revoked) - len(cleaned_revoked),
        )


# ---------------------------------------------------------------------------
# Multi-user, multi-tenant user management
# ---------------------------------------------------------------------------


def is_auth_enabled() -> bool:
    """Check whether authentication is enabled via environment variable.

    Returns ``True`` when ``YANZHITI_AUTH_ENABLED`` is set to a truthy
    value (``true``, ``1``, ``yes``).  The presence of a registered
    user is checked separately by the middleware so that the first
    user can still reach the registration page.
    """
    env_flag = EnvVarLoader.get_str("YANZHITI_AUTH_ENABLED", "").strip().lower()
    return env_flag in ("true", "1", "yes")


def has_registered_users(tenant_id: Optional[str] = None) -> bool:
    """Return ``True`` if any user has been registered.

    Args:
        tenant_id: If provided, check for users in specific tenant.
                   If None, check across all tenants.
    """
    data = _load_auth_data()
    tenants = data.get("tenants", {})
    if tenant_id:
        tenant_users = tenants.get(tenant_id, {}).get("users", {})
        return bool(tenant_users)
    return any(t.get("users") for t in tenants.values())


def get_user(tenant_id: str, username: str) -> Optional[Dict[str, Any]]:
    """Get user data for a specific tenant and username."""
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return None
    return tenant.get("users", {}).get(username)


def get_tenant_users(tenant_id: str) -> Dict[str, Dict[str, Any]]:
    """Get all users for a specific tenant."""
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return {}
    return tenant.get("users", {})


def register_user(
    tenant_id: str,
    username: str,
    password: str,
    role: str = "member",
    user_id: Optional[str] = None,
    expiry_seconds: Optional[int] = None,
) -> Optional[str]:
    """Register a user account in a specific tenant.

    Args:
        tenant_id: The tenant ID to register the user in.
        username: The username to register.
        password: The password to register.
        role: User role (admin, member, viewer).
        user_id: Optional unique user ID.
        expiry_seconds: Custom token expiry time in seconds.

    Returns a token on success, ``None`` if user already exists.
    """
    data = _load_auth_data()

    # Initialize tenant structure if not exists
    if "tenants" not in data:
        data["tenants"] = {}

    if tenant_id not in data["tenants"]:
        data["tenants"][tenant_id] = {"users": {}, "created_at": time.time()}

    tenant = data["tenants"][tenant_id]
    if "users" not in tenant:
        tenant["users"] = {}

    # Check if user already exists
    if username in tenant["users"]:
        return None

    pw_hash, salt = _hash_password(password)
    tenant["users"][username] = {
        "user_id": user_id or username,
        "username": username,
        "password_hash": pw_hash,
        "password_salt": salt,
        "role": role,
        "created_at": time.time(),
        "is_active": True,
    }

    # Ensure jwt_secret exists
    if not data.get("jwt_secret"):
        data["jwt_secret"] = secrets.token_hex(32)

    _save_auth_data(data)
    logger.info("User '%s' registered in tenant '%s'", username, tenant_id)
    return create_token(username, tenant_id, role, user_id, expiry_seconds)


def register_first_admin(
    tenant_id: str,
    username: str,
    password: str,
    expiry_seconds: Optional[int] = None,
) -> Optional[str]:
    """Register the first admin user for a tenant.

    Only succeeds if tenant has no users yet.
    """
    if has_registered_users(tenant_id):
        return None
    return _register_user_tenant(tenant_id, username, password, "admin", None, expiry_seconds)


def authenticate(
    tenant_id: str,
    username: str,
    password: str,
    expiry_seconds: Optional[int] = None,
) -> Optional[str]:
    """Authenticate *username* / *password* for a specific tenant.

    Returns a token if valid.
    """
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return None

    user = tenant.get("users", {}).get(username)
    if not user:
        return None

    if not user.get("is_active", True):
        return None

    stored_hash = user.get("password_hash", "")
    stored_salt = user.get("password_salt", "")
    if (
        stored_hash
        and stored_salt
        and verify_password(password, stored_hash, stored_salt)
    ):
        return create_token(
            username,
            tenant_id,
            user.get("role", "member"),
            user.get("user_id"),
            expiry_seconds,
        )
    return None


def update_user(
    tenant_id: str,
    username: str,
    current_password: str,
    new_username: Optional[str] = None,
    new_password: Optional[str] = None,
    new_role: Optional[str] = None,
    expiry_seconds: Optional[int] = None,
) -> Optional[str]:
    """Update a user's credentials and/or role.

    Requires the current password for verification. Returns a new
    token on success, or ``None`` if verification fails.
    """
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return None

    user = tenant.get("users", {}).get(username)
    if not user:
        return None

    stored_hash = user.get("password_hash", "")
    stored_salt = user.get("password_salt", "")
    if not verify_password(current_password, stored_hash, stored_salt):
        return None

    if new_username and new_username.strip():
        new_uname = new_username.strip()
        if new_uname != username:
            if new_uname in tenant["users"]:
                return None
            # Move user to new username key
            tenant["users"][new_uname] = user
            del tenant["users"][username]
            user["username"] = new_uname
            username = new_uname

    if new_password:
        pw_hash, salt = _hash_password(new_password)
        user["password_hash"] = pw_hash
        user["password_salt"] = salt
        # Rotate JWT secret to invalidate all existing sessions
        data["jwt_secret"] = secrets.token_hex(32)

    if new_role and new_role in ("admin", "member", "viewer"):
        user["role"] = new_role

    user["updated_at"] = time.time()
    tenant["users"][username] = user
    _save_auth_data(data)
    logger.info("Credentials updated for user '%s' in tenant '%s'", username, tenant_id)
    return create_token(username, tenant_id, user["role"], user.get("user_id"), expiry_seconds)


def deactivate_user(tenant_id: str, username: str) -> bool:
    """Deactivate a user (soft delete)."""
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return False

    user = tenant.get("users", {}).get(username)
    if not user:
        return False

    user["is_active"] = False
    _save_auth_data(data)
    logger.info("User '%s' deactivated in tenant '%s'", username, tenant_id)
    return True


def delete_user(tenant_id: str, username: str) -> bool:
    """Delete a user permanently."""
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return False

    if username in tenant.get("users", {}):
        del tenant["users"][username]
        _save_auth_data(data)
        logger.info("User '%s' deleted from tenant '%s'", username, tenant_id)
        return True
    return False


def auto_register_from_env() -> None:
    """Auto-register admin user from environment variables.

    Called once during application startup.  If ``YANZHITI_AUTH_ENABLED``
    is truthy and both ``YANZHITI_AUTH_USERNAME`` and ``YANZHITI_AUTH_PASSWORD``
    are set, the admin account is created automatically — useful for
    Docker, Kubernetes, server-panel, and other automated deployments
    where interactive web registration is not practical.

    Uses tenant from ``YANZHITI_AUTH_TENANT`` or defaults to 'default'.
    """
    if not is_auth_enabled():
        return
    if has_registered_users(DEFAULT_TENANT):
        return

    username = EnvVarLoader.get_str("YANZHITI_AUTH_USERNAME", "").strip()
    password = EnvVarLoader.get_str("YANZHITI_AUTH_PASSWORD", "").strip()
    tenant_id = EnvVarLoader.get_str("YANZHITI_AUTH_TENANT", DEFAULT_TENANT).strip()
    if not username or not password:
        return

    token = _register_user_tenant(tenant_id, username, password, "admin")
    if token:
        logger.info(
            "Auto-registered admin user '%s' in tenant '%s' from environment variables",
            username,
            tenant_id,
        )


# ---------------------------------------------------------------------------
# Token revocation
# ---------------------------------------------------------------------------


def revoke_token(token: str) -> bool:
    """Revoke a single token by adding its jti to the blacklist."""
    import base64

    try:
        parts = token.split(".", 1)
        if len(parts) != 2:
            return False

        payload_b64 = parts[0]
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        jti = payload.get("jti")
        exp = payload.get("exp", 0)

        if not jti:
            logger.warning("Token has no jti, cannot revoke individually")
            return False

        _add_to_revocation_list(jti, exp)
        logger.info("Token %s revoked", jti[:8])

        # Clean up expired tokens periodically
        _clean_expired_revocations()

        return True
    except Exception as exc:
        logger.error("Failed to revoke token: %s", exc)
        return False


def revoke_all_tokens() -> bool:
    """Revoke all existing tokens by rotating the JWT secret."""
    try:
        data = _load_auth_data()
        if data.get("_auth_load_error"):
            return False

        # Rotate JWT secret to invalidate all existing tokens
        data["jwt_secret"] = secrets.token_hex(32)

        # Clear revocation list since all tokens are now invalid
        data["revoked_tokens"] = []
        data["revoked_tokens_meta"] = {}

        _save_auth_data(data)
        logger.info("All tokens revoked (JWT secret rotated)")
        return True
    except Exception as exc:
        logger.error("Failed to revoke tokens: %s", exc)
        return False


def revoke_user_tokens(tenant_id: str, username: str) -> bool:
    """Revoke all tokens for a specific user by rotating their password hash."""
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(tenant_id)
    if not tenant:
        return False

    user = tenant.get("users", {}).get(username)
    if not user:
        return False

    # Rotate password hash to invalidate all sessions
    pw_hash, salt = _hash_password(secrets.token_urlsafe(32))
    user["password_hash"] = pw_hash
    user["password_salt"] = salt
    # Also rotate JWT secret
    data["jwt_secret"] = secrets.token_hex(32)

    _save_auth_data(data)
    logger.info("All tokens revoked for user '%s' in tenant '%s'", username, tenant_id)
    return True


# ---------------------------------------------------------------------------
# FastAPI middleware
# ---------------------------------------------------------------------------


def _resolve_client_ip(request: Request) -> str:
    """Return the real client IP, respecting reverse-proxy headers."""
    forwarded_for = request.headers.get("x-forwarded-for", "")
    if forwarded_for:
        return forwarded_for.split(",")[0].strip()
    real_ip = request.headers.get("x-real-ip", "")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else ""


# Make this function available at module level so it can be
# imported from routers
resolve_client_ip = _resolve_client_ip


# Cached config for hot-path auth checks (avoids disk read per request)
_auth_config_cache: tuple = (0, None)  # (mtime_ns, config)


def _get_config_cached():
    """Return config with mtime-based cache (stat is ~1us vs read ~1ms)."""
    global _auth_config_cache  # noqa: PLW0603
    from ..config import load_config
    from ..config.utils import get_config_path

    config_path = get_config_path()
    try:
        mtime_ns = config_path.stat().st_mtime_ns
    except OSError:
        mtime_ns = 0
    if mtime_ns != _auth_config_cache[0] or _auth_config_cache[1] is None:
        _auth_config_cache = (mtime_ns, load_config())
    return _auth_config_cache[1]


class AuthMiddleware(BaseHTTPMiddleware):
    """Middleware that checks Bearer token on protected routes."""

    async def dispatch(
        self,
        request: Request,
        call_next,
    ) -> Response:
        """Check Bearer token on protected API routes; skip public paths."""
        if self._should_skip_auth(request):
            return await call_next(request)

        token = self._extract_token(request)
        if not token:
            return Response(
                content=json.dumps({"detail": "Not authenticated"}),
                status_code=401,
                media_type="application/json",
            )

        payload = verify_token(token)
        if payload is None:
            return Response(
                content=json.dumps(
                    {"detail": "Invalid or expired token"},
                ),
                status_code=401,
                media_type="application/json",
            )

        # Set user info and tenant info in request state
        request.state.user = payload.get("sub")
        request.state.user_id = payload.get("uid")
        request.state.tenant_id = payload.get("tid", DEFAULT_TENANT)
        request.state.user_role = payload.get("role", "member")
        return await call_next(request)

    @staticmethod
    def _should_skip_auth(request: Request) -> bool:
        """Return ``True`` when the request does not require auth."""
        if not is_auth_enabled() or not has_registered_users():
            return True

        path = request.url.path

        if request.method == "OPTIONS":
            return True

        if path in _PUBLIC_PATHS or any(
            path.startswith(p) for p in _PUBLIC_PREFIXES
        ):
            return True

        # Only protect /api/ routes
        if not path.startswith("/api/"):
            return True

        # Check if client host is in allow_no_auth_hosts whitelist
        client_host = resolve_client_ip(request)
        config = _get_config_cached()
        allowed_hosts = config.security.allow_no_auth_hosts
        return client_host in allowed_hosts

    @staticmethod
    def _extract_token(request: Request) -> Optional[str]:
        """Extract Bearer token from header or WebSocket query param."""
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return auth_header[7:]
        if "upgrade" in request.headers.get("connection", "").lower():
            return request.query_params.get("token")

        token = request.query_params.get("token")
        if token:
            return token
        return None


# ---------------------------------------------------------------------------
# Backward-compatible functions (single-user, default tenant)
# ---------------------------------------------------------------------------

# Keep a direct reference to the multi-tenant implementation: the alias
# ``register_user = register_user_legacy`` below shadows the module-level
# name, so internal callers must use this binding instead.
_register_user_tenant = register_user
# Public alias for routers that need the tenant-aware signature.
register_user_tenant = _register_user_tenant


def register_user_legacy(
    username: str,
    password: str,
    expiry_seconds: Optional[int] = None,
) -> Optional[str]:
    """Legacy single-user register_user for backward compatibility.

    Uses the default tenant.
    """
    return _register_user_tenant(DEFAULT_TENANT, username, password, "admin", None, expiry_seconds)


def update_credentials_legacy(
    current_password: str,
    new_username: Optional[str] = None,
    new_password: Optional[str] = None,
    expiry_seconds: Optional[int] = None,
) -> Optional[str]:
    """Legacy single-user update_credentials for backward compatibility.

    Uses the default tenant and first user found.
    """
    data = _load_auth_data()
    tenant = data.get("tenants", {}).get(DEFAULT_TENANT)
    if not tenant:
        return None

    users = tenant.get("users", {})
    if not users:
        return None

    # Get the first (and likely only) user
    username = next(iter(users.keys()))
    return update_user(DEFAULT_TENANT, username, current_password, new_username, new_password, None, expiry_seconds)


# Export legacy function names for backward compatibility
# These are used by the existing auth router
register_user = register_user_legacy
update_credentials = update_credentials_legacy
has_registered_users = has_registered_users  # already compatible