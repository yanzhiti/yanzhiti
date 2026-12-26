"""
Prefill-Decode 分离模式模块（Mostik 架构概念映射）

大模型做 Prefill（处理 prompt，生成 KV Cache），小模型做 Decode（自回归生成）。
需要 KV Cache 跨节点传输能力。

三种 KV Cache 传输模式：
1. api - 通过 API 层传递（兼容性最好，但效率低）
   将大模型的 prefill 输出作为上下文传给小模型
2. vllm - vLLM 内部 KV Transfer（需 vLLM 0.7+ + kv-transfer-config）
   使用 vLLM 的 KVTransferConfig 进行跨实例 KV Cache 传输
3. nixl/mooncake - 需要专用硬件/部署（RDMA/Mooncake Transfer Engine）
   直接内存级 KV Cache 传输，延迟最低

当前实现重点：
- api 模式：完全可用，通过 OpenAI API 协议传递上下文
- vllm 模式：提供配置接口，实际 KV Transfer 需 vLLM 部署环境
- nixl/mooncake 模式：预留接口，需专用部署
"""

import asyncio
import json
import logging
import os
import sys
import time
from typing import AsyncIterator, Optional, Tuple

import httpx

try:
    from .config import PrefillDecodeConfig, ModelConfig
    from .models import format_sse_chunk, format_sse_done
except ImportError:  # 直接以脚本方式运行时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.config import PrefillDecodeConfig, ModelConfig
    from dual_model_gateway.models import format_sse_chunk, format_sse_done

logger = logging.getLogger(__name__)


