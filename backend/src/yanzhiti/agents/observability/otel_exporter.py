"""OpenTelemetry 导出器 - 将 EvoAgent Trace 数据导出为 OTLP 格式

支持导出到任何 OpenTelemetry 兼容的后端（Jaeger, Zipkin, Grafana Tempo 等）

参考: https://opentelemetry.io/docs/
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class OTelConfig:
    """OpenTelemetry 配置

    属性:
        endpoint: OTLP gRPC 端点地址
        service_name: 服务名称（用于标识来源）
        enabled: 是否启用导出
        export_interval: 批量导出间隔（秒）
    """
    endpoint: str = "http://localhost:4317"
    service_name: str = "evoagent"
    enabled: bool = False
    export_interval: float = 5.0


class OTelExporter:
    """OpenTelemetry 导出器 - 将 EvoAgent Trace 数据导出为 OTLP 格式

    核心功能:
        - 初始化 OpenTelemetry TracerProvider
        - 配置 OTLP gRPC 导出器
        - 创建和管理 Span
        - 优雅处理 opentelemetry 包未安装的情况

    用法示例:
        exporter = OTelExporter(config=OTelConfig(
            endpoint="http://localhost:4317",
            enabled=True,
        ))
        exporter.setup()

        # 开始 span
        span = exporter.start_span("LLM调用", attributes={"model": "gpt-4"})

        # 结束 span
        if span:
            span.end()

        # 关闭
        exporter.shutdown()
    """

    def __init__(self, config: Optional[OTelConfig] = None):
        """初始化 OpenTelemetry 导出器

        参数:
            config: OTel 配置，为 None 时使用默认配置
        """
        self.config = config or OTelConfig()
        self._provider = None
        self._tracer = None

    def setup(self) -> None:
        """初始化 OpenTelemetry TracerProvider 和导出器

        需要在使用 start_span 之前调用。
        如果 opentelemetry 包未安装，将自动禁用。
        """
        if not self.config.enabled:
            return

        try:
            from opentelemetry import trace
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor
            from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
                OTLPSpanExporter,
            )

            exporter = OTLPSpanExporter(endpoint=self.config.endpoint)
            provider = TracerProvider()
            processor = BatchSpanProcessor(
                exporter,
                schedule_delay_millis=int(self.config.export_interval * 1000),
            )
            provider.add_span_processor(processor)
            trace.set_tracer_provider(provider)
            self._provider = provider
            self._tracer = trace.get_tracer(self.config.service_name)
        except ImportError:
            logger.warning(
                "opentelemetry 包未安装，OTel 导出已禁用。"
                "请运行: pip install opentelemetry-api opentelemetry-sdk "
                "opentelemetry-exporter-otlp-proto-grpc"
            )
            self.config.enabled = False
        except Exception as e:
            logger.error(f"OpenTelemetry 初始化失败: {e}")
            self.config.enabled = False

    def start_span(
        self,
        name: str,
        attributes: Optional[Dict[str, Any]] = None,
    ):
        """开始一个 Span

        参数:
            name: span 名称
            attributes: span 属性

        返回:
            OpenTelemetry Span 对象，未启用时返回 None
        """
        if not self._tracer:
            return None

        try:
            return self._tracer.start_span(name, attributes=attributes)
        except Exception as e:
            logger.error(f"OpenTelemetry 创建 span 失败: {e}")
            return None

    def shutdown(self) -> None:
        """关闭 TracerProvider，刷新并释放资源"""
        if self._provider:
            try:
                self._provider.shutdown()
            except Exception as e:
                logger.error(f"OpenTelemetry 关闭失败: {e}")
            finally:
                self._provider = None
                self._tracer = None
