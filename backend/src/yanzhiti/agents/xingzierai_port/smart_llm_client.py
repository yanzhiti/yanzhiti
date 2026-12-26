#!/usr/bin/env python3
"""
SmartLLMClient - 智能 LLM 客户端

自动模型切换，用户无感知的模型管理：
1. 自动选择最优模型
2. 用量监控（80% 阈值自动切换）
3. 429 限流自动切换
4. 本地模型兜底

用法:
    client = SmartLLMClient()
    response = await client.ask("生成一个 LED 闪烁原理图")
"""

import asyncio
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.yanzhiti.agents.xingzierai_port.agentscope_core.model import ChatModelBase

from .providers.provider_manager import ProviderManager
from .providers.retry_chat_model import RetryChatModel
from .providers.retry_chat_model import RetryConfig as RetryConfigBase
from .constant import LLM_MAX_RETRIES, LLM_BACKOFF_BASE, LLM_BACKOFF_CAP
from .task_classifier import TaskClassifier, TaskComplexity, get_task_classifier
from .concurrent_runner import ConcurrentRunner, ModelResult, get_quality_scorer
from .adaptive_learner import AdaptiveLearner, FeedbackType, get_adaptive_learner
from .routing_history import RoutingHistory, get_routing_history

logger = logging.getLogger(__name__)


class ModelPriority(str, Enum):
    """模型优先级"""
    PRIMARY = "primary"      # MiniMax (高速)
    FALLBACK = "fallback"    # DeepSeek (备用)
    EMERGENCY = "emergency"  # Ollama (本地兜底)


@dataclass
class ModelConfig:
    """模型配置"""
    name: str
    provider_id: str
    priority: ModelPriority
    max_requests: Optional[int] = None  # 最大请求次数，None 表示不限
    period_hours: float = 5.0  # 周期（小时）
    enabled: bool = True


@dataclass
class UsageStats:
    """用量统计"""
    calls: int = 0
    tokens: int = 0
    last_reset: Optional[datetime] = None
    period_calls: int = 0


# 使用 retry_chat_model 中的 RetryConfig，避免重复定义
# from .providers.retry_chat_model import RetryConfig


