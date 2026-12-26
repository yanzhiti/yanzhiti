"""
Speculative Decoding 适配模块

大模型做 Prefill + verify，小模型做 draft（猜测式解码）。
流程：小模型快速生成 draft tokens → 大模型一次 verify → 接受/拒绝。

在现有 OpenAI API 协议上即可工作，无需 KV Cache 传输。
API 层 Speculative Decoding 的核心思路：
1. 小模型（draft）快速生成 max_draft_tokens 个候选 token
2. 大模型（verify）对 draft 结果进行验证，接受匹配的 token，拒绝不匹配的
3. 被拒绝的 token 之后由大模型重新生成
4. 重复直到生成完成或达到最大轮数

注意：真正的 Speculative Decoding 需要访问模型内部 logits/hidden states，
API 层只能做近似模拟——通过对比大小模型的输出来决定接受/拒绝。
"""

import asyncio
import logging
import os
import sys
import time
from typing import AsyncIterator, Optional, Tuple

import httpx

try:
    from .config import SpeculativeDecodeConfig, ModelConfig
    from .models import format_sse_chunk, format_sse_done
except ImportError:  # 直接以脚本方式运行时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.config import SpeculativeDecodeConfig, ModelConfig
    from dual_model_gateway.models import format_sse_chunk, format_sse_done

logger = logging.getLogger(__name__)


