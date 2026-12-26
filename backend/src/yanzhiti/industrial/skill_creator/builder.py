# Copyright (c) 2026 XINGZIERAI. All rights reserved.
"""
Skill builder for creating, validating, and packaging AI skills.

Provides a structured framework for defining reusable AI skills with
parameter schemas, templates, validation, and code generation.
Skills can be registered, discovered, and invoked through the runtime.
"""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from src.yanzhiti.industrial.protocols.events import Event, EventBus, get_event_bus


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class SkillCategory(StrEnum):
    """Skill categories for classification."""

    ANOMALY_DETECTION = "anomaly_detection"
    DATA_PROCESSING = "data_processing"
    MODEL_TRAINING = "model_training"
    MODEL_EXPORT = "model_export"
    RAG_QUERY = "rag_query"
    RAG_INDEXING = "rag_indexing"
    EDGE_DEPLOYMENT = "edge_deployment"
    SAFETY_CHECK = "safety_check"
    COMPLIANCE = "compliance"
    MONITORING = "monitoring"
    NOTIFICATION = "notification"
    PROTOCOL_READ = "protocol_read"
    PROTOCOL_WRITE = "protocol_write"
    WORKFLOW = "workflow"
    CONTROL = "control"
    CUSTOM = "custom"


class SkillStatus(StrEnum):
    """Skill lifecycle status."""

    DRAFT = "draft"
    VALIDATED = "validated"
    PUBLISHED = "published"
    DEPRECATED = "deprecated"
    ARCHIVED = "archived"


class ParameterType(StrEnum):
    """Parameter data types."""

    STRING = "string"
    INTEGER = "integer"
    FLOAT = "float"
    BOOLEAN = "boolean"
    PATH = "path"
    ENUM = "enum"
    LIST = "list"
    DICT = "dict"


# ---------------------------------------------------------------------------
# Data Models
# ---------------------------------------------------------------------------
class SkillParameter(BaseModel):
    """A skill parameter definition."""

    name: str = Field(description="Parameter name (snake_case)")
    display_name: str = Field(default="", description="Human-readable name")
    description: str = Field(default="", description="Parameter description")
    param_type: ParameterType = ParameterType.STRING
    required: bool = True
    default: Any | None = None
    choices: list[str] = Field(default_factory=list, description="Allowed values for enum type")
    min_value: float | None = None
    max_value: float | None = None
    pattern: str | None = None  # Regex pattern for string validation
    example: str | None = None

    def validate_value(self, value: Any) -> tuple[bool, str]:
        """Validate a value against this parameter's constraints.

        Returns:
            Tuple of (is_valid, error_message).
        """
        # Type check
        type_checks = {
            ParameterType.STRING: lambda v: isinstance(v, str),
            ParameterType.INTEGER: lambda v: isinstance(v, int) and not isinstance(v, bool),
            ParameterType.FLOAT: lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
            ParameterType.BOOLEAN: lambda v: isinstance(v, bool),
            ParameterType.PATH: lambda v: isinstance(v, (str, Path)),
            ParameterType.ENUM: lambda v: isinstance(v, str) and v in self.choices,
            ParameterType.LIST: lambda v: isinstance(v, list),
            ParameterType.DICT: lambda v: isinstance(v, dict),
        }

        check = type_checks.get(self.param_type)
        if check and not check(value):
            return False, f"Expected {self.param_type.value}, got {type(value).__name__}"

        # Range checks
        if self.min_value is not None and isinstance(value, (int, float)):
            if value < self.min_value:
                return False, f"Value {value} below minimum {self.min_value}"

        if self.max_value is not None and isinstance(value, (int, float)):
            if value > self.max_value:
                return False, f"Value {value} above maximum {self.max_value}"

        # Pattern check
        if self.pattern and isinstance(value, str):
            if not re.match(self.pattern, value):
                return False, f"Value '{value}' does not match pattern '{self.pattern}'"

        return True, ""


