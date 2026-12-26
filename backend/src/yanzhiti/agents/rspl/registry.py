# -*- coding: utf-8 -*-
"""RSPL resource registry - central hub for registration, versioning, lifecycle.

- register(resource) -> str
- get(resource_id) -> ResourceEntity
- get_by_type(type) -> list[ResourceEntity]
- update(resource_id, new_state, commit_message) -> str  (new version)
- rollback(resource_id, target_version) -> bool
- deprecate(resource_id) -> bool
- retire(resource_id) -> bool
- list_active() -> list[ResourceEntity]
- export(resource_id) -> dict
- import_resource(data) -> str
"""
import copy
from datetime import datetime
from typing import Any, Dict
from uuid import uuid4

from .resource import (
    ResourceEntity, ResourceLifecycle, ResourceType, ResourceVersion,
)


class ResourceNotFoundError(Exception):
    """Raised when a resource is not found."""


class LifecycleTransitionError(Exception):
    """Raised when a lifecycle transition is illegal."""


class VersionNotFoundError(Exception):
    """Raised when a target version is not found."""


_VALID_TRANSITIONS = {
    ResourceLifecycle.CREATED: {ResourceLifecycle.REGISTERED},
    ResourceLifecycle.REGISTERED: {
        ResourceLifecycle.ACTIVE, ResourceLifecycle.DEPRECATED,
    },
    ResourceLifecycle.ACTIVE: {
        ResourceLifecycle.DEPRECATED, ResourceLifecycle.RETIRED,
    },
    ResourceLifecycle.DEPRECATED: {ResourceLifecycle.RETIRED},
    ResourceLifecycle.RETIRED: set(),
}


class ResourceRegistry:
    """Central registry managing all RSPL resources."""

    def __init__(self):
        self._resources: Dict[str, ResourceEntity] = {}
        self._type_index: Dict[ResourceType, set] = {
            rt: set() for rt in ResourceType
        }

    def register(self, resource: ResourceEntity) -> str:
        if not resource.id:
            resource.id = str(uuid4())

        if resource.id in self._resources:
            raise LifecycleTransitionError(f"资源已存在: {resource.id}")

        if resource.lifecycle == ResourceLifecycle.CREATED:
            resource.lifecycle = ResourceLifecycle.REGISTERED
        elif resource.lifecycle != ResourceLifecycle.REGISTERED:
            raise LifecycleTransitionError(
                f"非法的生命周期转换: {resource.lifecycle} -> registered"
            )

        if not resource.versions:
            lineage_id = str(uuid4())
            resource.versions.append(ResourceVersion(
                version="v1.0.0",
                snapshot=copy.deepcopy(resource.state),
                created_at=datetime.now(),
                parent_version=None,
                commit_message="初始注册",
                lineage_id=lineage_id,
            ))
            resource.metadata["lineage_id"] = lineage_id

        self._resources[resource.id] = resource
        self._type_index[resource.type].add(resource.id)

        return resource.id

    def get(self, resource_id: str) -> ResourceEntity:
        if resource_id not in self._resources:
            raise ResourceNotFoundError(f"资源未找到: {resource_id}")
        return self._resources[resource_id]

    def get_by_type(self, resource_type: ResourceType) -> list:
        ids = self._type_index.get(resource_type, set())
        return [self._resources[rid] for rid in ids if rid in self._resources]

    def update(
        self,
        resource_id: str,
        new_state: Dict[str, Any],
        commit_message: str = "",
    ) -> str:
        resource = self.get(resource_id)

        if resource.lifecycle == ResourceLifecycle.RETIRED:
            raise LifecycleTransitionError(
                f"已退役的资源不允许更新: {resource_id}"
            )

        current_ver = resource.current_version
        new_ver = (
            self._bump_version(current_ver) if current_ver else "v1.0.0"
        )

        lineage_id = resource.metadata.get("lineage_id", str(uuid4()))
        version = ResourceVersion(
            version=new_ver,
            snapshot=copy.deepcopy(new_state),
            created_at=datetime.now(),
            parent_version=current_ver,
            commit_message=commit_message,
            lineage_id=lineage_id,
        )

        resource.state = copy.deepcopy(new_state)
        resource.versions.append(version)
        resource.updated_at = datetime.now()
        resource.metadata["lineage_id"] = lineage_id

        return new_ver

    def rollback(self, resource_id: str, target_version: str) -> bool:
        resource = self.get(resource_id)

        if resource.lifecycle == ResourceLifecycle.RETIRED:
            raise LifecycleTransitionError(
                f"已退役的资源不允许回滚: {resource_id}"
            )

        target = resource.get_version(target_version)
        if target is None:
            raise VersionNotFoundError(
                f"版本未找到: {resource_id} -> {target_version}"
            )

        current_ver = resource.current_version
        lineage_id = resource.metadata.get("lineage_id", str(uuid4()))
        rollback_version = ResourceVersion(
            version=self._bump_version(current_ver) if current_ver else "v1.0.0",
            snapshot=copy.deepcopy(target.snapshot),
            created_at=datetime.now(),
            parent_version=current_ver,
            commit_message=f"回滚到版本 {target_version}",
            lineage_id=lineage_id,
        )

        resource.state = copy.deepcopy(target.snapshot)
        resource.versions.append(rollback_version)
        resource.updated_at = datetime.now()
        resource.metadata["lineage_id"] = lineage_id

        return True

    def deprecate(self, resource_id: str) -> bool:
        resource = self.get(resource_id)
        self._transition_lifecycle(resource, ResourceLifecycle.DEPRECATED)
        return True

    def retire(self, resource_id: str) -> bool:
        resource = self.get(resource_id)
        self._transition_lifecycle(resource, ResourceLifecycle.RETIRED)
        return True

    def list_active(self) -> list:
        return [
            r for r in self._resources.values()
            if r.lifecycle == ResourceLifecycle.ACTIVE
        ]

    def export(self, resource_id: str) -> Dict[str, Any]:
        return self.get(resource_id).to_dict()

    def import_resource(self, data: Dict[str, Any]) -> str:
        resource = ResourceEntity.from_dict(data)
        return self.register(resource)

    def _transition_lifecycle(
        self, resource: ResourceEntity, target: ResourceLifecycle,
    ) -> None:
        current = resource.lifecycle
        valid_targets = _VALID_TRANSITIONS.get(current, set())

        if target not in valid_targets:
            raise LifecycleTransitionError(
                f"非法的生命周期转换: {current.value} -> {target.value}。"
                f"允许的转换: {[t.value for t in valid_targets]}"
            )

        resource.lifecycle = target
        resource.updated_at = datetime.now()

    @staticmethod
    def _bump_version(version: str) -> str:
        ver_str = version.lstrip("v")
        parts = ver_str.split(".")
        if len(parts) == 3:
            major, minor, patch = parts
            patch = int(patch) + 1
            return f"v{major}.{minor}.{patch}"
        return f"{version}.1"