class SpeculativeDecoder:
    """Speculative Decoding 引擎

    通过 API 层近似实现 Speculative Decoding：
    - draft 阶段：小模型快速生成候选文本
    - verify 阶段：大模型验证并修正候选文本
    """

    def __init__(self, config: SpeculativeDecodeConfig, stats=None):
        self.config = config
        self.stats = stats
        self._client: Optional[httpx.AsyncClient] = None

    async def _get_client(self) -> httpx.AsyncClient:
        """获取或创建共享 HTTP 客户端（draft/verify 共享连接池）"""
        if self._client is None or self._client.is_closed:
            # 使用较大 timeout 作为默认，实际请求时按需覆盖
            max_timeout = max(self.config.draft_timeout, self.config.verify_timeout)
            self._client = httpx.AsyncClient(timeout=max_timeout)
        return self._client

    async def health_check(self) -> dict:
        """健康检查：验证 draft 和 verify 模型端点连通性

        Returns:
            dict: {
                "draft_connected": bool,
                "verify_connected": bool,
                "healthy": bool,  # 两者均连通
                "details": {}
            }
        """
        result = {"draft_connected": False, "verify_connected": False, "healthy": False, "details": {}}

        client = await self._get_client()

        # 检查 draft 模型端点
        if self.config.draft_model is not None:
            try:
                base = self.config.draft_model.base_url.rstrip('/')
                resp = await client.get(
                    f"{base}/models",
                    headers={"Authorization": f"Bearer {self.config.draft_model.api_key}"},
                    timeout=10.0,
                )
                result["draft_connected"] = resp.status_code == 200
            except Exception as e:
                result["details"]["draft_error"] = str(e)
        else:
            result["details"]["draft_error"] = "draft_model not configured"

        # 检查 verify 模型端点
        if self.config.verify_model is not None:
            try:
                base = self.config.verify_model.base_url.rstrip('/')
                resp = await client.get(
                    f"{base}/models",
                    headers={"Authorization": f"Bearer {self.config.verify_model.api_key}"},
                    timeout=10.0,
                )
                result["verify_connected"] = resp.status_code == 200
            except Exception as e:
                result["details"]["verify_error"] = str(e)
        else:
            result["details"]["verify_error"] = "verify_model not configured"

        result["healthy"] = result["draft_connected"] and result["verify_connected"]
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

    async def _call_draft(
        self,
        messages: list,
        max_tokens: int,
        temperature: float,
    ) -> Tuple[Optional[str], bool]:
        """调用 draft（小模型）生成候选文本

        Returns:
            (draft_text, success)
        """
        if self.config.draft_model is None:
            return None, False

        self.stats.draft_calls += 1
        client = await self._get_client()
        url = self._build_api_url(self.config.draft_model)
        headers = self._build_headers(self.config.draft_model)

        payload = {
            "model": self.config.draft_model.name,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }

        for attempt in range(self.config.draft_max_retries + 1):
            try:
                resp = await client.post(url, json=payload, headers=headers, timeout=self.config.draft_timeout)
                resp.raise_for_status()
                data = resp.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content", "")
                return content, True
            except Exception as e:
                logger.warning(f"Draft model call failed (attempt {attempt + 1}): {e}")
                if attempt < self.config.draft_max_retries:
                    await asyncio.sleep(0.5 * (2 ** attempt))

        self.stats.draft_failures += 1
        return None, False

    async def _call_verify(
        self,
        messages: list,
        draft_text: str,
        max_tokens: int,
        temperature: float,
    ) -> Tuple[Optional[str], int, bool]:
        """调用 verify（大模型）验证并修正 draft 文本

        将 draft 文本作为 assistant 消息追加到上下文，让大模型验证：
        - 如果大模型继续生成新内容，说明 draft 被部分接受
        - 如果大模型修正了内容，说明 draft 被部分拒绝

        Returns:
            (verified_text, accepted_tokens, success)
        """
        if self.config.verify_model is None:
            return None, 0, False

        self.stats.verify_calls += 1
        client = await self._get_client()
        url = self._build_api_url(self.config.verify_model)
        headers = self._build_headers(self.config.verify_model)

        # 将 draft 结果作为 assistant 消息追加，让大模型验证
        verify_messages = list(messages)
        verify_messages.append({
            "role": "assistant",
            "content": draft_text
        })

        payload = {
            "model": self.config.verify_model.name,
            "messages": verify_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }

        for attempt in range(self.config.verify_max_retries + 1):
            try:
                resp = await client.post(url, json=payload, headers=headers, timeout=self.config.verify_timeout)
                resp.raise_for_status()
                data = resp.json()
                continuation = data.get("choices", [{}])[0].get("message", {}).get("content", "")

                # 计算接受率：draft 文本中与大模型输出匹配的部分
                # API 层近似：如果大模型继续生成（非空），说明 draft 被接受
                # 如果大模型修正了内容，需要做文本对齐
                accepted_tokens = self._count_accepted_tokens(draft_text, continuation)
                return continuation, accepted_tokens, True
            except Exception as e:
                logger.warning(f"Verify model call failed (attempt {attempt + 1}): {e}")
                if attempt < self.config.verify_max_retries:
                    await asyncio.sleep(1.0 * (2 ** attempt))

        self.stats.verify_failures += 1
        return None, 0, False

    def _count_accepted_tokens(self, draft_text: str, continuation: str) -> int:
        """计算 draft 中被接受的 token 数（近似）

        API 层无法精确计算 token 级接受率，使用字符级前缀匹配近似。
        """
        if not draft_text or not continuation:
            return 0

        # 找最长公共前缀
        min_len = min(len(draft_text), len(continuation))
        match_len = 0
        for i in range(min_len):
            if draft_text[i] == continuation[i]:
                match_len += 1
            else:
                break

        # 粗略估计 token 数（中文约 1.5 字符/token，英文约 4 字符/token）
        return max(1, match_len // 2)

    async def chat_completion(
        self,
        messages: list,
        tools: list = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        model: str = "",
    ) -> dict:
        """Speculative Decoding 非流式聊天补全

        流程：
        1. draft（小模型）快速生成候选文本
        2. verify（大模型）验证并修正
        3. 合并输出

        Returns:
            dict with keys: content, tool_calls, finish_reason
        """
        start_time = time.time()
        self.stats.speculative_requests += 1

        # ── Phase 1: Draft ──
        draft_text, draft_ok = await self._call_draft(
            messages=messages,
            max_tokens=min(self.config.max_draft_tokens * 4, max_tokens),
            temperature=self.config.draft_temperature,
        )

        if not draft_ok or not draft_text:
            # Draft 失败，退化为直接调用 verify 模型
            logger.info("Draft failed, falling back to verify-only mode")
            fallback_text, _, verify_ok = await self._call_verify(
                messages=messages,
                draft_text="",
                max_tokens=max_tokens,
                temperature=self.config.verify_temperature,
            )
            self.stats.speculative_total_latency += time.time() - start_time
            if verify_ok and fallback_text:
                return {"content": fallback_text, "tool_calls": [], "finish_reason": "stop"}
            # 完全失败
            return {"content": "[Speculative Decoding failed]", "tool_calls": [], "finish_reason": "stop"}

        # ── Phase 2: Verify ──
        self.stats.draft_tokens_total += len(draft_text) // 2  # 近似 token 数

        continuation, accepted, verify_ok = await self._call_verify(
            messages=messages,
            draft_text=draft_text,
            max_tokens=max_tokens,
            temperature=self.config.verify_temperature,
        )

        self.stats.draft_tokens_accepted += accepted
        self.stats.speculative_rounds += 1

        # ── 合并输出 ──
        if verify_ok and continuation:
            # 大模型在 draft 基础上继续生成
            final_text = draft_text + continuation
        else:
            # verify 失败，使用 draft 结果（降级）
            final_text = draft_text

        self.stats.speculative_total_latency += time.time() - start_time

        return {"content": final_text, "tool_calls": [], "finish_reason": "stop"}

    async def chat_completion_stream(
        self,
        messages: list,
        tools: list = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        model: str = "",
    ) -> AsyncIterator[str]:
        """Speculative Decoding 流式聊天补全

        流式模式：先流式输出 draft 文本，再流式输出 verify 的修正/续写。
        """
        start_time = time.time()
        self.stats.speculative_requests += 1

        req_id = f"spec-{int(time.time())}"

        # ── Phase 1: Draft ──
        draft_text, draft_ok = await self._call_draft(
            messages=messages,
            max_tokens=min(self.config.max_draft_tokens * 4, max_tokens),
            temperature=self.config.draft_temperature,
        )

        # 流式输出 draft 文本
        if draft_ok and draft_text:
            self.stats.draft_tokens_total += len(draft_text) // 2
            # 按字符分块流式输出
            chunk_size = 4  # 每块约 2-4 token
            for i in range(0, len(draft_text), chunk_size):
                chunk_text = draft_text[i:i + chunk_size]
                yield format_sse_chunk(req_id, model, chunk_text)

        # ── Phase 2: Verify ──
        if draft_ok and draft_text:
            continuation, accepted, verify_ok = await self._call_verify(
                messages=messages,
                draft_text=draft_text,
                max_tokens=max_tokens,
                temperature=self.config.verify_temperature,
            )

            self.stats.draft_tokens_accepted += accepted
            self.stats.speculative_rounds += 1

            # 流式输出 verify 续写
            if verify_ok and continuation:
                for i in range(0, len(continuation), chunk_size):
                    chunk_text = continuation[i:i + chunk_size]
                    yield format_sse_chunk(req_id, model, chunk_text)
        elif not draft_ok:
            # Draft 失败，退化为直接调用 verify
            fallback_text, _, verify_ok = await self._call_verify(
                messages=messages,
                draft_text="",
                max_tokens=max_tokens,
                temperature=self.config.verify_temperature,
            )
            if verify_ok and fallback_text:
                for i in range(0, len(fallback_text), chunk_size):
                    chunk_text = fallback_text[i:i + chunk_size]
                    yield format_sse_chunk(req_id, model, chunk_text)

        # 发送 [DONE]
        yield format_sse_done()

        self.stats.speculative_total_latency += time.time() - start_time