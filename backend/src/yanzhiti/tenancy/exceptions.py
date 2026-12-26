# -*- coding: utf-8 -*-
"""Tenant isolation exceptions."""

from yanzhiti.exceptions import ConfigurationException


class TenantNotFoundError(ConfigurationException):
    """Raised when a tenant cannot be found."""

    def __init__(self, tenant_id: str):
        super().__init__(
            config_key="tenant",
            message=f"Tenant '{tenant_id}' not found",
        )
        self.tenant_id = tenant_id


class TenantAlreadyExistsError(ConfigurationException):
    """Raised when attempting to create a duplicate tenant."""

    def __init__(self, tenant_id: str):
        super().__init__(
            config_key="tenant",
            message=f"Tenant '{tenant_id}' already exists",
        )
        self.tenant_id = tenant_id


class TenantInsufficientQuotaError(ConfigurationException):
    """Raised when a tenant exceeds its resource quota."""

    def __init__(self, tenant_id: str, resource: str, limit: int):
        super().__init__(
            config_key="tenant.quota",
            message=f"Tenant '{tenant_id}' exceeded {resource} quota ({limit})",
        )
        self.tenant_id = tenant_id
        self.resource = resource
        self.limit = limit


class TenantAccessDeniedError(ConfigurationException):
    """Raised when a user is not authorized to access a tenant's resources."""

    def __init__(self, tenant_id: str, user_id: str):
        super().__init__(
            config_key="tenant.access",
            message=f"User '{user_id}' is not authorized to access tenant '{tenant_id}'",
        )
        self.tenant_id = tenant_id
        self.user_id = user_id