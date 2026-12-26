"""LangFuse 集成 - 将 EvoAgent 的 Trace 数据发送到 LangFuse 平台

LangFuse 是开源的 LLM 可观测性平台（MIT License），提供：
- Trace/Span 全链路追踪
- Prompt 版本管理
- Score 评估框架
- 成本分析

参考: https://langfuse.com/docs
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)


@dataclass
class LangFuseConfig:
    """LangFuse 配置

    属性:
        public_key: LangFuse 公钥
        secret_key: LangFuse 密钥
        host: LangFuse 服务地址（默认云端，可自托管）
        enabled: 是否启用集成
        flush_interval: 缓冲区刷新间隔（秒）
        max_batch_size: 批量发送最大条数
    """
    public_key: str = ""
    secret_key: str = ""
    host: str = "https://cloud.langfuse.com"
    enabled: bool = False
    flush_interval: float = 1.0
    max_batch_size: int = 100


class LangFuseIntegration:
    """LangFuse 集成 - 将 EvoAgent Trace 数据同步到 LangFuse

    核心功能:
        - 创建 LangFuse Trace（对应 EvoAgent Trace）
        - 创建 LangFuse Span（对应 EvoAgent Span）
        - 添加评估分数（对应 EvoAgent Score）
        - 优雅处理 langfuse 包未安装的情况

    用法示例:
        integration = LangFuseIntegration()

        # 创建 trace
        langfuse_trace_id = integration.create_trace(
            trace_id="evo_trace_123",
            name="用户请求",
            metadata={"env": "prod"},
            user_id="user_1",
        )

        # 创建 span
        integration.create_span(
            trace_id="evo_trace_123",
            span_id="evo_span_456",
            name="LLM调用",
            span_type="llm",
            input_data={"prompt": "你好"},
        )

        # 结束 span
        integration.end_span(
            trace_id="evo_trace_123",
            span_id="evo_span_456",
            output_data={"response": "你好！"},
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )

        # 添加评分
        integration.add_score(
            trace_id="evo_trace_123",
            name="quality",
            value=0.95,
        )

        # 刷新并关闭
        integration.flush()
        integration.shutdown()
    """

    def __init__(self, config: Optional[LangFuseConfig] = None):
        """初始化 LangFuse 集成

        参数:
            config: LangFuse 配置，为 None 时从环境变量读取
        """
        self.config = config or LangFuseConfig(
            public_key=os.environ.get("LANGFUSE_PUBLIC_KEY", ""),
            secret_key=os.environ.get("LANGFUSE_SECRET_KEY", ""),
            host=os.environ.get("LANGFUSE_HOST", "https://cloud.langfuse.com"),
            enabled=bool(os.environ.get("LANGFUSE_PUBLIC_KEY")),
        )
        self._client = None
        # evoagent_trace_id -> langfuse_trace_id 映射
        self._trace_map: Dict[str, str] = {}
        # span_id -> langfuse span 对象映射（用于后续更新）
        self._span_map: Dict[str, Any] = {}

    def _get_client(self):
        """获取 LangFuse 客户端（懒加载）

        返回:
            Langfuse 客户端实例，未安装或未启用时返回 None
        """
        if self._client is None and self.config.enabled:
            try:
                from langfuse import Langfuse
                self._client = Langfuse(
                    public_key=self.config.public_key,
                    secret_key=self.config.secret_key,
                    host=self.config.host,
                )
            except ImportError:
                logger.warning("langfuse 包未安装，LangFuse 集成已禁用。请运行: pip install langfuse")
                self.config.enabled = False
        return self._client

    def create_trace(
        self,
        trace_id: str,
        name: str,
        metadata: Optional[Dict[str, Any]] = None,
        user_id: Optional[str] = None,
        session_id: Optional[str] = None,
    ) -> Optional[str]:
        """创建 LangFuse Trace

        参数:
            trace_id: EvoAgent trace ID（同时用作 LangFuse trace ID）
            name: trace 名称
            metadata: 元数据
            user_id: 用户 ID
            session_id: 会话 ID

        返回:
            LangFuse trace ID，未启用时返回 None
        """
        client = self._get_client()
        if not client:
            return None

        try:
            client.trace(
                id=trace_id,
                name=name,
                metadata=metadata or {},
                user_id=user_id,
                session_id=session_id,
            )
            self._trace_map[trace_id] = trace_id
            return trace_id
        except Exception as e:
            logger.error(f"LangFuse 创建 trace 失败: {e}")
            return None

    def create_span(
        self,
        trace_id: str,
        span_id: str,
        name: str,
        span_type: str = "span",
        input_data: Any = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        """创建 LangFuse Span

        参数:
            trace_id: EvoAgent trace ID
            span_id: EvoAgent span ID（同时用作 LangFuse span ID）
            name: span 名称
            span_type: span 类型（span, llm, tool 等）
            input_data: 输入数据
            metadata: 元数据

        返回:
            LangFuse span ID，未启用或 trace 不存在时返回 None
        """
        client = self._get_client()
        if not client:
            return None

        langfuse_trace_id = self._trace_map.get(trace_id)
        if not langfuse_trace_id:
            logger.warning(f"LangFuse: trace {trace_id} 未注册，无法创建 span")
            return None

        try:
            trace = client.get_trace(langfuse_trace_id)
            span = trace.span(
                id=span_id,
                name=name,
                type=span_type,
                input=input_data,
                metadata=metadata or {},
            )
            self._span_map[span_id] = span
            return span_id
        except Exception as e:
            logger.error(f"LangFuse 创建 span 失败: {e}")
            return None

    def end_span(
        self,
        trace_id: str,
        span_id: str,
        output_data: Any = None,
        usage: Optional[Dict[str, int]] = None,
    ) -> None:
        """结束 LangFuse Span

        参数:
            trace_id: EvoAgent trace ID（保留用于日志）
            span_id: EvoAgent span ID
            output_data: 输出数据
            usage: token 使用量（prompt_tokens, completion_tokens, total_tokens）
        """
        span = self._span_map.get(span_id)
        if span is None:
            return

        try:
            update_kwargs = {}
            if output_data is not None:
                update_kwargs["output"] = output_data
            if usage is not None:
                update_kwargs["usage"] = usage
            if update_kwargs:
                span.end(**update_kwargs)
            else:
                span.end()
            # 清理 span 映射
            del self._span_map[span_id]
        except Exception as e:
            logger.error(f"LangFuse 结束 span 失败: {e}")

    def add_score(
        self,
        trace_id: str,
        name: str,
        value: float,
        comment: Optional[str] = None,
        source: str = "auto",
    ) -> None:
        """添加评估分数

        参数:
            trace_id: EvoAgent trace ID
            name: 评分名称
            value: 分值
            comment: 备注
            source: 评分来源（auto, user, llm_judge）
        """
        client = self._get_client()
        if not client:
            return

        langfuse_trace_id = self._trace_map.get(trace_id)
        if not langfuse_trace_id:
            logger.warning(f"LangFuse: trace {trace_id} 未注册，无法添加评分")
            return

        try:
            trace = client.get_trace(langfuse_trace_id)
            trace.score(name=name, value=value, comment=comment, source=source)
        except Exception as e:
            logger.error(f"LangFuse 添加评分失败: {e}")

    def flush(self) -> None:
        """刷新缓冲区，确保所有数据已发送"""
        client = self._get_client()
        if client:
            try:
                client.flush()
            except Exception as e:
                logger.error(f"LangFuse flush 失败: {e}")

    def shutdown(self) -> None:
        """关闭连接，刷新并释放资源"""
        self.flush()
        self._client = None
        self._trace_map.clear()
        self._span_map.clear()