class PrefillDecodeEngine:
    """Prefill-Decode 分离引擎

    大模型 Prefill → KV Cache 传输 → 小模型 Decode
    """

    def __init__(self, config: PrefillDecodeConfig, stats=None):
        self.config = config
        self.stats = stats
        self._client: Optional[httpx.AsyncClient] = None
        # vLLM KV Transfer 状态
        self._kv_session_id: Optional[str] = None

    async def _get_client(self) -> httpx.AsyncClient:
        """获取或创建共享 HTTP 客户端（prefill/decode 共享连接池）"""
        if self._client is None or self._client.is_closed:
            max_timeout = max(self.config.prefill_timeout, self.config.decode_timeout)
            self._client = httpx.AsyncClient(timeout=max_timeout)
        return self._client

    async def health_check(self) -> dict:
        """健康检查：验证 prefill 和 decode 模型端点连通性

        Returns:
            dict: {
                "prefill_connected": bool,
                "decode_connected": bool,
                "healthy": bool,  # 两者均连通
                "details": {}
            }
        """
        result = {"prefill_connected": False, "decode_connected": False, "healthy": False, "details": {}}

        client = await self._get_client()

        # 检查 prefill 模型端点
        if self.config.prefill_model is not None:
            try:
                base = self.config.prefill_model.base_url.rstrip('/')
                resp = await client.get(
                    f"{base}/models",
                    headers={"Authorization": f"Bearer {self.config.prefill_model.api_key}"},
                    timeout=10.0,
                )
                result["prefill_connected"] = resp.status_code == 200
            except Exception as e:
                result["details"]["prefill_error"] = str(e)
        else:
            result["details"]["prefill_error"] = "prefill_model not configured"

        # 检查 decode 模型端点
        if self.config.decode_model is not None:
            try:
                base = self.config.decode_model.base_url.rstrip('/')
                resp = await client.get(
                    f"{base}/models",
                    headers={"Authorization": f"Bearer {self.config.decode_model.api_key}"},
                    timeout=10.0,
                )
                result["decode_connected"] = resp.status_code == 200
            except Exception as e:
                result["details"]["decode_error"] = str(e)
        else:
            result["details"]["decode_error"] = "decode_model not configured"

        result["healthy"] = result["prefill_connected"] and result["decode_connected"]
        return result

    async def close(self):
        """关闭客户端连接"""
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    def _build_api_url(self, model_config: ModelConfig) -> str:
        """构建 API URL"""
        base = model_config.base_url.rstrip('/')
        return f"{base}/chat/completions"

    def _build_headers(self, model_config: ModelConfig) -> dict:
        """构建请求头"""
        return {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {model_config.api_key}"
        }

    async def _prefill_api(
        self,
        messages: list,
        max_tokens: int,
    ) -> Tuple[Optional[str], bool]:
        """API 模式 Prefill：大模型处理 prompt，返回摘要/关键信息

        在 API 模式下，Prefill 阶段大模型生成一个"上下文摘要"，
        该摘要作为小模型 Decode 的前缀上下文传递。

        Returns:
            (prefill_context, success)
        """
        if self.config.prefill_model is None:
            return None, False

        self.stats.prefill_calls += 1
        client = await self._get_client()
        url = self._build_api_url(self.config.prefill_model)
        headers = self._build_headers(self.config.prefill_model)

        # Prefill 阶段：大模型处理 prompt，生成上下文摘要
        # 使用较低的 max_tokens 和 temperature，专注于理解而非生成
        prefill_messages = list(messages)
        # 添加指令：让大模型生成上下文摘要，而非完整回答
        prefill_messages.append({
            "role": "system",
            "content": (
                "You are a prefill processor. Analyze the conversation context "
                "and produce a concise context summary that captures key information, "
                "entities, and reasoning steps. This summary will be used by a "
                "smaller model for generation. Be thorough but concise."
            )
        })

        payload = {
            "model": self.config.prefill_model.name,
            "messages": prefill_messages,
            "max_tokens": min(max_tokens, 1024),  # Prefill 不需要太长
            "temperature": 0.3,  # 低温度，更确定性的摘要
            "stream": False,
        }

        for attempt in range(self.config.prefill_max_retries + 1):
            try:
                resp = await client.post(url, json=payload, headers=headers, timeout=self.config.decode_timeout)
                resp.raise_for_status()
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                return content, True
            except Exception as e:
                logger.warning(f"Prefill call failed (attempt {attempt + 1}): {e}")
                if attempt < self.config.prefill_max_retries:
                    await asyncio.sleep(1.0 * (2 ** attempt))

        self.stats.prefill_failures += 1
        return None, False

    async def _decode_api(
        self,
        messages: list,
        prefill_context: str,
        max_tokens: int,
        temperature: float,
    ) -> Tuple[Optional[str], bool]:
        """API 模式 Decode：小模型基于 prefill 上下文生成最终回答

        将大模型的 prefill 摘要作为系统消息注入，让小模型基于丰富上下文生成。

        Returns:
            (decode_text, success)
        """
        if self.config.decode_model is None:
            return None, False

        self.stats.decode_calls += 1
        client = await self._get_client()
        url = self._build_api_url(self.config.decode_model)
        headers = self._build_headers(self.config.decode_model)

        # 将 prefill 上下文注入到消息中
        decode_messages = [
            {
                "role": "system",
                "content": (
                    f"[Prefill Context from Large Model]\n{prefill_context}\n\n"
                    "Based on the above context analysis, provide a comprehensive "
                    "and accurate response to the user's query."
                )
            }
        ]
        # 只保留 user 和 assistant 消息（去掉原始 system）
        for msg in messages:
            if msg.get("role") in ("user", "assistant"):
                decode_messages.append(msg)

        payload = {
            "model": self.config.decode_model.name,
            "messages": decode_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }

        for attempt in range(self.config.decode_max_retries + 1):
            try:
                resp = await client.post(url, json=payload, headers=headers, timeout=self.config.decode_timeout)
                resp.raise_for_status()
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                return content, True
            except Exception as e:
                logger.warning(f"Decode call failed (attempt {attempt + 1}): {e}")
                if attempt < self.config.decode_max_retries:
                    await asyncio.sleep(0.5 * (2 ** attempt))

        self.stats.decode_failures += 1
        return None, False

    async def _prefill_vllm(
        self,
        messages: list,
        max_tokens: int,
    ) -> Tuple[Optional[str], bool]:
        """vLLM 模式 Prefill：通过 vLLM KV Transfer Config 传输 KV Cache

        需要两个 vLLM 实例：
        - Prefill 实例：kv_role="kv_producer"
        - Decode 实例：kv_role="kv_consumer"

        当前为预留接口，需要 vLLM 0.7+ 部署环境。
        """
        if self.config.prefill_model is None:
            return None, False

        self.stats.prefill_calls += 1
        self.stats.kv_transfers += 1

        # vLLM KV Transfer 模式下的 Prefill
        # 实际实现需要 vLLM 内部 API，这里通过标准 API 调用 + KV Transfer 标记
        client = await self._get_client()
        url = self._build_api_url(self.config.prefill_model)
        headers = self._build_headers(self.config.prefill_model)

        # 在 vLLM 模式下，通过额外参数触发 KV Transfer
        payload = {
            "model": self.config.prefill_model.name,
            "messages": messages,
            "max_tokens": 1,  # Prefill 只处理 prompt，不生成
            "temperature": 0.0,
            "stream": False,
            # vLLM 特有参数（如果后端是 vLLM）
            "kv_transfer_params": {
                "role": self.config.vllm_kv_role or "kv_producer",
                "connector": self.config.vllm_kv_connector,
                "buffer_size_gb": self.config.vllm_kv_buffer_size,
            }
        }

        try:
            resp = await client.post(url, json=payload, headers=headers, timeout=self.config.prefill_timeout)
            resp.raise_for_status()
            data = resp.json()
            # KV Transfer 成功，返回 session 信息
            self._kv_session_id = data.get("kv_session_id", f"kv-{int(time.time())}")
            return self._kv_session_id, True
        except Exception as e:
            logger.warning(f"vLLM Prefill KV Transfer failed: {e}")
            self.stats.kv_transfer_failures += 1
            self.stats.prefill_failures += 1
            return None, False

    async def chat_completion(
        self,
        messages: list,
        tools: list = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        model: str = "",
    ) -> dict:
        """Prefill-Decode 分离模式非流式聊天补全

        Returns:
            dict with keys: content, tool_calls, finish_reason
        """
        start_time = time.time()
        self.stats.pd_requests += 1

        # ── Phase 1: Prefill ──
        if self.config.kv_transfer_mode == "vllm":
            prefill_result, prefill_ok = await self._prefill_vllm(
                messages=messages, max_tokens=max_tokens,
            )
        else:
            # api 模式（默认）
            prefill_result, prefill_ok = await self._prefill_api(
                messages=messages, max_tokens=max_tokens,
            )

        if not prefill_ok or not prefill_result:
            # Prefill 失败，退化为直接调用 decode 模型（无上下文增强）
            logger.warning("Prefill failed, falling back to decode-only mode")
            decode_text, decode_ok = await self._decode_api(
                messages=messages,
                prefill_context="",
                max_tokens=max_tokens,
                temperature=temperature,
            )
            self.stats.pd_total_latency += time.time() - start_time
            if decode_ok and decode_text:
                return {"content": decode_text, "tool_calls": [], "finish_reason": "stop"}
            # 完全失败
            return {"content": "[Prefill-Decode failed]", "tool_calls": [], "finish_reason": "stop"}

        # ── Phase 2: Decode ──
        if self.config.kv_transfer_mode == "vllm":
            # vLLM 模式：decode 实例通过 KV Transfer 接收 KV Cache
            # 当前为预留接口
            decode_text, decode_ok = await self._decode_api(
                messages=messages,
                prefill_context=f"[KV Session: {prefill_result}]",
                max_tokens=max_tokens,
                temperature=temperature,
            )
        else:
            # api 模式：将 prefill 摘要传给 decode 模型
            decode_text, decode_ok = await self._decode_api(
                messages=messages,
                prefill_context=prefill_result,
                max_tokens=max_tokens,
                temperature=temperature,
            )

        self.stats.pd_total_latency += time.time() - start_time

        if decode_ok and decode_text:
            return {"content": decode_text, "tool_calls": [], "finish_reason": "stop"}

        # Decode 失败，返回 prefill 结果作为降级
        fallback_content = (
            prefill_result if self.config.kv_transfer_mode == "api"
            else "[Prefill succeeded but Decode failed]"
        )
        return {"content": fallback_content, "tool_calls": [], "finish_reason": "stop"}

    async def chat_completion_stream(
        self,
        messages: list,
        tools: list = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        model: str = "",
    ) -> AsyncIterator[str]:
        """Prefill-Decode 分离模式流式聊天补全

        流式模式：先执行 prefill（非流式），再流式输出 decode 结果。
        """
        start_time = time.time()
        self.stats.pd_requests += 1

        req_id = f"pd-{int(time.time())}"

        # ── Phase 1: Prefill（非流式） ──
        if self.config.kv_transfer_mode == "vllm":
            prefill_result, prefill_ok = await self._prefill_vllm(
                messages=messages, max_tokens=max_tokens,
            )
        else:
            prefill_result, prefill_ok = await self._prefill_api(
                messages=messages, max_tokens=max_tokens,
            )

        # ── Phase 2: Decode（流式） ──
        if prefill_ok and prefill_result:
            # 使用 prefill 上下文进行 decode
            decode_text, decode_ok = await self._decode_api(
                messages=messages,
                prefill_context=prefill_result,
                max_tokens=max_tokens,
                temperature=temperature,
            )

            if decode_ok and decode_text:
                # 流式输出 decode 结果
                chunk_size = 4
                for i in range(0, len(decode_text), chunk_size):
                    chunk_text = decode_text[i:i + chunk_size]
                    yield format_sse_chunk(req_id, model, chunk_text)
            else:
                # Decode 失败，流式输出 prefill 结果
                if self.config.kv_transfer_mode == "api" and prefill_result:
                    chunk_size = 4
                    for i in range(0, len(prefill_result), chunk_size):
                        chunk_text = prefill_result[i:i + chunk_size]
                        yield format_sse_chunk(req_id, model, chunk_text)
        else:
            # Prefill 失败，退化
            decode_text, decode_ok = await self._decode_api(
                messages=messages,
                prefill_context="",
                max_tokens=max_tokens,
                temperature=temperature,
            )
            if decode_ok and decode_text:
                chunk_size = 4
                for i in range(0, len(decode_text), chunk_size):
                    chunk_text = decode_text[i:i + chunk_size]
                    yield format_sse_chunk(req_id, model, chunk_text)

        yield format_sse_done()
        self.stats.pd_total_latency += time.time() - start_time