class SkillTemplate(BaseModel):
    """A reusable skill template for common patterns."""

    template_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str
    display_name: str = Field(default="", description="Human-readable name")
    description: str = ""
    category: SkillCategory = SkillCategory.CUSTOM
    version: str = "1.0.0"
    parameters: list[SkillParameter] = Field(default_factory=list)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    code_template: str = Field(default="", description="Python code template with {placeholders}")
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class SkillDefinition(BaseModel):
    """Complete skill definition with metadata, parameters, and implementation."""

    skill_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    name: str = Field(description="Skill name (unique, snake_case)")
    display_name: str = Field(default="", description="Human-readable name")
    description: str = Field(default="", description="What this skill does")
    version: str = "1.0.0"
    category: SkillCategory = SkillCategory.CUSTOM
    status: SkillStatus = SkillStatus.DRAFT

    # Parameters
    parameters: list[SkillParameter] = Field(default_factory=list)
    output_schema: dict[str, Any] = Field(default_factory=dict)

    # Implementation
    code: str = Field(default="", description="Python implementation code")
    template_id: str | None = None

    # Dependencies
    required_modules: list[str] = Field(default_factory=list, description="Required Python modules")
    required_permissions: list[str] = Field(default_factory=list, description="Required permissions")

    # Metadata
    author: str = ""
    tags: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    metadata: dict[str, Any] = Field(default_factory=dict)

    def get_parameter(self, name: str) -> SkillParameter | None:
        """Get a parameter by name."""
        for param in self.parameters:
            if param.name == name:
                return param
        return None

    def validate_parameters(self, params: dict[str, Any]) -> tuple[bool, list[str]]:
        """Validate a set of parameters against this skill's definition.

        Returns:
            Tuple of (is_valid, list_of_errors).
        """
        errors = []

        # Check required parameters
        for param in self.parameters:
            if param.required and param.name not in params:
                if param.default is None:
                    errors.append(f"Missing required parameter: {param.name}")
                continue

            if param.name in params:
                is_valid, error = param.validate_value(params[param.name])
                if not is_valid:
                    errors.append(f"Parameter '{param.name}': {error}")

        # Check for unknown parameters
        known_names = {p.name for p in self.parameters}
        for name in params:
            if name not in known_names:
                errors.append(f"Unknown parameter: {name}")

        return len(errors) == 0, errors

    def get_defaults(self) -> dict[str, Any]:
        """Get default parameter values."""
        return {
            param.name: param.default
            for param in self.parameters
            if param.default is not None
        }


