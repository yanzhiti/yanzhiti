# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Authentication and authorization module with JWT-based token management
and role-based access control (RBAC).

Supports multiple authentication providers (local, LDAP, OAuth2, SAML)
and provides fine-grained permission management for industrial AI operations.
"""

from __future__ import annotations

import hashlib
import secrets
import time
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from src.yanzhiti.industrial.protocols.events import Event, EventBus, get_event_bus

# ---------------------------------------------------------------------------
# Mock fallback for JWT library
# ---------------------------------------------------------------------------
try:
    import jwt as pyjwt

    _HAS_JWT = True
except ImportError:
    _HAS_JWT = False


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class AuthProvider(StrEnum):
    """Supported authentication providers."""

    LOCAL = "local"
    LDAP = "ldap"
    OAUTH2 = "oauth2"
    SAML = "saml"


class Role(StrEnum):
    """System roles with hierarchical permissions."""

    SUPERADMIN = "superadmin"
    ADMIN = "admin"
    OPERATOR = "operator"
    ANALYST = "analyst"
    VIEWER = "viewer"
    API_USER = "api_user"


class Permission(StrEnum):
    """Fine-grained permissions for industrial AI operations."""

    # Anomaly detection
    ANOMALY_DETECT = "anomaly:detect"
    ANOMALY_TRAIN = "anomaly:train"
    ANOMALY_EXPORT = "anomaly:export"
    ANOMALY_MANAGE = "anomaly:manage"

    # RAG
    RAG_QUERY = "rag:query"
    RAG_INDEX = "rag:index"
    RAG_MANAGE = "rag:manage"

    # Edge deployment
    EDGE_DEPLOY = "edge:deploy"
    EDGE_OPTIMIZE = "edge:optimize"
    EDGE_SERVE = "edge:serve"
    EDGE_MANAGE = "edge:manage"

    # Safety
    SAFETY_EXECUTE = "safety:execute"
    SAFETY_POLICY = "safety:policy"
    SAFETY_AUDIT = "safety:audit"
    SAFETY_MANAGE = "safety:manage"

    # Enterprise
    AUTH_MANAGE = "auth:manage"
    TENANT_MANAGE = "tenant:manage"
    COMPLIANCE_MANAGE = "compliance:manage"

    # System
    SYSTEM_CONFIG = "system:config"
    SYSTEM_MONITOR = "system:monitor"


# ---------------------------------------------------------------------------
# Role 鈫?Permission mapping (RBAC)
# ---------------------------------------------------------------------------
ROLE_PERMISSIONS: dict[Role, set[Permission]] = {
    Role.SUPERADMIN: set(Permission),  # all permissions
    Role.ADMIN: {
        Permission.ANOMALY_DETECT,
        Permission.ANOMALY_TRAIN,
        Permission.ANOMALY_EXPORT,
        Permission.ANOMALY_MANAGE,
        Permission.RAG_QUERY,
        Permission.RAG_INDEX,
        Permission.RAG_MANAGE,
        Permission.EDGE_DEPLOY,
        Permission.EDGE_OPTIMIZE,
        Permission.EDGE_SERVE,
        Permission.EDGE_MANAGE,
        Permission.SAFETY_EXECUTE,
        Permission.SAFETY_POLICY,
        Permission.SAFETY_AUDIT,
        Permission.SAFETY_MANAGE,
        Permission.TENANT_MANAGE,
        Permission.COMPLIANCE_MANAGE,
        Permission.SYSTEM_CONFIG,
        Permission.SYSTEM_MONITOR,
    },
    Role.OPERATOR: {
        Permission.ANOMALY_DETECT,
        Permission.ANOMALY_TRAIN,
        Permission.RAG_QUERY,
        Permission.EDGE_DEPLOY,
        Permission.EDGE_SERVE,
        Permission.SAFETY_EXECUTE,
        Permission.SYSTEM_MONITOR,
    },
    Role.ANALYST: {
        Permission.ANOMALY_DETECT,
        Permission.RAG_QUERY,
        Permission.RAG_INDEX,
        Permission.SAFETY_AUDIT,
        Permission.SYSTEM_MONITOR,
    },
    Role.VIEWER: {
        Permission.ANOMALY_DETECT,
        Permission.RAG_QUERY,
        Permission.SYSTEM_MONITOR,
    },
    Role.API_USER: {
        Permission.ANOMALY_DETECT,
        Permission.RAG_QUERY,
        Permission.EDGE_SERVE,
        Permission.SAFETY_EXECUTE,
    },
}


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
class User(BaseModel):
    """User account with role-based permissions."""

    user_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    username: str
    email: str = ""
    full_name: str = ""
    role: Role = Role.VIEWER
    tenant_id: str | None = None
    is_active: bool = True
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    last_login: datetime | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def permissions(self) -> set[Permission]:
        """Get all permissions for this user's role."""
        return ROLE_PERMISSIONS.get(self.role, set())

    def has_permission(self, permission: Permission) -> bool:
        """Check if user has a specific permission."""
        return permission in self.permissions

    def has_any_permission(self, *permissions: Permission) -> bool:
        """Check if user has any of the given permissions."""
        return bool(self.permissions & set(permissions))

    def has_all_permissions(self, *permissions: Permission) -> bool:
        """Check if user has all of the given permissions."""
        return set(permissions).issubset(self.permissions)


