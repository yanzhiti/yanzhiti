# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
OAuth2 Provider Implementation.

Provides OAuth2 authentication flows for industrial AI platform:
- Authorization Code Grant (for web applications)
- Client Credentials Grant (for service-to-service)
- Refresh Token Grant (for token renewal)
- Token introspection and revocation
- PKCE support for public clients

References:
- RFC 6749: OAuth 2.0 Authorization Framework
- RFC 7636: PKCE for OAuth Public Clients
- RFC 7009: OAuth 2.0 Token Revocation
- RFC 7662: OAuth 2.0 Token Introspection
"""

from __future__ import annotations

import base64
import hashlib
import secrets
import time
from enum import StrEnum

from loguru import logger
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# OAuth2 Types
# ---------------------------------------------------------------------------

class GrantType(StrEnum):
    """OAuth2 grant types."""
    AUTHORIZATION_CODE = "authorization_code"
    CLIENT_CREDENTIALS = "client_credentials"
    REFRESH_TOKEN = "refresh_token"
    PASSWORD = "password"  # Deprecated, for legacy support only


class TokenType(StrEnum):
    """Token types."""
    BEARER = "Bearer"
    MAC = "MAC"


class ClientType(StrEnum):
    """OAuth2 client types."""
    CONFIDENTIAL = "confidential"  # Server-side apps
    PUBLIC = "public"              # SPAs, mobile apps


class TokenStatus(StrEnum):
    """Token status."""
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------

class OAuth2Client(BaseModel):
    """OAuth2 registered client."""
    client_id: str
    client_secret_hash: str = ""  # Hashed secret
    client_name: str = ""
    client_type: ClientType = ClientType.CONFIDENTIAL
    redirect_uris: list[str] = Field(default_factory=list)
    allowed_grant_types: list[GrantType] = Field(
        default_factory=lambda: [GrantType.AUTHORIZATION_CODE]
    )
    allowed_scopes: list[str] = Field(default_factory=lambda: ["read", "write"])
    is_trusted: bool = False  # Skip user consent for trusted clients
    created_at: float = Field(default_factory=time.time)
    expires_at: float | None = None


class AuthorizationCode(BaseModel):
    """OAuth2 authorization code."""
    code: str
    client_id: str
    user_id: str
    redirect_uri: str
    scope: str = ""
    code_challenge: str = ""  # PKCE
    code_challenge_method: str = "S256"  # PKCE method
    expires_at: float = 0.0
    used: bool = False


class OAuth2Token(BaseModel):
    """OAuth2 access/refresh token."""
    access_token: str
    token_type: TokenType = TokenType.BEARER
    expires_in: int = 3600  # seconds
    refresh_token: str = ""
    scope: str = ""
    client_id: str = ""
    user_id: str = ""
    created_at: float = Field(default_factory=time.time)
    status: TokenStatus = TokenStatus.ACTIVE


class TokenIntrospectionResult(BaseModel):
    """RFC 7662 Token Introspection result."""
    active: bool = False
    scope: str = ""
    client_id: str = ""
    username: str = ""
    token_type: str = "Bearer"
    exp: int = 0
    iat: int = 0
    sub: str = ""  # Subject (user ID)


class OAuth2Config(BaseModel):
    """OAuth2 provider configuration."""
    access_token_lifetime: int = 3600  # 1 hour
    refresh_token_lifetime: int = 86400 * 30  # 30 days
    authorization_code_lifetime: int = 600  # 10 minutes
    enable_pkce: bool = True
    enable_refresh_tokens: bool = True
    require_client_secret: bool = True
    max_refresh_token_rotations: int = 10
    issuer: str = "https://xingzierai.example.com/oauth2"


# ---------------------------------------------------------------------------
# OAuth2 Provider
# ---------------------------------------------------------------------------

class OAuth2Provider:
    """OAuth2 Authorization Server for industrial AI platform.

    Supports:
    - Authorization Code Grant with PKCE
    - Client Credentials Grant
    - Refresh Token Grant with rotation
    - Token introspection (RFC 7662)
    - Token revocation (RFC 7009)

    Usage:
        provider = OAuth2Provider(config=OAuth2Config())
        client = provider.register_client("my-app", redirect_uris=["https://app.example.com/callback"])
        auth_code = provider.authorize(client.client_id, "user123", scope="read write")
        token = provider.exchange_code(auth_code.code, client.client_id, client_secret)
    """

    def __init__(self, config: OAuth2Config | None = None) -> None:
        self._config = config or OAuth2Config()
        self._clients: dict[str, OAuth2Client] = {}
        self._auth_codes: dict[str, AuthorizationCode] = {}
        self._tokens: dict[str, OAuth2Token] = {}
        self._refresh_tokens: dict[str, OAuth2Token] = {}
        self._refresh_rotations: dict[str, int] = {}  # Track rotations
        logger.info(
            f"OAuth2Provider initialized "
            f"(issuer={self._config.issuer}, pkce={self._config.enable_pkce})"
        )

    def register_client(
        self,
        name: str,
        redirect_uris: list[str] | None = None,
        client_type: ClientType = ClientType.CONFIDENTIAL,
        allowed_grant_types: list[GrantType] | None = None,
        allowed_scopes: list[str] | None = None,
        is_trusted: bool = False,
    ) -> OAuth2Client:
        """Register a new OAuth2 client.

        Args:
            name: Client name.
            redirect_uris: Allowed redirect URIs.
            client_type: Client type (confidential or public).
            allowed_grant_types: Allowed grant types.
            allowed_scopes: Allowed scopes.
            is_trusted: Whether client is trusted (skip consent).

        Returns:
            OAuth2Client with generated client_id and client_secret.
        """
        client_id = f"client_{secrets.token_hex(16)}"
        client_secret = secrets.token_urlsafe(48)
        secret_hash = hashlib.sha256(client_secret.encode()).hexdigest()

        client = OAuth2Client(
            client_id=client_id,
            client_secret_hash=secret_hash,
            client_name=name,
            client_type=client_type,
            redirect_uris=redirect_uris or [],
            allowed_grant_types=allowed_grant_types or [GrantType.AUTHORIZATION_CODE],
            allowed_scopes=allowed_scopes or ["read", "write"],
            is_trusted=is_trusted,
        )

        self._clients[client_id] = client
        logger.info(f"OAuth2 client registered: {name} (id={client_id}, type={client_type.value})")

        # Store the plain secret for return (only time it's available)
        client._plain_secret = client_secret  # type: ignore[attr-defined]
        return client

    def authorize(
        self,
        client_id: str,
        user_id: str,
        scope: str = "read",
        redirect_uri: str = "",
        code_challenge: str = "",
        code_challenge_method: str = "S256",
    ) -> AuthorizationCode:
        """Generate an authorization code (Authorization Code Grant).

        Args:
            client_id: Registered client ID.
            user_id: Authenticated user ID.
            scope: Requested scope.
            redirect_uri: Redirect URI (must match registered URI).
            code_challenge: PKCE code challenge.
            code_challenge_method: PKCE method (S256 or plain).

        Returns:
            AuthorizationCode for token exchange.
        """
        if client_id not in self._clients:
            raise ValueError(f"Unknown client: {client_id}")

        client = self._clients[client_id]

        # Validate redirect URI
        if redirect_uri and client.redirect_uris:
            if redirect_uri not in client.redirect_uris:
                raise ValueError(f"Invalid redirect_uri: {redirect_uri}")

        # Validate scope
        requested_scopes = scope.split()
        for s in requested_scopes:
            if s not in client.allowed_scopes:
                raise ValueError(f"Scope not allowed: {s}")

        # Generate authorization code
        code = secrets.token_urlsafe(32)
        expires_at = time.time() + self._config.authorization_code_lifetime

        auth_code = AuthorizationCode(
            code=code,
            client_id=client_id,
            user_id=user_id,
            redirect_uri=redirect_uri,
            scope=scope,
            code_challenge=code_challenge if self._config.enable_pkce else "",
            code_challenge_method=code_challenge_method,
            expires_at=expires_at,
        )

        self._auth_codes[code] = auth_code
        logger.info(f"Authorization code generated for client={client_id}, user={user_id}")
        return auth_code

    def exchange_code(
        self,
        code: str,
        client_id: str,
        client_secret: str = "",
        redirect_uri: str = "",
        code_verifier: str = "",
    ) -> OAuth2Token:
        """Exchange authorization code for tokens.

        Args:
            code: Authorization code.
            client_id: Client ID.
            client_secret: Client secret (for confidential clients).
            redirect_uri: Redirect URI (must match authorize call).
            code_verifier: PKCE code verifier.

        Returns:
            OAuth2Token with access_token and refresh_token.
        """
        # Validate code
        if code not in self._auth_codes:
            raise ValueError("Invalid authorization code")

        auth_code = self._auth_codes[code]

        if auth_code.used:
            raise ValueError("Authorization code already used")
        if auth_code.expires_at < time.time():
            raise ValueError("Authorization code expired")
        if auth_code.client_id != client_id:
            raise ValueError("Client ID mismatch")
        if redirect_uri and auth_code.redirect_uri != redirect_uri:
            raise ValueError("Redirect URI mismatch")

        # Authenticate client
        client = self._clients.get(client_id)
        if not client:
            raise ValueError(f"Unknown client: {client_id}")

        if client.client_type == ClientType.CONFIDENTIAL:
            if not self._verify_client_secret(client, client_secret):
                raise ValueError("Invalid client credentials")

        # Verify PKCE
        if auth_code.code_challenge and code_verifier:
            if not self._verify_pkce(auth_code.code_challenge, code_verifier, auth_code.code_challenge_method):
                raise ValueError("PKCE verification failed")

        # Mark code as used
        auth_code.used = True

        # Generate tokens
        return self._generate_tokens(client_id, auth_code.user_id, auth_code.scope)

    def client_credentials(
        self,
        client_id: str,
        client_secret: str,
        scope: str = "read",
    ) -> OAuth2Token:
        """Client Credentials Grant (service-to-service).

        Args:
            client_id: Client ID.
            client_secret: Client secret.
            scope: Requested scope.

        Returns:
            OAuth2Token (no refresh_token for client credentials).
        """
        client = self._clients.get(client_id)
        if not client:
            raise ValueError(f"Unknown client: {client_id}")

        if not self._verify_client_secret(client, client_secret):
            raise ValueError("Invalid client credentials")

        if GrantType.CLIENT_CREDENTIALS not in client.allowed_grant_types:
            raise ValueError("Client credentials grant not allowed for this client")

        # No refresh token for client credentials
        token = self._generate_tokens(client_id, user_id="", scope=scope, include_refresh=False)
        logger.info(f"Client credentials token issued for {client_id}")
        return token

    def refresh(self, refresh_token: str, client_id: str = "", client_secret: str = "") -> OAuth2Token:
        """Refresh Token Grant.

        Args:
            refresh_token: Refresh token string.
            client_id: Client ID (for confidential clients).
            client_secret: Client secret (for confidential clients).

        Returns:
            New OAuth2Token with rotated refresh token.
        """
        if refresh_token not in self._refresh_tokens:
            raise ValueError("Invalid refresh token")

        old_token = self._refresh_tokens[refresh_token]
        if old_token.status != TokenStatus.ACTIVE:
            raise ValueError(f"Refresh token is {old_token.status.value}")

        # Check rotation limit
        rotation_count = self._refresh_rotations.get(refresh_token, 0)
        if rotation_count >= self._config.max_refresh_token_rotations:
            old_token.status = TokenStatus.REVOKED
            raise ValueError("Refresh token rotation limit exceeded")

        # Authenticate client if provided
        if client_id and client_secret:
            client = self._clients.get(client_id)
            if not client or not self._verify_client_secret(client, client_secret):
                raise ValueError("Invalid client credentials")

        # Revoke old refresh token (rotation)
        old_token.status = TokenStatus.REVOKED

        # Generate new tokens
        new_token = self._generate_tokens(
            old_token.client_id, old_token.user_id, old_token.scope, include_refresh=True
        )

        # Track rotation
        self._refresh_rotations[new_token.refresh_token] = rotation_count + 1

        logger.info(f"Token refreshed for client={old_token.client_id}")
        return new_token

    def introspect(self, token: str) -> TokenIntrospectionResult:
        """Token introspection (RFC 7662).

        Args:
            token: Access token to introspect.

        Returns:
            TokenIntrospectionResult with token metadata.
        """
        if token not in self._tokens:
            return TokenIntrospectionResult(active=False)

        token_obj = self._tokens[token]
        now = time.time()
        is_active = (
            token_obj.status == TokenStatus.ACTIVE
            and token_obj.created_at + token_obj.expires_in > now
        )

        if not is_active and token_obj.status == TokenStatus.ACTIVE:
            token_obj.status = TokenStatus.EXPIRED

        return TokenIntrospectionResult(
            active=is_active,
            scope=token_obj.scope,
            client_id=token_obj.client_id,
            username=token_obj.user_id,
            token_type=token_obj.token_type.value,
            exp=int(token_obj.created_at + token_obj.expires_in),
            iat=int(token_obj.created_at),
            sub=token_obj.user_id,
        )

    def revoke(self, token: str) -> bool:
        """Token revocation (RFC 7009).

        Args:
            token: Access token or refresh token to revoke.

        Returns:
            True if token was found and revoked.
        """
        # Check access tokens
        if token in self._tokens:
            self._tokens[token].status = TokenStatus.REVOKED
            logger.info("Access token revoked")
            return True

        # Check refresh tokens
        if token in self._refresh_tokens:
            self._refresh_tokens[token].status = TokenStatus.REVOKED
            logger.info("Refresh token revoked")
            return True

        return False

    def get_client(self, client_id: str) -> OAuth2Client | None:
        """Get a registered client."""
        return self._clients.get(client_id)

    def _generate_tokens(
        self,
        client_id: str,
        user_id: str,
        scope: str,
        include_refresh: bool = True,
    ) -> OAuth2Token:
        """Generate access and optional refresh tokens."""
        access_token = secrets.token_urlsafe(48)
        refresh_token = secrets.token_urlsafe(48) if include_refresh and self._config.enable_refresh_tokens else ""

        token = OAuth2Token(
            access_token=access_token,
            token_type=TokenType.BEARER,
            expires_in=self._config.access_token_lifetime,
            refresh_token=refresh_token,
            scope=scope,
            client_id=client_id,
            user_id=user_id,
        )

        self._tokens[access_token] = token
        if refresh_token:
            self._refresh_tokens[refresh_token] = token

        return token

    def _verify_client_secret(self, client: OAuth2Client, secret: str) -> bool:
        """Verify client secret."""
        secret_hash = hashlib.sha256(secret.encode()).hexdigest()
        return secrets.compare_digest(secret_hash, client.client_secret_hash)

    @staticmethod
    def _verify_pkce(challenge: str, verifier: str, method: str) -> bool:
        """Verify PKCE code challenge.

        S256: BASE64URL(SHA256(code_verifier))
        plain: code_verifier == code_challenge
        """
        if method == "S256":
            digest = hashlib.sha256(verifier.encode()).digest()
            computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            return secrets.compare_digest(computed, challenge)
        elif method == "plain":
            return secrets.compare_digest(verifier, challenge)
        return False