# ---------------------------------------------------------------------------
# Built-in Templates
# ---------------------------------------------------------------------------
BUILTIN_TEMPLATES: list[SkillTemplate] = [
    SkillTemplate(
        name="anomaly_detect",
        display_name="Anomaly Detection",
        description="Detect anomalies in images using trained models",
        category=SkillCategory.ANOMALY_DETECTION,
        parameters=[
            SkillParameter(
                name="image_path",
                display_name="Image Path",
                description="Path to the image file",
                param_type=ParameterType.PATH,
                required=True,
            ),
            SkillParameter(
                name="model_name",
                display_name="Model Name",
                description="Anomaly detection model to use",
                param_type=ParameterType.ENUM,
                choices=["patchcore", "padim", "efficientad", "stfpm", "cflow"],
                default="patchcore",
            ),
            SkillParameter(
                name="category",
                display_name="Product Category",
                description="Product category for the model",
                param_type=ParameterType.STRING,
                required=False,
            ),
            SkillParameter(
                name="return_heatmap",
                display_name="Return Heatmap",
                description="Whether to generate anomaly heatmap",
                param_type=ParameterType.BOOLEAN,
                default=False,
            ),
        ],
        output_schema={
            "anomaly_score": "float",
            "severity": "str",
            "heatmap_path": "str | None",
        },
        code_template="""# Anomaly Detection Skill
from src.yanzhiti.industrial.anomaly import AnomalyDetector, InferenceInput

detector = AnomalyDetector(model_name="{model_name}")
detector.initialize()
result = detector.detect(InferenceInput(
    image_path="{image_path}",
    category="{category}",
    return_heatmap={return_heatmap},
))
print(f"Anomaly score: {{result.anomaly_score:.4f}}")
print(f"Severity: {{result.severity}}")
""",
        tags=["anomaly", "detection", "image"],
    ),
    SkillTemplate(
        name="rag_query",
        display_name="RAG Query",
        description="Query documents using Retrieval-Augmented Generation",
        category=SkillCategory.RAG_QUERY,
        parameters=[
            SkillParameter(
                name="query",
                display_name="Query",
                description="Natural language query",
                param_type=ParameterType.STRING,
                required=True,
            ),
            SkillParameter(
                name="paradigm",
                display_name="RAG Paradigm",
                description="RAG paradigm to use",
                param_type=ParameterType.ENUM,
                choices=["naive", "advanced", "modular", "graph", "agentic"],
                default="naive",
            ),
            SkillParameter(
                name="top_k",
                display_name="Top K Results",
                description="Number of documents to retrieve",
                param_type=ParameterType.INTEGER,
                default=5,
                min_value=1,
                max_value=50,
            ),
        ],
        output_schema={
            "answer": "str",
            "sources": "list[str]",
            "confidence": "float",
        },
        code_template="""# RAG Query Skill
from src.yanzhiti.industrial.rag import RAGPipeline, RAGParadigm

pipeline = RAGPipeline(paradigm=RAGParadigm("{paradigm}"))
result = pipeline.query("{query}", top_k={top_k})
print(f"Answer: {{result.answer}}")
print(f"Sources: {{result.sources}}")
print(f"Confidence: {{result.confidence:.2f}}")
""",
        tags=["rag", "query", "generation"],
    ),
    SkillTemplate(
        name="edge_deploy",
        display_name="Edge Deployment",
        description="Export and deploy models to edge devices",
        category=SkillCategory.EDGE_DEPLOYMENT,
        parameters=[
            SkillParameter(
                name="model_path",
                display_name="Model Path",
                description="Path to the PyTorch model",
                param_type=ParameterType.PATH,
                required=True,
            ),
            SkillParameter(
                name="quantization",
                display_name="Quantization Level",
                description="Model quantization level",
                param_type=ParameterType.ENUM,
                choices=["none", "fp16", "int8", "int4"],
                default="int8",
            ),
            SkillParameter(
                name="target_device",
                display_name="Target Device",
                description="Target edge device",
                param_type=ParameterType.STRING,
                default="cpu",
            ),
        ],
        output_schema={
            "export_path": "str",
            "model_size_mb": "float",
            "compression_ratio": "float",
        },
        code_template="""# Edge Deployment Skill
from src.yanzhiti.industrial.edge import ModelExporter, ExportConfig, ModelOptimizer, OptimizationConfig, QuantizationLevel

exporter = ModelExporter()
export_result = exporter.export_onnx("{model_path}", ExportConfig())

optimizer = ModelOptimizer()
opt_result = optimizer.optimize(
    export_result.output_path,
    OptimizationConfig(quantization=QuantizationLevel("{quantization}")),
)
print(f"Exported to: {{export_result.output_path}}")
print(f"Optimized size: {{opt_result.optimized_size_mb:.1f}} MB")
""",
        tags=["edge", "deploy", "export", "optimize"],
    ),
    SkillTemplate(
        name="safety_check",
        display_name="Safety Check",
        description="Execute a command in a sandboxed environment",
        category=SkillCategory.SAFETY_CHECK,
        parameters=[
            SkillParameter(
                name="command",
                display_name="Command",
                description="Command to execute safely",
                param_type=ParameterType.STRING,
                required=True,
            ),
            SkillParameter(
                name="timeout",
                display_name="Timeout (seconds)",
                description="Maximum execution time",
                param_type=ParameterType.INTEGER,
                default=300,
                min_value=1,
                max_value=3600,
            ),
            SkillParameter(
                name="network_isolated",
                display_name="Network Isolated",
                description="Disable network access",
                param_type=ParameterType.BOOLEAN,
                default=True,
            ),
        ],
        output_schema={
            "exit_code": "int",
            "stdout": "str",
            "stderr": "str",
            "execution_time": "float",
        },
        code_template="""# Safety Check Skill
from src.yanzhiti.industrial.safety import Sandbox, SandboxConfig

sandbox = Sandbox(SandboxConfig(
    timeout={timeout},
    network_isolated={network_isolated},
))
result = sandbox.execute("{command}")
print(f"Exit code: {{result.exit_code}}")
print(f"Output: {{result.stdout}}")
if result.stderr:
    print(f"Errors: {{result.stderr}}")
""",
        tags=["safety", "sandbox", "execution"],
    ),
    # -----------------------------------------------------------------------
    # Industrial Protocol Templates
    # -----------------------------------------------------------------------
    SkillTemplate(
        name="opcua_read",
        display_name="OPC-UA Data Read",
        description="Read data from OPC-UA server nodes with configurable sampling",
        category=SkillCategory.PROTOCOL_READ,
        parameters=[
            SkillParameter(
                name="server_url",
                display_name="Server URL",
                description="OPC-UA server endpoint (e.g. opc.tcp://localhost:4840)",
                param_type=ParameterType.STRING,
                required=True,
                example="opc.tcp://192.168.1.100:4840",
            ),
            SkillParameter(
                name="node_ids",
                display_name="Node IDs",
                description="List of OPC-UA node IDs to read",
                param_type=ParameterType.LIST,
                required=True,
                example='["ns=2;s=Temperature", "ns=2;s=Pressure"]',
            ),
            SkillParameter(
                name="sampling_interval",
                display_name="Sampling Interval (ms)",
                description="Data sampling interval in milliseconds",
                param_type=ParameterType.INTEGER,
                default=1000,
                min_value=100,
                max_value=60000,
            ),
            SkillParameter(
                name="security_mode",
                display_name="Security Mode",
                description="OPC-UA security mode",
                param_type=ParameterType.ENUM,
                choices=["none", "sign", "sign_encrypt"],
                default="none",
            ),
        ],
        output_schema={
            "values": "dict[str, Any]",
            "timestamp": "str",
            "quality": "str",
        },
        code_template="""# OPC-UA Read Skill
from src.yanzhiti.industrial.protocols.opcua import OPCUAClient, SecurityMode

client = OPCUAClient("{server_url}", security_mode=SecurityMode("{security_mode}"))
client.connect()

values = client.read_nodes({node_ids})
for node_id, value in values.items():
    print(f"{{node_id}}: {{value}}")

client.disconnect()
""",
        tags=["opcua", "protocol", "read", "data-collection"],
    ),
    SkillTemplate(
        name="opcua_write",
        display_name="OPC-UA Data Write",
        description="Write values to OPC-UA server nodes for control operations",
        category=SkillCategory.PROTOCOL_WRITE,
        parameters=[
            SkillParameter(
                name="server_url",
                display_name="Server URL",
                description="OPC-UA server endpoint",
                param_type=ParameterType.STRING,
                required=True,
                example="opc.tcp://192.168.1.100:4840",
            ),
            SkillParameter(
                name="write_values",
                display_name="Write Values",
                description="Dict of node_id -> value to write",
                param_type=ParameterType.DICT,
                required=True,
                example='{"ns=2;s=SetPoint": 75.0}',
            ),
            SkillParameter(
                name="confirm_write",
                display_name="Confirm Write",
                description="Read back value after write to confirm",
                param_type=ParameterType.BOOLEAN,
                default=True,
            ),
        ],
        output_schema={
            "success": "bool",
            "confirmed_values": "dict[str, Any]",
            "timestamp": "str",
        },
        code_template="""# OPC-UA Write Skill
from src.yanzhiti.industrial.protocols.opcua import OPCUAClient

client = OPCUAClient("{server_url}")
client.connect()

result = client.write_nodes({write_values})
if {confirm_write}:
    confirmed = client.read_nodes(list({write_values}.keys()))
    print(f"Confirmed values: {{confirmed}}")

client.disconnect()
""",
        tags=["opcua", "protocol", "write", "control"],
    ),
    SkillTemplate(
        name="mqtt_subscribe",
        display_name="MQTT Subscribe",
        description="Subscribe to MQTT topics and collect messages",
        category=SkillCategory.PROTOCOL_READ,
        parameters=[
            SkillParameter(
                name="broker_url",
                display_name="Broker URL",
                description="MQTT broker endpoint",
                param_type=ParameterType.STRING,
                required=True,
                example="mqtt://broker.example.com:1883",
            ),
            SkillParameter(
                name="topics",
                display_name="Topics",
                description="List of MQTT topics to subscribe",
                param_type=ParameterType.LIST,
                required=True,
                example='["factory/line1/temperature", "factory/line1/pressure"]',
            ),
            SkillParameter(
                name="duration_seconds",
                display_name="Duration (seconds)",
                description="How long to collect messages",
                param_type=ParameterType.INTEGER,
                default=60,
                min_value=1,
                max_value=3600,
            ),
            SkillParameter(
                name="qos",
                display_name="QoS Level",
                description="MQTT Quality of Service level",
                param_type=ParameterType.ENUM,
                choices=["0", "1", "2"],
                default="1",
            ),
        ],
        output_schema={
            "messages": "list[dict]",
            "total_count": "int",
            "topics_received": "list[str]",
        },
        code_template="""# MQTT Subscribe Skill
from src.yanzhiti.industrial.protocols.mqtt import MQTTClient

client = MQTTClient("{broker_url}")
client.connect()

messages = client.subscribe({topics}, duration={duration_seconds}, qos=int("{qos}"))
print(f"Collected {{len(messages)}} messages from {{len(set(m['topic'] for m in messages))}} topics")

client.disconnect()
""",
        tags=["mqtt", "protocol", "subscribe", "iot"],
    ),
    SkillTemplate(
        name="mqtt_publish",
        display_name="MQTT Publish",
        description="Publish messages to MQTT topics for event broadcasting",
        category=SkillCategory.PROTOCOL_WRITE,
        parameters=[
            SkillParameter(
                name="broker_url",
                display_name="Broker URL",
                description="MQTT broker endpoint",
                param_type=ParameterType.STRING,
                required=True,
                example="mqtt://broker.example.com:1883",
            ),
            SkillParameter(
                name="topic",
                display_name="Topic",
                description="MQTT topic to publish to",
                param_type=ParameterType.STRING,
                required=True,
                example="factory/line1/commands",
            ),
            SkillParameter(
                name="payload",
                display_name="Payload",
                description="Message payload (JSON string)",
                param_type=ParameterType.STRING,
                required=True,
                example='{"action": "start", "speed": 1200}',
            ),
            SkillParameter(
                name="retain",
                display_name="Retain Message",
                description="Whether to retain the message on broker",
                param_type=ParameterType.BOOLEAN,
                default=False,
            ),
        ],
        output_schema={
            "published": "bool",
            "message_id": "str",
            "timestamp": "str",
        },
        code_template="""# MQTT Publish Skill
from src.yanzhiti.industrial.protocols.mqtt import MQTTClient
import json

client = MQTTClient("{broker_url}")
client.connect()

payload = json.loads('{payload}')
client.publish("{topic}", payload, retain={retain})
print(f"Published to {{'{topic}'}}: {{payload}}")

client.disconnect()
""",
        tags=["mqtt", "protocol", "publish", "iot"],
    ),
    SkillTemplate(
        name="modbus_read",
        display_name="Modbus Data Read",
        description="Read holding registers or coils from Modbus TCP/RTU devices",
        category=SkillCategory.PROTOCOL_READ,
        parameters=[
            SkillParameter(
                name="host",
                display_name="Host",
                description="Modbus device IP address",
                param_type=ParameterType.STRING,
                required=True,
                example="192.168.1.200",
            ),
            SkillParameter(
                name="port",
                display_name="Port",
                description="Modbus TCP port",
                param_type=ParameterType.INTEGER,
                default=502,
                min_value=1,
                max_value=65535,
            ),
            SkillParameter(
                name="register_type",
                display_name="Register Type",
                description="Type of Modbus register to read",
                param_type=ParameterType.ENUM,
                choices=["holding", "input", "coil", "discrete"],
                default="holding",
            ),
            SkillParameter(
                name="address",
                display_name="Start Address",
                description="Starting register address",
                param_type=ParameterType.INTEGER,
                required=True,
                default=0,
                min_value=0,
                max_value=65535,
            ),
            SkillParameter(
                name="count",
                display_name="Register Count",
                description="Number of registers to read",
                param_type=ParameterType.INTEGER,
                default=1,
                min_value=1,
                max_value=125,
            ),
            SkillParameter(
                name="unit_id",
                display_name="Unit ID",
                description="Modbus slave unit ID",
                param_type=ParameterType.INTEGER,
                default=1,
                min_value=1,
                max_value=247,
            ),
        ],
        output_schema={
            "values": "list[int | float]",
            "address": "int",
            "count": "int",
            "timestamp": "str",
        },
        code_template="""# Modbus Read Skill
from src.yanzhiti.industrial.protocols.modbus import ModbusClient, RegisterType

client = ModbusClient("{host}", port={port})
client.connect()

values = client.read_registers(
    register_type=RegisterType("{register_type}"),
    address={address},
    count={count},
    unit_id={unit_id},
)
print(f"Read {{len(values)}} values from address {{'{address}'}}: {{values}}")

client.disconnect()
""",
        tags=["modbus", "protocol", "read", "plc"],
    ),
    SkillTemplate(
        name="modbus_write",
        display_name="Modbus Data Write",
        description="Write values to Modbus holding registers or coils for PLC control",
        category=SkillCategory.PROTOCOL_WRITE,
        parameters=[
            SkillParameter(
                name="host",
                display_name="Host",
                description="Modbus device IP address",
                param_type=ParameterType.STRING,
                required=True,
                example="192.168.1.200",
            ),
            SkillParameter(
                name="port",
                display_name="Port",
                description="Modbus TCP port",
                param_type=ParameterType.INTEGER,
                default=502,
            ),
            SkillParameter(
                name="register_type",
                display_name="Register Type",
                description="Type of Modbus register to write",
                param_type=ParameterType.ENUM,
                choices=["holding", "coil"],
                default="holding",
            ),
            SkillParameter(
                name="address",
                display_name="Start Address",
                description="Starting register address",
                param_type=ParameterType.INTEGER,
                required=True,
                default=0,
            ),
            SkillParameter(
                name="values",
                display_name="Values",
                description="Values to write (list of ints for holding, list of bools for coil)",
                param_type=ParameterType.LIST,
                required=True,
                example="[100, 200, 300]",
            ),
            SkillParameter(
                name="unit_id",
                display_name="Unit ID",
                description="Modbus slave unit ID",
                param_type=ParameterType.INTEGER,
                default=1,
            ),
        ],
        output_schema={
            "success": "bool",
            "written_count": "int",
            "timestamp": "str",
        },
        code_template="""# Modbus Write Skill
from src.yanzhiti.industrial.protocols.modbus import ModbusClient, RegisterType

client = ModbusClient("{host}", port={port})
client.connect()

result = client.write_registers(
    register_type=RegisterType("{register_type}"),
    address={address},
    values={values},
    unit_id={unit_id},
)
print(f"Write result: {{result}}")

client.disconnect()
""",
        tags=["modbus", "protocol", "write", "plc", "control"],
    ),
]