class TokenPayload(BaseModel):
    """JWT token payload data."""

    sub: str  # user_id
    username: str
    role: Role
    tenant_id: str | None = None
    iat: int = Field(default_factory=lambda: int(time.time()))
    exp: int = Field(default_factory=lambda: int(time.time()) + 86400)
    jti: str = Field(default_factory=lambda: str(uuid.uuid4()))
    permissions: list[str] = Field(default_factory=list)


class AuthResult(BaseModel):
    """Result of an authentication attempt."""

    success: bool
    user: User | None = None
    token: str | None = None
    token_payload: TokenPayload | None = None
    error: str | None = None
    expires_at: datetime | None = None


# ---------------------------------------------------------------------------
# Password utilities
# ---------------------------------------------------------------------------
def _hash_password(password: str, salt: str | None = None) -> tuple[str, str]:
    """Hash a password with salt using SHA-256.

    Returns:
        Tuple of (hashed_password, salt).
    """
    if salt is None:
        salt = secrets.token_hex(16)
    hashed = hashlib.sha256(f"{salt}{password}".encode()).hexdigest()
    return hashed, salt


def _verify_password(password: str, hashed: str, salt: str) -> bool:
    """Verify a password against its hash and salt."""
    computed, _ = _hash_password(password, salt)
    return secrets.compare_digest(computed, hashed)