class UsageMonitor:
    """
    API 用量监控器
    
    监控 API 用量，在达到阈值时触发切换
    """
    
    DEFAULT_THRESHOLD = 0.8  # 80% 阈值
    USAGE_API = "http://v2api.aicodee.com/chaxun"
    
    def __init__(self, threshold: float = None):
        """
        初始化用量监控器
        
        Args:
            threshold: 切换阈值（0.0-1.0），默认 0.8
        """
        self.threshold = threshold or self.DEFAULT_THRESHOLD
        self.usage_file = Path.home() / ".xingzierai" / "usage_tracker.json"
        self.usage_data: Dict[str, UsageStats] = {}
        self._ensure_usage_file()
        self._load_usage()
        
    def _ensure_usage_file(self):
        """确保用量文件存在"""
        self.usage_file.parent.mkdir(parents=True, exist_ok=True)
        if not self.usage_file.exists():
            self._save_usage()
    
    def _load_usage(self):
        """从文件加载用量数据"""
        try:
            if self.usage_file.exists():
                with open(self.usage_file, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                for model_name, stats in data.items():
                    last_reset = None
                    if stats.get('last_reset'):
                        last_reset = datetime.fromisoformat(stats['last_reset'])
                    self.usage_data[model_name] = UsageStats(
                        calls=stats.get('calls', 0),
                        tokens=stats.get('tokens', 0),
                        last_reset=last_reset,
                        period_calls=stats.get('period_calls', 0)
                    )
        except Exception as e:
            logger.warning(f"Failed to load usage data: {e}")
            self.usage_data = {}
    
    def _save_usage(self):
        """保存用量数据到文件"""
        try:
            data = {}
            for model_name, stats in self.usage_data.items():
                data[model_name] = {
                    'calls': stats.calls,
                    'tokens': stats.tokens,
                    'last_reset': stats.last_reset.isoformat() if stats.last_reset else None,
                    'period_calls': stats.period_calls
                }
            with open(self.usage_file, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"Failed to save usage data: {e}")
    
    def record_usage(self, model_name: str, tokens: int = 0):
        """
        记录一次 API 调用
        
        Args:
            model_name: 模型名称
            tokens: 使用的 token 数
        """
        if model_name not in self.usage_data:
            self.usage_data[model_name] = UsageStats()
        
        stats = self.usage_data[model_name]
        stats.calls += 1
        stats.tokens += tokens
        stats.period_calls += 1
        
        # 检查是否需要重置周期计数器
        if stats.last_reset:
            elapsed = datetime.now() - stats.last_reset
            if elapsed.total_seconds() > 5 * 3600:  # 5 小时周期
                stats.period_calls = 1
                stats.last_reset = datetime.now()
        else:
            stats.last_reset = datetime.now()
            stats.period_calls = 1
        
        self._save_usage()
    
    def get_usage(self, model_name: str) -> float:
        """
        获取当前用量百分比
        
        Args:
            model_name: 模型名称
            
        Returns:
            float: 用量百分比（0.0-1.0）
        """
        if model_name not in self.usage_data:
            return 0.0
        
        stats = self.usage_data[model_name]
        
        # 检查是否需要重置周期
        if stats.last_reset:
            elapsed = datetime.now() - stats.last_reset
            if elapsed.total_seconds() > 5 * 3600:
                return 0.0
        
        # MiniMax-M2.7-highspeed 限额 400 次/5 小时
        if model_name == "MiniMax-M2.7-highspeed":
            limit = 400
            return min(stats.period_calls / limit, 1.0)
        
        return 0.0
    
    def should_switch(self, model_name: str) -> bool:
        """
        检查是否应该切换模型
        
        Args:
            model_name: 模型名称
            
        Returns:
            bool: 是否应该切换
        """
        usage = self.get_usage(model_name)
        return usage >= self.threshold
    
    def get_usage_stats(self) -> Dict[str, Dict[str, Any]]:
        """获取所有模型的用量统计"""
        stats = {}
        for model_name, usage_stats in self.usage_data.items():
            usage = self.get_usage(model_name)
            stats[model_name] = {
                'calls': usage_stats.calls,
                'tokens': usage_stats.tokens,
                'period_calls': usage_stats.period_calls,
                'usage_percentage': usage * 100,
                'should_switch': self.should_switch(model_name)
            }
        return stats


class LLMError(Exception):
    """LLM 错误"""
    
    def __init__(self, message: str, code: str = None):
        self.message = message
        self.code = code
        super().__init__(message)


class SmartLLMClient:
    """
    智能 LLM 客户端
    
    自动模型切换，用户无感知的模型管理：
    1. MiniMax (高速) -> 2. DeepSeek (备用) -> 3. Ollama (本地兜底)
    """
    
    def __init__(self, config_path: Optional[str] = None):
        """
        初始化智能客户端
        
        Args:
            config_path: 配置文件路径，None 则使用默认配置
        """
        self.config_path = config_path
        self.usage_monitor = UsageMonitor()
        self.provider_manager = ProviderManager.get_instance()
        
        # 智能路由配置
        self.smart_routing_enabled = True
        self.task_classifier = get_task_classifier()
        
        # 自适应学习
        self.adaptive_learner = get_adaptive_learner()
        self.routing_history = get_routing_history()
        
        # 模型配置
        self.model_configs = self._load_model_configs()
        
        # 当前模型索引
        self.current_model_index = 0
        
        # 初始化模型
        self._init_models()
        
        # 初始化并发执行器
        self._init_concurrent_runner()
        
        logger.info("SmartLLMClient: 初始化完成")
    
    def _load_model_configs(self) -> List[ModelConfig]:
        """从 ProviderManager 动态加载模型配置"""
        configs = []
        seen_provider_ids = set()
        
        # 1. 获取全局 active model 作为 PRIMARY
        active = self.provider_manager.get_active_model()
        if active and active.provider_id and active.model:
            provider = self.provider_manager.get_provider(active.provider_id)
            if provider:
                configs.append(ModelConfig(
                    name=active.model,
                    provider_id=active.provider_id,
                    priority=ModelPriority.PRIMARY,
                    max_requests=400,
                    period_hours=5.0,
                    enabled=True
                ))
                seen_provider_ids.add(active.provider_id)
                logger.info(f"SmartLLMClient: 从ProviderManager加载主模型 {active.model} ({active.provider_id})")
        
        # 2. 收集所有云端 provider 作为 FALLBACK
        all_providers = {
            **self.provider_manager.builtin_providers,
            **self.provider_manager.custom_providers
        }
        fallback_added = False
        for pid, provider in all_providers.items():
            if pid in seen_provider_ids:
                continue
            if provider.is_local:
                continue
            if not provider.api_key:
                continue
            
            for model_info in (provider.models or []):
                configs.append(ModelConfig(
                    name=model_info.id,
                    provider_id=pid,
                    priority=ModelPriority.FALLBACK,
                    max_requests=None,
                    enabled=True
                ))
                seen_provider_ids.add(pid)
                fallback_added = True
                logger.info(f"SmartLLMClient: 从ProviderManager加载备用模型 {model_info.id} ({pid})")
                break
        
        # 3. 收集本地 provider 作为 EMERGENCY
        for pid, provider in all_providers.items():
            if pid in seen_provider_ids:
                continue
            if not provider.is_local:
                continue
            
            for model_info in (provider.models or []):
                configs.append(ModelConfig(
                    name=model_info.id,
                    provider_id=pid,
                    priority=ModelPriority.EMERGENCY,
                    max_requests=None,
                    enabled=True
                ))
                seen_provider_ids.add(pid)
                logger.info(f"SmartLLMClient: 从ProviderManager加载本地模型 {model_info.id} ({pid})")
                break
        
        # 如果没有从 ProviderManager 加载到任何模型，使用默认配置
        if not configs:
            logger.warning("SmartLLMClient: ProviderManager 没有可用模型，使用默认配置")
            configs = [
                ModelConfig(
                    name="MiniMax-M2.7-highspeed",
                    provider_id="minimax-cn",
                    priority=ModelPriority.PRIMARY,
                    max_requests=400,
                    period_hours=5.0,
                    enabled=True
                ),
                ModelConfig(
                    name="deepseek-chat",
                    provider_id="deepseek",
                    priority=ModelPriority.FALLBACK,
                    max_requests=None,
                    enabled=True
                ),
                ModelConfig(
                    name="qwen3.5:2b-Q4_K_M",
                    provider_id="ollama",
                    priority=ModelPriority.EMERGENCY,
                    max_requests=None,
                    enabled=True
                )
            ]
        
        return configs
    
    def _init_models(self):
        """初始化所有模型"""
        self.models: List[ChatModelBase] = []
        
        for config in self.model_configs:
            if not config.enabled:
                continue
            
            try:
                provider = self.provider_manager.get_provider(config.provider_id)
                if provider is None:
                    logger.warning(f"Provider '{config.provider_id}' not found, skipping {config.name}")
                    continue
                
                if provider.is_local:
                    from .local_models import create_local_chat_model
                    model = create_local_chat_model(
                        model_id=config.name,
                        stream=True,
                        generate_kwargs={"max_tokens": None}
                    )
                else:
                    model = provider.get_chat_model_instance(config.name)
                
                # 包装重试逻辑
                retry_config = RetryConfigBase(
                    enabled=True,
                    max_retries=max(LLM_MAX_RETRIES, 1),
                    backoff_base=LLM_BACKOFF_BASE,
                    backoff_cap=LLM_BACKOFF_CAP
                )
                wrapped_model = RetryChatModel(model, retry_config=retry_config)
                
                self.models.append(wrapped_model)
                logger.info(f"SmartLLMClient: 加载模型 {config.name} (优先级：{config.priority.value})")
            except Exception as e:
                logger.warning(f"Failed to load model {config.name}: {e}")
        
        if not self.models:
            raise LLMError("没有可用的模型", code="NO_MODELS")
        
        # 选择最优模型作为当前模型
        self._select_best_model()
    
    def _select_best_model(self):
        """选择最优可用模型"""
        for i, config in enumerate(self.model_configs):
            if not config.enabled:
                continue
            
            # 检查用量是否超过阈值
            if self.usage_monitor.should_switch(config.name):
                logger.info(
                    f"SmartLLMClient: 模型 {config.name} 用量超过阈值 "
                    f"({self.usage_monitor.get_usage(config.name)*100:.1f}%), 跳过"
                )
                continue
            
            self.current_model_index = i
            logger.info(f"SmartLLMClient: 选择模型 {config.name} 作为当前模型")
            return
        
        # 如果所有模型都超过阈值，使用最后一个（通常是本地模型）
        if self.models:
            self.current_model_index = len(self.models) - 1
        logger.warning(f"SmartLLMClient: 所有模型都超过阈值，使用兜底模型")
    
    def _init_concurrent_runner(self):
        """初始化并发执行器"""
        if len(self.models) < 2:
            self.concurrent_runner = None
            return
        
        # 假设最后一个是本地模型，前两个是云端模型
        local_model = self.models[-1]  # 最后一个通常是 Ollama
        cloud_model = self.models[0]   # 第一个通常是云端模型
        
        self.concurrent_runner = ConcurrentRunner(
            local_model=local_model,
            cloud_model=cloud_model,
            timeout=30.0
        )
        logger.info("SmartLLMClient: 并发执行器初始化完成")
    
    def _get_current_model(self) -> ChatModelBase:
        """获取当前模型"""
        if not self.models:
            raise LLMError("没有可用的模型", code="NO_MODELS")
        return self.models[self.current_model_index]
    
    def _get_current_config(self) -> ModelConfig:
        """获取当前模型配置"""
        for config in self.model_configs:
            if config.name == self.models[self.current_model_index].model_name:
                return config
        return self.model_configs[self.current_model_index]
    
    def _switch_to_next_model(self, reason: str = ""):
        """切换到下一个模型"""
        old_model = self._get_current_config().name
        
        # 尝试下一个模型
        for i in range(self.current_model_index + 1, len(self.model_configs)):
            config = self.model_configs[i]
            if not config.enabled:
                continue
            
            # 检查用量
            if self.usage_monitor.should_switch(config.name):
                continue
            
            self.current_model_index = i
            new_model = config.name
            logger.info(f"SmartLLMClient: 切换到模型 {new_model} ({reason})")
            return
        
        # 如果所有模型都不可用，使用最后一个
        if self.models:
            self.current_model_index = len(self.models) - 1
        new_model = self._get_current_config().name
        logger.warning(f"SmartLLMClient: 所有模型都不可用，强制切换到 {new_model} ({reason})")
    
    async def ask(self, prompt: str, system: Optional[str] = None, smart_routing: bool = None, **kwargs) -> str:
        """
        发送问题并获取回答 - 用户主要接口
        
        Args:
            prompt: 用户问题
            system: 系统提示词（可选）
            smart_routing: 是否启用智能路由，None 则使用默认设置
            **kwargs: 传递给模型的额外参数
            
        Returns:
            str: 模型回答
            
        Raises:
            LLMError: 所有模型都失败时抛出
        """
        # 确定是否启用智能路由
        use_smart_routing = smart_routing if smart_routing is not None else self.smart_routing_enabled
        
        # 如果启用智能路由，先进行任务分类
        if use_smart_routing and self.concurrent_runner is not None:
            return await self._ask_with_smart_routing(prompt, system, **kwargs)
        
        # 否则使用原来的逻辑
        return await self._ask_fallback(prompt, system, **kwargs)
    
    async def _ask_with_smart_routing(self, prompt: str, system: Optional[str] = None, **kwargs) -> str:
        """
        使用智能路由处理请求
        
        根据任务复杂度自动选择合适的模型：
        - LOW: 本地模型
        - MEDIUM: 根据策略选择
        - HIGH: 云端模型
        - UNCERTAIN: 双模型并发
        """
        start_time = time.time()
        decision = self.task_classifier.classify(prompt)
        logger.info(
            f"SmartLLMClient: 任务分类 - {decision.complexity.value} "
            f"(置信度: {decision.confidence:.2f}, 类型: {decision.task_type.value})"
        )
        
        actual_model = decision.target_model
        success = False
        error_msg = None
        
        try:
            if decision.complexity == TaskComplexity.LOW:
                logger.info("SmartLLMClient: 简单任务，使用本地模型")
                result = await self._call_local_model(prompt, system, **kwargs)
                actual_model = "local"
            elif decision.complexity == TaskComplexity.HIGH:
                logger.info("SmartLLMClient: 复杂任务，使用云端模型")
                result = await self._call_cloud_model(prompt, system, **kwargs)
                actual_model = "cloud"
            elif decision.complexity == TaskComplexity.UNCERTAIN:
                logger.info("SmartLLMClient: 不确定任务，使用双模型并发")
                result = await self._call_concurrent(prompt, system, **kwargs)
                actual_model = "concurrent"
            else:
                local_usage = self.usage_monitor.get_usage(self._get_local_model_name())
                if local_usage < 0.5:
                    logger.info("SmartLLMClient: 中等任务，本地用量低，使用本地模型")
                    result = await self._call_local_model(prompt, system, **kwargs)
                    actual_model = "local"
                else:
                    logger.info("SmartLLMClient: 中等任务，本地用量高，使用云端模型")
                    result = await self._call_cloud_model(prompt, system, **kwargs)
                    actual_model = "cloud"
            
            success = True
            return result
            
        except Exception as e:
            error_msg = str(e)
            raise
            
        finally:
            latency_ms = (time.time() - start_time) * 1000
            self._record_interaction(
                prompt=prompt,
                complexity=decision.complexity.value,
                task_type=decision.task_type.value,
                selected_model=actual_model,
                target_model=decision.target_model,
                success=success,
                latency_ms=latency_ms,
                error=error_msg,
            )
    
    def _get_local_model_name(self) -> str:
        """获取本地模型名称"""
        if self.model_configs:
            for config in self.model_configs:
                if config.priority == ModelPriority.EMERGENCY:
                    return config.name
        return "qwen3.5:2b-Q4_K_M"
    
    def _record_interaction(
        self,
        prompt: str,
        complexity: str,
        task_type: str,
        selected_model: str,
        target_model: str,
        success: bool,
        latency_ms: float,
        error: Optional[str] = None,
    ):
        """记录交互到路由历史和自适应学习器"""
        try:
            self.routing_history.record_routing(
                prompt=prompt,
                complexity=complexity,
                task_type=task_type,
                selected_model=selected_model,
                target_model=target_model,
                success=success,
                latency_ms=latency_ms,
                error=error,
            )
            
            self.adaptive_learner.record_interaction(
                prompt=prompt,
                response="",
                model_used=selected_model,
                success=success,
                latency_ms=latency_ms,
            )
        except Exception as e:
            logger.warning(f"Failed to record interaction: {e}")
    
    async def _call_local_model(self, prompt: str, system: Optional[str] = None, **kwargs) -> str:
        """调用本地模型"""
        if len(self.models) < 2:
            return await self._call_cloud_model(prompt, system, **kwargs)
        
        # 最后一个通常是本地模型
        local_model = self.models[-1]
        
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        
        try:
            response = await local_model(messages, **kwargs)
            content = await self._extract_content(response)
            self.usage_monitor.record_usage(local_model.model_name)
            return content
        except Exception as e:
            logger.warning(f"本地模型失败: {e}，尝试云端模型")
            return await self._call_cloud_model(prompt, system, **kwargs)
    
    async def _call_cloud_model(self, prompt: str, system: Optional[str] = None, **kwargs) -> str:
        """调用云端模型"""
        # 使用原来的 fallback 逻辑
        return await self._ask_fallback(prompt, system, **kwargs)
    
    async def _call_concurrent(self, prompt: str, system: Optional[str] = None, **kwargs) -> str:
        """双模型并发调用"""
        if self.concurrent_runner is None:
            return await self._call_cloud_model(prompt, system, **kwargs)
        
        result = await self.concurrent_runner.run_concurrent(prompt, system)
        
        if result.success:
            self.usage_monitor.record_usage(result.model_name)
            return result.content
        else:
            # 并发失败，回退到云端模型
            logger.warning("并发执行失败，回退到云端模型")
            return await self._call_cloud_model(prompt, system, **kwargs)
    
    async def _extract_content(self, response) -> str:
        """从响应中提取内容"""
        if hasattr(response, 'output') and hasattr(response.output, 'text'):
            return response.output.text
        elif hasattr(response, 'choices') and response.choices:
            return response.choices[0].message.content
        elif isinstance(response, dict):
            return response.get('content', str(response))
        elif hasattr(response, 'content'):
            content = response.content
            if isinstance(content, str):
                return content
            if isinstance(content, (list, tuple)):
                texts = []
                for block in content:
                    if hasattr(block, 'text'):
                        texts.append(block.text)
                    else:
                        texts.append(str(block))
                return ''.join(texts)
            return str(content)
        elif self._is_async_generator(response):
            parts = []
            async for chunk in response:
                chunk_text = await self._extract_content(chunk)
                if chunk_text:
                    parts.append(chunk_text)
            return ''.join(parts)
        return str(response)

    @staticmethod
    def _is_async_generator(obj) -> bool:
        import types, inspect
        return isinstance(obj, types.AsyncGeneratorType) or (inspect.isasyncgen(obj))
    
    async def _ask_fallback(self, prompt: str, system: Optional[str] = None, **kwargs) -> str:
        """
        原来的 ask 逻辑（保留作为回退）
        """
        max_retries = len(self.models)
        last_error = None
        
        for attempt in range(max_retries):
            try:
                # 获取当前模型
                model = self._get_current_model()
                config = self._get_current_config()
                
                logger.info(f"SmartLLMClient: 尝试使用模型 {config.name} (provider: {config.provider_id})")
                
                # 构建消息
                messages = []
                if system:
                    messages.append({"role": "system", "content": system})
                messages.append({"role": "user", "content": prompt})
                
                # 调用模型
                logger.info(f"SmartLLMClient: 调用模型 {config.name}")
                response = await model(messages, **kwargs)
                logger.info(f"SmartLLMClient: 模型 {config.name} 调用成功")
                
                # 提取响应内容
                content = await self._extract_content(response)
                
                # 记录用量
                self.usage_monitor.record_usage(config.name)
                
                # 检查是否需要切换模型
                if self.usage_monitor.should_switch(config.name):
                    logger.info(
                        f"SmartLLMClient: 模型 {config.name} 用量达到阈值，"
                        f"下次请求将切换到备用模型"
                    )
                
                return content
                
            except Exception as e:
                last_error = e
                error_str = str(e).lower()

                is_rate_limit = (
                    hasattr(e, 'status_code') and getattr(e, 'status_code', None) == 429 or
                    '429' in error_str or
                    'rate limit' in error_str or
                    'request rate' in error_str
                )

                is_context_length_error = (
                    'context window exceeds' in error_str or
                    'context_length_exceeded' in error_str or
                    'context length exceeded' in error_str or
                    'maximum context length' in error_str or
                    'too many tokens' in error_str or
                    'input too long' in error_str or
                    ('exceeds limit' in error_str and 'context' in error_str) or
                    # MiniMax error 2013 variants
                    'request entity too large' in error_str or
                    'entity too large' in error_str or
                    'invalid chat setting' in error_str or
                    ('2013' in error_str and 'invalid params' in error_str)
                )

                is_network_error = False
                try:
                    import openai
                    if isinstance(e, (openai.APITimeoutError, openai.APIConnectionError)):
                        is_network_error = True
                except ImportError:
                    pass
                try:
                    import anthropic
                    if isinstance(e, (anthropic.APITimeoutError, anthropic.APIConnectionError)):
                        is_network_error = True
                except ImportError:
                    pass
                if not is_network_error:
                    is_network_error = (
                        'timeout' in error_str or
                        'connection' in error_str or
                        'network' in error_str
                    )
                
                if is_rate_limit:
                    logger.warning(f"SmartLLMClient: 遇到 429 限流错误，切换模型")
                    self._switch_to_next_model(reason="429 限流")
                elif is_context_length_error:
                    # Context length errors should NOT trigger model switch -
                    # the problem is the input size, not the model.
                    # Re-raise so the caller can handle it (e.g. compact memory).
                    logger.warning(
                        "SmartLLMClient: context length exceeded, "
                        "re-raising for caller to handle: %s",
                        e,
                    )
                    raise
                elif is_network_error:
                    logger.warning(f"SmartLLMClient: 遇到网络错误，切换到本地模型")
                    # 直接切换到最后一个模型（本地兜底）
                    if self.models:
                        self.current_model_index = len(self.models) - 1
                else:
                    logger.warning(f"SmartLLMClient: 模型调用失败：{e}")
                    # 尝试下一个模型
                    self._switch_to_next_model(reason="调用失败")
        
        # 所有模型都失败
        error_msg = f"所有模型都失败。最后错误：{last_error}"
        logger.error(error_msg)
        raise LLMError(error_msg, code="ALL_FAILED")
    
    def get_current_model(self) -> str:
        """获取当前使用的模型名称"""
        config = self._get_current_config()
        return config.name
    
    def get_usage_stats(self) -> Dict[str, Any]:
        """获取用量统计"""
        stats = self.usage_monitor.get_usage_stats()
        stats['current_model'] = self.get_current_model()
        stats['available_models'] = [
            config.name for config in self.model_configs if config.enabled
        ]
        return stats
    
    def force_switch_model(self, model_name: Optional[str] = None):
        """
        手动切换模型
        
        Args:
            model_name: 目标模型名称，None 则切换到下一个
        """
        if model_name is None:
            self._switch_to_next_model(reason="手动切换")
        else:
            for i, config in enumerate(self.model_configs):
                if config.name == model_name and config.enabled:
                    self.current_model_index = i
                    logger.info(f"SmartLLMClient: 手动切换到模型 {model_name}")
                    return
            logger.warning(f"SmartLLMClient: 找不到模型 {model_name}")


# 便捷函数
async def ask(prompt: str, system: Optional[str] = None, **kwargs) -> str:
    """
    便捷函数：使用默认配置创建客户端并发送问题
    
    Args:
        prompt: 用户问题
        system: 系统提示词（可选）
        **kwargs: 传递给模型的额外参数
        
    Returns:
        str: 模型回答
    """
    client = SmartLLMClient()
    return await client.ask(prompt, system=system, **kwargs)


__all__ = [
    "SmartLLMClient",
    "UsageMonitor",
    "LLMError",
    "ModelConfig",
    "ModelPriority",
    "ask",
]