# ---------------------------------------------------------------------------
# Skill Builder
# ---------------------------------------------------------------------------
class SkillBuilder:
    """Builder for creating, validating, and managing AI skills.

    Provides a fluent API for skill creation, template-based generation,
    parameter validation, and skill packaging.

    Usage::

        builder = SkillBuilder()

        # Create from template
        skill = builder.from_template("anomaly_detect")
        skill = builder.set_param(skill, "model_name", "efficientad")
        skill = builder.validate(skill)

        # Create from scratch
        skill = builder.create("my_skill", category=SkillCategory.CUSTOM)
        skill = builder.add_param(skill, SkillParameter(
            name="input_file",
            param_type=ParameterType.PATH,
            required=True,
        ))
        skill = builder.set_code(skill, "print('Hello')")
    """

    def __init__(self, event_bus: EventBus | None = None) -> None:
        self._skills: dict[str, SkillDefinition] = {}
        self._templates: dict[str, SkillTemplate] = {}
        self._event_bus = event_bus or get_event_bus()
        self._register_builtin_templates()

    def _register_builtin_templates(self) -> None:
        """Register built-in skill templates."""
        for template in BUILTIN_TEMPLATES:
            self._templates[template.name] = template

    # ------------------------------------------------------------------
    # Template management
    # ------------------------------------------------------------------
    def register_template(self, template: SkillTemplate) -> None:
        """Register a new skill template."""
        self._templates[template.name] = template
        self._event_bus.publish_sync(
            Event(
                event_type="skill.template_registered",
                payload={
                    "template_id": template.template_id,
                    "name": template.name,
                },
            ),
        )

    def get_template(self, name: str) -> SkillTemplate | None:
        """Get a template by name."""
        return self._templates.get(name)

    def list_templates(self, category: SkillCategory | None = None) -> list[SkillTemplate]:
        """List available templates, optionally filtered by category."""
        templates = list(self._templates.values())
        if category:
            templates = [t for t in templates if t.category == category]
        return templates

    # ------------------------------------------------------------------
    # Skill creation
    # ------------------------------------------------------------------
    def create(
        self,
        name: str,
        *,
        display_name: str = "",
        description: str = "",
        category: SkillCategory = SkillCategory.CUSTOM,
        version: str = "1.0.0",
        author: str = "",
    ) -> SkillDefinition:
        """Create a new skill definition from scratch.

        Args:
            name: Unique skill name (snake_case).
            display_name: Human-readable name.
            description: Skill description.
            category: Skill category.
            version: Semantic version.
            author: Author name.

        Returns:
            New SkillDefinition in DRAFT status.
        """
        # Validate name format
        if not re.match(r"^[a-z][a-z0-9_]*$", name):
            raise ValueError(f"Skill name must be snake_case (lowercase, numbers, underscores): {name}")

        skill = SkillDefinition(
            name=name,
            display_name=display_name or name.replace("_", " ").title(),
            description=description,
            category=category,
            version=version,
            author=author,
            status=SkillStatus.DRAFT,
        )
        self._skills[skill.skill_id] = skill

        self._event_bus.publish_sync(
            Event(
                event_type="skill.created",
                payload={
                    "skill_id": skill.skill_id,
                    "name": name,
                    "category": category.value,
                },
            ),
        )

        return skill

    def from_template(
        self,
        template_name: str,
        *,
        name: str | None = None,
        overrides: dict[str, Any] | None = None,
    ) -> SkillDefinition:
        """Create a skill from a template.

        Args:
            template_name: Template name to use.
            name: Optional custom skill name (defaults to template name).
            overrides: Optional parameter overrides.

        Returns:
            New SkillDefinition based on the template.
        """
        template = self._templates.get(template_name)
        if template is None:
            raise ValueError(f"Template '{template_name}' not found. Available: {list(self._templates.keys())}")

        skill_name = name or template_name
        skill = SkillDefinition(
            name=skill_name,
            display_name=template.display_name or template.name.replace("_", " ").title(),
            description=template.description,
            category=template.category,
            version=template.version,
            parameters=list(template.parameters),
            output_schema=template.output_schema,
            code=template.code_template,
            template_id=template.template_id,
            tags=list(template.tags),
            metadata=dict(template.metadata),
            status=SkillStatus.DRAFT,
        )

        # Apply overrides
        if overrides:
            for key, value in overrides.items():
                if hasattr(skill, key):
                    setattr(skill, key, value)

        self._skills[skill.skill_id] = skill

        self._event_bus.publish_sync(
            Event(
                event_type="skill.created_from_template",
                payload={
                    "skill_id": skill.skill_id,
                    "template": template_name,
                    "name": skill_name,
                },
            ),
        )

        return skill

    # ------------------------------------------------------------------
    # Skill modification (fluent API)
    # ------------------------------------------------------------------
    def add_param(self, skill: SkillDefinition, param: SkillParameter) -> SkillDefinition:
        """Add a parameter to a skill definition."""
        # Check for duplicate
        if skill.get_parameter(param.name):
            raise ValueError(f"Parameter '{param.name}' already exists in skill '{skill.name}'")

        skill.parameters.append(param)
        skill.updated_at = datetime.now(UTC)
        return skill

    def remove_param(self, skill: SkillDefinition, param_name: str) -> SkillDefinition:
        """Remove a parameter from a skill definition."""
        skill.parameters = [p for p in skill.parameters if p.name != param_name]
        skill.updated_at = datetime.now(UTC)
        return skill

    def set_code(self, skill: SkillDefinition, code: str) -> SkillDefinition:
        """Set the implementation code for a skill."""
        skill.code = code
        skill.updated_at = datetime.now(UTC)
        return skill

    def set_output_schema(self, skill: SkillDefinition, schema: dict[str, Any]) -> SkillDefinition:
        """Set the output schema for a skill."""
        skill.output_schema = schema
        skill.updated_at = datetime.now(UTC)
        return skill

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    def validate(self, skill: SkillDefinition) -> tuple[bool, list[str]]:
        """Validate a skill definition for completeness and correctness.

        Returns:
            Tuple of (is_valid, list_of_errors).
        """
        errors = []

        # Name validation
        if not skill.name:
            errors.append("Skill name is required")
        elif not re.match(r"^[a-z][a-z0-9_]*$", skill.name):
            errors.append(f"Invalid skill name format: {skill.name}")

        # Description validation
        if not skill.description:
            errors.append("Skill description is required")

        # Parameter validation
        param_names = set()
        for param in skill.parameters:
            if param.name in param_names:
                errors.append(f"Duplicate parameter name: {param.name}")
            param_names.add(param.name)

            if param.param_type == ParameterType.ENUM and not param.choices:
                errors.append(f"Enum parameter '{param.name}' must have choices defined")

        # Code validation
        if not skill.code:
            errors.append("Skill implementation code is required")
        else:
            # Basic syntax check
            try:
                compile(skill.code, f"<skill:{skill.name}>", "exec")
            except SyntaxError as e:
                errors.append(f"Code syntax error at line {e.lineno}: {e.msg}")

        # Required permissions validation
        if skill.required_permissions:
            valid_prefixes = {"anomaly:", "rag:", "edge:", "safety:", "auth:", "tenant:", "compliance:", "system:"}
            for perm in skill.required_permissions:
                if not any(perm.startswith(p) for p in valid_prefixes):
                    errors.append(f"Invalid permission format: {perm}")

        # Update status
        if not errors:
            skill.status = SkillStatus.VALIDATED
        else:
            skill.status = SkillStatus.DRAFT

        return len(errors) == 0, errors

    # ------------------------------------------------------------------
    # Skill management
    # ------------------------------------------------------------------
    def get_skill(self, skill_id: str) -> SkillDefinition | None:
        """Get a skill by ID."""
        return self._skills.get(skill_id)

    def get_skill_by_name(self, name: str) -> SkillDefinition | None:
        """Get a skill by name."""
        for skill in self._skills.values():
            if skill.name == name:
                return skill
        return None

    def list_skills(
        self,
        category: SkillCategory | None = None,
        status: SkillStatus | None = None,
    ) -> list[SkillDefinition]:
        """List skills with optional filters."""
        skills = list(self._skills.values())
        if category:
            skills = [s for s in skills if s.category == category]
        if status:
            skills = [s for s in skills if s.status == status]
        return skills

    def publish_skill(self, skill_id: str) -> tuple[bool, list[str]]:
        """Validate and publish a skill.

        Returns:
            Tuple of (success, list_of_errors).
        """
        skill = self._skills.get(skill_id)
        if skill is None:
            return False, [f"Skill '{skill_id}' not found"]

        is_valid, errors = self.validate(skill)
        if not is_valid:
            return False, errors

        skill.status = SkillStatus.PUBLISHED
        skill.updated_at = datetime.now(UTC)

        self._event_bus.publish_sync(
            Event(
                event_type="skill.published",
                payload={
                    "skill_id": skill_id,
                    "name": skill.name,
                    "version": skill.version,
                },
            ),
        )

        return True, []

    def deprecate_skill(self, skill_id: str, reason: str = "") -> bool:
        """Mark a skill as deprecated."""
        skill = self._skills.get(skill_id)
        if skill is None:
            return False

        skill.status = SkillStatus.DEPRECATED
        skill.updated_at = datetime.now(UTC)
        skill.metadata["deprecation_reason"] = reason

        self._event_bus.publish_sync(
            Event(event_type="skill.deprecated", payload={"skill_id": skill_id, "name": skill.name, "reason": reason}),
        )
        return True

    # ------------------------------------------------------------------
    # Code generation
    # ------------------------------------------------------------------
    def generate_code(
        self,
        skill: SkillDefinition,
        params: dict[str, Any] | None = None,
    ) -> str:
        """Generate executable code from a skill definition with parameter substitution.

        Args:
            skill: Skill definition.
            params: Parameter values to substitute into the code template.

        Returns:
            Generated Python code string.
        """
        code = skill.code

        # Substitute parameters
        if params:
            # Validate parameters first
            is_valid, errors = skill.validate_parameters(params)
            if not is_valid:
                raise ValueError(f"Invalid parameters: {errors}")

            # Merge with defaults
            merged = skill.get_defaults()
            merged.update(params)

            # Simple string substitution for {param_name} placeholders
            for key, value in merged.items():
                placeholder = "{" + key + "}"
                if placeholder in code:
                    code = code.replace(placeholder, str(value))

        return code

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------
    def export_skill(self, skill: SkillDefinition) -> str:
        """Export a skill definition to JSON string."""
        return skill.model_dump_json(indent=2)

    def import_skill(self, json_str: str) -> SkillDefinition:
        """Import a skill definition from JSON string."""
        skill = SkillDefinition.model_validate_json(json_str)
        self._skills[skill.skill_id] = skill
        return skill

    def save_skill(self, skill: SkillDefinition, directory: str | Path) -> Path:
        """Save a skill definition to a JSON file.

        Args:
            skill: Skill definition to save.
            directory: Directory to save to.

        Returns:
            Path to the saved file.
        """
        dir_path = Path(directory)
        dir_path.mkdir(parents=True, exist_ok=True)

        file_path = dir_path / f"{skill.name}.json"
        file_path.write_text(skill.model_dump_json(indent=2), encoding="utf-8")

        return file_path

    def load_skill(self, file_path: str | Path) -> SkillDefinition:
        """Load a skill definition from a JSON file."""
        path = Path(file_path)
        content = path.read_text(encoding="utf-8")
        skill = SkillDefinition.model_validate_json(content)
        self._skills[skill.skill_id] = skill
        return skill

    # ------------------------------------------------------------------
    # Statistics
    # ------------------------------------------------------------------
    def get_stats(self) -> dict[str, Any]:
        """Get skill builder statistics."""
        skills = list(self._skills.values())
        return {
            "total_skills": len(skills),
            "by_status": {
                status.value: sum(1 for s in skills if s.status == status)
                for status in SkillStatus
            },
            "by_category": {
                cat.value: sum(1 for s in skills if s.category == cat)
                for cat in SkillCategory
            },
            "total_templates": len(self._templates),
            "builtin_templates": len(BUILTIN_TEMPLATES),
        }
