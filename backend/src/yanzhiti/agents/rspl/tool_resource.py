# -*- coding: utf-8 -*-
"""RSPL Tool resource - definition, execution, parameter validation."""
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from .resource import ResourceEntity, ResourceType


@dataclass
class ToolSchema:
    """Tool schema definition (JSON Schema style)."""

    name: str
    description: str = ""
    parameters: Dict[str, Any] = field(default_factory=dict)
    required: List[str] = field(default_factory=list)


@dataclass
class ToolResource(ResourceEntity):
    """Executable tool resource."""

    type: ResourceType = field(default=ResourceType.TOOL, init=False)
    tool_schema: ToolSchema = field(default_factory=lambda: ToolSchema(name=""))
    handler: Optional[Callable[..., Any]] = field(default=None, repr=False)

    def __post_init__(self):
        self.state["schema"] = self.get_schema()
        self.state["has_handler"] = self.handler is not None

    def execute(self, *args: Any, **kwargs: Any) -> Any:
        if self.handler is None:
            raise ValueError(f"工具没有绑定执行函数: {self.id}")

        self._validate_parameters(kwargs)
        result = self.handler(*args, **kwargs)
        self.state["last_result"] = result
        return result

    def get_schema(self) -> Dict[str, Any]:
        return {
            "name": self.tool_schema.name,
            "description": self.tool_schema.description,
            "parameters": self.tool_schema.parameters,
            "required": self.tool_schema.required,
        }

    def _validate_parameters(self, kwargs: Dict[str, Any]) -> None:
        properties = self.tool_schema.parameters.get("properties", {})
        required = self.tool_schema.required

        for req in required:
            if req not in kwargs:
                raise ValidationError(f"缺少必需参数: {req}")

        for key, value in kwargs.items():
            if key in properties:
                expected_type = properties[key].get("type")
                if expected_type and not self._check_type(value, expected_type):
                    raise ValidationError(
                        f"参数 {key} 类型错误: 期望 {expected_type}, "
                        f"实际 {type(value).__name__}"
                    )

    @staticmethod
    def _check_type(value: Any, expected_type: str) -> bool:
        type_map = {
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "array": (list, tuple),
            "object": dict,
        }
        python_type = type_map.get(expected_type)
        if python_type is None:
            return True
        return isinstance(value, python_type)


class ValidationError(Exception):
    """Parameter validation error."""