# ---------------------------------------------------------------------------
# AuthManager
# ---------------------------------------------------------------------------
class AuthManager:
    """Authentication and authorization manager.

    Supports JWT-based token management with role-based access control.
    Falls back to mock mode when PyJWT is not installed.

    Usage::

        auth = AuthManager(secret_key="your-secret")
        # Register a user
        user = auth.register("admin", "password123", role=Role.ADMIN)
        # Authenticate
        result = auth.authenticate("admin", "password123")
        # Check permission
        auth.authorize(result.token, Permission.ANOMALY_TRAIN)
    """

    def __init__(
        self,
        secret_key: str = "change-me-in-production",
        token_expire_minutes: int = 1440,
        provider: AuthProvider = AuthProvider.LOCAL,
        event_bus: EventBus | None = None,
    ) -> None:
        self._secret_key = secret_key
        self._token_expire_minutes = token_expire_minutes
        self._provider = provider
        self._event_bus = event_bus or get_event_bus()

        # In-memory user store (local provider)
        self._users: dict[str, User] = {}
        self._passwords: dict[str, tuple[str, str]] = {}  # user_id 鈫?(hash, salt)
        self._revoked_tokens: set[str] = set()

        # Register superadmin by default
        self._register_default_admin()

    def _register_default_admin(self) -> None:
        """Register a default superadmin for initial setup."""
        admin_id = "default-admin"
        if admin_id not in self._users:
            user = User(
                user_id=admin_id,
                username="admin",
                email="admin@xingzierai.local",
                full_name="Default Administrator",
                role=Role.SUPERADMIN,
            )
            self._users[admin_id] = user
            hashed, salt = _hash_password("admin")
            self._passwords[admin_id] = (hashed, salt)

    # ------------------------------------------------------------------
    # User management
    # ------------------------------------------------------------------
    def register(
        self,
        username: str,
        password: str,
        *,
        email: str = "",
        full_name: str = "",
        role: Role = Role.VIEWER,
        tenant_id: str | None = None,
    ) -> User:
        """Register a new user.

        Args:
            username: Unique username.
            password: Plain-text password (will be hashed).
            email: Optional email address.
            full_name: Optional display name.
            role: User role (default: VIEWER).
            tenant_id: Optional tenant assignment.

        Returns:
            The newly created User.

        Raises:
            ValueError: If username already exists.
        """
        # Check uniqueness
        for existing in self._users.values():
            if existing.username == username:
                raise ValueError(f"Username '{username}' already exists")

        user = User(
            username=username,
            email=email,
            full_name=full_name,
            role=role,
            tenant_id=tenant_id,
        )
        self._users[user.user_id] = user
        hashed, salt = _hash_password(password)
        self._passwords[user.user_id] = (hashed, salt)

        # Publish event
        self._event_bus.publish_sync(
            Event(event_type="enterprise.user_registered", payload={
                "user_id": user.user_id,
                "username": username,
                "role": role.value,
                "tenant_id": tenant_id,
            }),
        )

        return user

    def get_user(self, user_id: str) -> User | None:
        """Get a user by ID."""
        return self._users.get(user_id)

    def get_user_by_username(self, username: str) -> User | None:
        """Get a user by username."""
        for user in self._users.values():
            if user.username == username:
                return user
        return None

    def update_user(self, user_id: str, **updates: Any) -> User | None:
        """Update user fields.

        Args:
            user_id: User ID to update.
            **updates: Fields to update (role, email, full_name, is_active, etc.)

        Returns:
            Updated User, or None if not found.
        """
        user = self._users.get(user_id)
        if user is None:
            return None

        allowed_fields = {"email", "full_name", "role", "is_active", "tenant_id", "metadata"}
        for key, value in updates.items():
            if key in allowed_fields:
                setattr(user, key, value)

        self._event_bus.publish_sync(
            Event(
                event_type="enterprise.user_updated",
                payload={
                    "user_id": user_id,
                    "updates": {k: str(v) for k, v in updates.items() if k in allowed_fields},
                },
            ),
        )
        return user

    def delete_user(self, user_id: str) -> bool:
        """Delete a user.

        Returns:
            True if user was deleted, False if not found.
        """
        if user_id in self._users:
            del self._users[user_id]
            self._passwords.pop(user_id, None)
            self._event_bus.publish_sync(Event(event_type="enterprise.user_deleted", payload={"user_id": user_id}))
            return True
        return False

    def list_users(self, role: Role | None = None) -> list[User]:
        """List all users, optionally filtered by role."""
        users = list(self._users.values())
        if role:
            users = [u for u in users if u.role == role]
        return users

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------
    def authenticate(self, username: str, password: str) -> AuthResult:
        """Authenticate a user and issue a JWT token.

        Args:
            username: Username.
            password: Plain-text password.

        Returns:
            AuthResult with token on success, or error on failure.
        """
        user = self.get_user_by_username(username)
        if user is None:
            return AuthResult(success=False, error="User not found")

        if not user.is_active:
            return AuthResult(success=False, error="User account is disabled")

        # Verify password
        stored = self._passwords.get(user.user_id)
        if stored is None:
            return AuthResult(success=False, error="Invalid credentials")

        hashed, salt = stored
        if not _verify_password(password, hashed, salt):
            return AuthResult(success=False, error="Invalid credentials")

        # Update last login
        user.last_login = datetime.now(UTC)

        # Generate token
        token, payload = self._create_token(user)

        self._event_bus.publish_sync(
            Event(
                event_type="enterprise.user_authenticated",
                payload={
                    "user_id": user.user_id,
                    "username": username,
                    "role": user.role.value,
                },
            ),
        )

        return AuthResult(
            success=True,
            user=user,
            token=token,
            token_payload=payload,
            expires_at=datetime.fromtimestamp(payload.exp, tz=UTC),
        )

    def _create_token(self, user: User) -> tuple[str, TokenPayload]:
        """Create a JWT token for a user."""
        now = int(time.time())
        exp = now + self._token_expire_minutes * 60

        payload = TokenPayload(
            sub=user.user_id,
            username=user.username,
            role=user.role,
            tenant_id=user.tenant_id,
            iat=now,
            exp=exp,
            permissions=[p.value for p in user.permissions],
        )

        if _HAS_JWT:
            token = pyjwt.encode(
                payload.model_dump(),
                self._secret_key,
                algorithm="HS256",
            )
        else:
            # Mock token: base64-like encoding of payload
            token = f"mock.{user.user_id}.{user.role.value}.{exp}"

        return token, payload

    def verify_token(self, token: str) -> TokenPayload | None:
        """Verify a JWT token and return its payload.

        Returns:
            TokenPayload if valid, None if invalid or expired.
        """
        # Check revocation
        jti = self._extract_jti(token)
        if jti and jti in self._revoked_tokens:
            return None

        if _HAS_JWT:
            try:
                data = pyjwt.decode(token, self._secret_key, algorithms=["HS256"])
                payload = TokenPayload(**data)
                if payload.exp < time.time():
                    return None
                return payload
            except (pyjwt.InvalidTokenError, Exception):
                return None
        else:
            # Mock verification
            return self._verify_mock_token(token)

    def _verify_mock_token(self, token: str) -> TokenPayload | None:
        """Verify a mock token (when PyJWT is not available)."""
        parts = token.split(".")
        if len(parts) != 4 or parts[0] != "mock":
            return None

        _, user_id, role_str, exp_str = parts
        try:
            exp = int(exp_str)
            if exp < time.time():
                return None
            role = Role(role_str)
            user = self._users.get(user_id)
            if user is None:
                return None
            return TokenPayload(
                sub=user_id,
                username=user.username,
                role=role,
                tenant_id=user.tenant_id,
                exp=exp,
                permissions=[p.value for p in user.permissions],
            )
        except (ValueError, KeyError):
            return None

    def _extract_jti(self, token: str) -> str | None:
        """Extract JTI from token without full verification."""
        if _HAS_JWT:
            try:
                # Decode without verification to get jti
                data = pyjwt.decode(
                    token,
                    self._secret_key,
                    algorithms=["HS256"],
                    options={"verify_exp": False},
                )
                return data.get("jti")
            except Exception:
                return None
        return None

    def revoke_token(self, token: str) -> bool:
        """Revoke a token, preventing further use.

        Returns:
            True if token was successfully revoked.
        """
        jti = self._extract_jti(token)
        if jti:
            self._revoked_tokens.add(jti)
            self._event_bus.publish_sync(Event(event_type="enterprise.token_revoked", payload={"jti": jti}))
            return True

        # For mock tokens, revoke by full token string
        self._revoked_tokens.add(token)
        return True

    # ------------------------------------------------------------------
    # Authorization
    # ------------------------------------------------------------------
    def authorize(self, token: str, permission: Permission) -> bool:
        """Check if a token grants the specified permission.

        Args:
            token: JWT token string.
            permission: Required permission.

        Returns:
            True if authorized, False otherwise.
        """
        payload = self.verify_token(token)
        if payload is None:
            return False

        return permission.value in payload.permissions

    def authorize_role(self, token: str, *roles: Role) -> bool:
        """Check if a token belongs to one of the specified roles.

        Args:
            token: JWT token string.
            *roles: Acceptable roles.

        Returns:
            True if the token's role matches any of the given roles.
        """
        payload = self.verify_token(token)
        if payload is None:
            return False

        return payload.role in roles

    # ------------------------------------------------------------------
    # API key support
    # ------------------------------------------------------------------
    def create_api_key(self, user_id: str, name: str = "default") -> str:
        """Create an API key for a user.

        Returns:
            The generated API key string.
        """
        user = self._users.get(user_id)
        if user is None:
            raise ValueError(f"User '{user_id}' not found")

        api_key = f"xz52_{secrets.token_urlsafe(32)}"
        # Store API key as a special token mapping
        user.metadata[f"api_key_{name}"] = api_key

        self._event_bus.publish_sync(
            Event(event_type="enterprise.api_key_created", payload={"user_id": user_id, "name": name}),
        )
        return api_key

    def authenticate_api_key(self, api_key: str) -> AuthResult:
        """Authenticate using an API key.

        Returns:
            AuthResult with token on success.
        """
        for user in self._users.values():
            for key, value in user.metadata.items():
                if key.startswith("api_key_") and value == api_key:
                    token, payload = self._create_token(user)
                    return AuthResult(
                        success=True,
                        user=user,
                        token=token,
                        token_payload=payload,
                        expires_at=datetime.fromtimestamp(payload.exp, tz=UTC),
                    )

        return AuthResult(success=False, error="Invalid API key")
