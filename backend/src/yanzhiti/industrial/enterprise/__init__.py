# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Enterprise integration module for authentication, multi-tenancy, and compliance.

Provides JWT-based authentication with role-based access control (RBAC),
multi-tenant data isolation, OAuth2 provider, audit trail, and regulatory compliance enforcement.
"""

from src.yanzhiti.industrial.enterprise.audit_trail import (
    AuditEvent,
    AuditEventType,
    AuditOutcome,
    AuditQuery,
    AuditSeverity,
    AuditSummary,
    AuditTrail,
    ComplianceReport,
)
from src.yanzhiti.industrial.enterprise.auth import (
    AuthManager,
    AuthProvider,
    AuthResult,
    Permission,
    Role,
    TokenPayload,
    User,
)
from src.yanzhiti.industrial.enterprise.compliance import (
    ComplianceCategory,
    ComplianceEngine,
    ComplianceResult,
    ComplianceRule,
    DataMasker,
    DataSensitivity,
    MaskingRule,
    MaskingStrategy,
)
from src.yanzhiti.industrial.enterprise.oauth2_provider import (
    AuthorizationCode,
    ClientType,
    GrantType,
    OAuth2Client,
    OAuth2Config,
    OAuth2Provider,
    OAuth2Token,
    TokenIntrospectionResult,
    TokenStatus,
    TokenType,
)
from src.yanzhiti.industrial.enterprise.tenant import (
    ResourceQuota,
    Tenant,
    TenantIsolationLevel,
    TenantManager,
    TenantQuota,
)

__all__ = [
    # Auth
    "AuthManager",
    "AuthProvider",
    "Role",
    "Permission",
    "User",
    "TokenPayload",
    "AuthResult",
    # Tenant
    "TenantManager",
    "Tenant",
    "TenantQuota",
    "TenantIsolationLevel",
    "ResourceQuota",
    # Compliance
    "ComplianceEngine",
    "ComplianceRule",
    "ComplianceCategory",
    "ComplianceResult",
    "DataMasker",
    "DataSensitivity",
    "MaskingRule",
    "MaskingStrategy",
    # OAuth2
    "OAuth2Provider",
    "OAuth2Client",
    "OAuth2Token",
    "OAuth2Config",
    "AuthorizationCode",
    "GrantType",
    "ClientType",
    "TokenType",
    "TokenStatus",
    "TokenIntrospectionResult",
    # Audit Trail
    "AuditTrail",
    "AuditEvent",
    "AuditQuery",
    "AuditSummary",
    "ComplianceReport",
    "AuditEventType",
    "AuditOutcome",
    "AuditSeverity",
]
