"""
本地模型引擎直连模块

绕过 API 层，直接通过 transformers / vLLM Python SDK / llama-cpp-python
访问模型内部状态（hidden states / KV Cache / logits）。

三种引擎类型：
1. transformers - HuggingFace transformers（最灵活，可访问所有内部状态）
2. vllm - vLLM Python SDK（高性能推理，部分内部状态访问）
3. llamacpp - llama-cpp-python（轻量级，GGUF 格式）

Hidden States 桥接模式：
- direct: 直接传递 hidden states 到下一个模型
- project: 通过线性投影层映射到目标模型维度
- quantize: 量化后传递（节省内存）

依赖（按引擎类型）：
- transformers: pip install transformers torch
- vllm: pip install vllm
- llamacpp: pip install llama-cpp-python
"""

import asyncio
import logging
import os
import sys
import time
from typing import AsyncIterator, Optional, Tuple, Any, List

try:
    from .config import LocalEngineConfig
    from .models import (
        ChatCompletionRequest, ChatCompletionResponse,
        ChatChoice, ChatMessageResponse, Usage,
        format_sse_chunk, format_sse_done
    )
    from .kv_cache_manager import KVCacheManager
except ImportError:  # 直接以脚本方式运行时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.config import LocalEngineConfig
    from dual_model_gateway.models import (
        ChatCompletionRequest, ChatCompletionResponse,
        ChatChoice, ChatMessageResponse, Usage,
        format_sse_chunk, format_sse_done
    )
    from dual_model_gateway.kv_cache_manager import KVCacheManager

logger = logging.getLogger(__name__)


class HiddenStatesBridge:
    """Hidden States 桥接器

    负责在不同模型之间传递 hidden states：
    - direct: 直接传递（要求两个模型维度相同）
    - project: 通过线性投影层映射维度
    - quantize: 量化后传递（节省内存）
    """

    def __init__(self, config: LocalEngineConfig):
        self.config = config
        self._projection_layer = None  # 延迟初始化

    def _init_projection(self, source_dim: int, target_dim: int):
        """初始化投影层（bridge_mode="project" 时使用）"""
        try:
            import torch
            self._projection_layer = torch.nn.Linear(source_dim, target_dim, bias=False)
            logger.info(f"Bridge projection layer initialized: {source_dim} -> {target_dim}")
        except ImportError:
            logger.warning("torch not available, projection bridge disabled")
            self._projection_layer = None

    def transfer(
        self,
        hidden_states: Any,
        source_layer: int = -1
    ) -> Any:
        """传递 hidden states

        Args:
            hidden_states: 源模型的 hidden states 张量
            source_layer: 从哪一层提取（-1 = 最后一层）

        Returns:
            处理后的 hidden states
        """
        if hidden_states is None:
            return None

        # 提取指定层的 hidden states
        if isinstance(hidden_states, (list, tuple)):
            # transformers 返回的是 tuple of tensors (每层一个)
            layer_idx = source_layer if source_layer >= 0 else len(hidden_states) - 1
            extracted = hidden_states[layer_idx]
        else:
            extracted = hidden_states

        # 根据桥接模式处理
        if self.config.bridge_mode == "direct":
            return extracted

        elif self.config.bridge_mode == "project":
            if self._projection_layer is not None:
                try:
                    import torch
                    with torch.no_grad():
                        return self._projection_layer(extracted)
                except Exception as e:
                    logger.warning(f"Bridge projection failed: {e}, falling back to direct")
                    return extracted
            return extracted

        elif self.config.bridge_mode == "quantize":
            return self._quantize(extracted)

        return extracted

    def _quantize(self, tensor: Any) -> Any:
        """量化 hidden states"""
        try:
            import torch
            bits = self.config.bridge_quantize_bits
            if bits == 8:
                return tensor.to(torch.int8).to(torch.float16)
            elif bits == 4:
                # 简单 4-bit 量化
                scale = tensor.abs().max() / 7.0
                return (tensor / scale).round() * scale
            return tensor
        except ImportError:
            return tensor


class TransformersEngine:
    """HuggingFace Transformers 引擎

    最灵活的引擎，可访问所有内部状态：
    - hidden_states
    - attentions
    - KV Cache (past_key_values)
    """

    def __init__(self, config: LocalEngineConfig):
        self.config = config
        self._model = None
        self._tokenizer = None
        self._device = None
        self._bridge = HiddenStatesBridge(config) if config.hidden_states_bridge else None

    def _ensure_loaded(self):
        """延迟加载模型和分词器"""
        if self._model is not None:
            return

        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self._device = torch.device(self.config.device)

            logger.info(f"Loading model from {self.config.model_path} on {self._device}...")

            kwargs = {
                "torch_dtype": getattr(torch, self.config.dtype, torch.float16),
                "device_map": self.config.device,
            }
            if self.config.max_gpu_memory > 0:
                kwargs["max_memory"] = {
                    self.config.device: f"{self.config.max_gpu_memory}GB"
                }

            self._tokenizer = AutoTokenizer.from_pretrained(
                self.config.model_path,
                trust_remote_code=True
            )
            self._model = AutoModelForCausalLM.from_pretrained(
                self.config.model_path,
                trust_remote_code=True,
                **kwargs
            )
            self._model.eval()

            logger.info(f"Model loaded successfully: {self.config.model_path}")

        except ImportError as e:
            raise ImportError(
                f"transformers/torch not installed. "
                f"Run: pip install transformers torch. Error: {e}"
            )
        except Exception as e:
            raise RuntimeError(f"Failed to load model: {e}")

    def generate(
        self,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        return_hidden_states: bool = False
    ) -> Tuple[str, Optional[Any]]:
        """生成文本

        Args:
            prompt: 输入文本
            max_tokens: 最大生成 token 数
            temperature: 采样温度
            return_hidden_states: 是否返回 hidden states

        Returns:
            (generated_text, hidden_states_or_none)
        """
        self._ensure_loaded()

        import torch

        inputs = self._tokenizer(prompt, return_tensors="pt").to(self._device)

        gen_kwargs = {
            "max_new_tokens": max_tokens,
            "temperature": temperature if temperature > 0 else 1.0,
            "do_sample": temperature > 0,
            "output_hidden_states": return_hidden_states,
        }

        if return_hidden_states:
            gen_kwargs["output_hidden_states"] = True

        with torch.no_grad():
            outputs = self._model.generate(**inputs, **gen_kwargs)

        # 解码生成文本
        generated_ids = outputs[0][inputs["input_ids"].shape[1]:]
        generated_text = self._tokenizer.decode(generated_ids, skip_special_tokens=True)

        # 提取 hidden states
        hidden_states = None
        if return_hidden_states and hasattr(outputs, "hidden_states"):
            hidden_states = outputs.hidden_states

        return generated_text, hidden_states

    def generate_stream(
        self,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        chunk_size: int = 4
    ):
        """流式生成文本（迭代器）

        注意：transformers 原生不支持真正的流式生成，
        这里使用 TextIteratorStreamer 实现近似流式。
        """
        self._ensure_loaded()

        try:
            import torch
            from transformers import TextIteratorStreamer
            from threading import Thread

            inputs = self._tokenizer(prompt, return_tensors="pt").to(self._device)
            streamer = TextIteratorStreamer(
                self._tokenizer,
                skip_prompt=True,
                skip_special_tokens=True
            )

            gen_kwargs = {
                **inputs,
                "max_new_tokens": max_tokens,
                "temperature": temperature if temperature > 0 else 1.0,
                "do_sample": temperature > 0,
                "streamer": streamer,
            }

            # 在后台线程中运行生成
            thread = Thread(target=self._model.generate, kwargs=gen_kwargs)
            thread.start()

            for text in streamer:
                yield text

            thread.join()

        except ImportError:
            # TextIteratorStreamer 不可用，退化为非流式
            text, _ = self.generate(prompt, max_tokens, temperature)
            for i in range(0, len(text), chunk_size):
                yield text[i:i + chunk_size]

    @property
    def is_loaded(self) -> bool:
        """模型是否已加载"""
        return self._model is not None


class LlamaCppEngine:
    """llama-cpp-python 引擎

    轻量级引擎，支持 GGUF 格式模型。
    集成 KVCacheManager，支持多轮对话 KV 缓存持久化与复用。
    """

    def __init__(self, config: LocalEngineConfig, kv_cache_manager: Optional[KVCacheManager] = None):
        self.config = config
        self._llm = None
        self._kv_cache_manager = kv_cache_manager

    def _ensure_loaded(self):
        """延迟加载模型"""
        if self._llm is not None:
            return

        try:
            from llama_cpp import Llama

            logger.info(f"Loading GGUF model from {self.config.model_path}...")

            kwargs = {
                "model_path": self.config.model_path,
                "n_ctx": self.config.max_seq_length,
                "verbose": False,
            }

            if self.config.device in ("cuda", "vulkan"):
                kwargs["n_gpu_layers"] = -1  # 全部加载到 GPU

            self._llm = Llama(**kwargs)
            logger.info(f"GGUF model loaded successfully")

        except ImportError as e:
            raise ImportError(
                f"llama-cpp-python not installed. "
                f"Run: pip install llama-cpp-python. Error: {e}"
            )
        except Exception as e:
            raise RuntimeError(f"Failed to load GGUF model: {e}")

    def generate(
        self,
        prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.7
    ) -> str:
        """生成文本（底层文本补全接口）"""
        self._ensure_loaded()

        output = self._llm(
            prompt,
            max_tokens=max_tokens,
            temperature=temperature,
        )

        return output["choices"][0]["text"]

    def chat_generate(
        self,
        messages: list,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        session_id: Optional[str] = None,
    ) -> dict:
        """使用 create_chat_completion 生成（支持 reasoning_content）

        支持 KV 缓存复用：当提供 session_id 时，尝试从 KVCacheManager
        恢复之前的 KV 缓存，避免多轮对话重复计算。

        Args:
            messages: 消息列表
            max_tokens: 最大生成token数
            temperature: 采样温度
            session_id: 可选会话ID，用于KV缓存复用

        Returns:
            {"content": str, "reasoning_content": str|None, "finish_reason": str,
             "kv_cache_hit": bool}
        """
        self._ensure_loaded()

        # 尝试恢复 KV 缓存（FlashAccel灵感：多轮对话100%命中率）
        kv_cache_hit = False
        if session_id and self._kv_cache_manager:
            cached = self._kv_cache_manager.load(session_id)
            if cached is not None:
                try:
                    kv_data = cached.data
                    self._llm.llama_set_kv_cache(
                        kv_data, 0  # 从位置0开始恢复
                    )
                    kv_cache_hit = True
                    logger.debug(
                        "KV cache restored: session=%s, tokens=%d, size=%d bytes",
                        session_id, cached.token_count, cached.size_bytes,
                    )
                except Exception as e:
                    logger.debug("KV cache restore failed for session %s: %s", session_id, e)

        output = self._llm.create_chat_completion(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )

        choice = output["choices"][0]
        msg = choice.get("message", {})
        content = msg.get("content", "") or ""
        reasoning_content = msg.get("reasoning_content", None)
        finish_reason = choice.get("finish_reason", "stop")

        # 思考模型 fallback：content为空时使用reasoning_content
        if not content and reasoning_content:
            content = reasoning_content

        # 保存 KV 缓存（追加写语义：FlashAccel去FTL思路）
        if session_id and self._kv_cache_manager:
            try:
                kv_data = self._llm.llama_get_kv_cache()
                # 估算 token 数（从 usage 获取更准确）
                prompt_tokens = output.get("usage", {}).get("prompt_tokens", 0)
                total_tokens = output.get("usage", {}).get("total_tokens", prompt_tokens)
                self._kv_cache_manager.save(
                    session_id=session_id,
                    model_name=self.config.model_path,
                    token_count=total_tokens,
                    data=kv_data,
                )
                logger.debug(
                    "KV cache saved: session=%s, tokens=%d, size=%d bytes",
                    session_id, total_tokens, len(kv_data),
                )
            except Exception as e:
                logger.debug("KV cache save failed for session %s: %s", session_id, e)

        result = {
            "content": content,
            "reasoning_content": reasoning_content,
            "finish_reason": finish_reason,
        }
        if session_id:
            result["kv_cache_hit"] = kv_cache_hit
        return result

    @property
    def is_loaded(self) -> bool:
        """模型是否已加载"""
        return self._llm is not None


class LocalEngine:
    """本地引擎统一接口

    根据配置选择引擎类型，提供统一的生成接口。
    集成 KVCacheManager，支持多轮对话 KV 缓存持久化。
    """

    def __init__(self, config: LocalEngineConfig, stats=None):
        self.config = config
        self.stats = stats
        self._engine = None
        self._bridge = HiddenStatesBridge(config) if config.hidden_states_bridge else None
        self._initialized = False

        # KV缓存管理器（FlashAccel灵感：多轮对话KV缓存持久化）
        kv_cache_dir = getattr(config, 'kv_cache_dir', None)
        if kv_cache_dir:
            max_kv_bytes = getattr(config, 'kv_cache_max_bytes', 256 * 1024 * 1024)
            kv_ttl = getattr(config, 'kv_cache_ttl_seconds', 3600.0)
            self._kv_cache_manager = KVCacheManager(
                storage_dir=kv_cache_dir,
                max_capacity_bytes=max_kv_bytes,
                ttl_seconds=kv_ttl,
            )
            logger.info(
                "KV cache manager initialized: dir=%s, max=%dMB, ttl=%ds",
                kv_cache_dir, max_kv_bytes // (1024 * 1024), int(kv_ttl),
            )
        else:
            self._kv_cache_manager = None

    def _ensure_engine(self):
        """延迟初始化引擎"""
        if self._initialized:
            return

        if self.config.engine_type == "transformers":
            self._engine = TransformersEngine(self.config)
        elif self.config.engine_type == "llamacpp":
            self._engine = LlamaCppEngine(self.config, kv_cache_manager=self._kv_cache_manager)
        elif self.config.engine_type == "vllm":
            # vLLM 引擎需要特殊处理
            logger.warning("vLLM engine type not yet implemented, falling back to transformers")
            self._engine = TransformersEngine(self.config)
        else:
            raise ValueError(f"Unknown engine type: {self.config.engine_type}")

        self._initialized = True

    def is_available(self) -> bool:
        """检查本地引擎是否可用（模型路径已配置且依赖已安装）"""
        if not self.config.model_path:
            return False

        if self.config.engine_type == "transformers":
            try:
                import torch  # noqa: F401
                import transformers  # noqa: F401
                return True
            except ImportError:
                return False
        elif self.config.engine_type == "llamacpp":
            try:
                import llama_cpp  # noqa: F401
                return True
            except ImportError:
                return False
        elif self.config.engine_type == "vllm":
            try:
                import vllm  # noqa: F401
                return True
            except ImportError:
                return False
        return False

    async def health_check(self) -> dict:
        """健康检查：验证本地引擎模型文件和 GPU 可用性

        Returns:
            dict: {
                "model_loaded": bool,     # 模型文件路径存在
                "gpu_available": bool,    # GPU 可用（cuda/vulkan 设备）
                "healthy": bool,          # model_loaded + 依赖已安装
                "details": {}
            }
        """
        import os
        result = {"model_loaded": False, "gpu_available": False, "healthy": False, "details": {}}

        # 检查模型路径
        if self.config.model_path:
            result["model_loaded"] = os.path.exists(self.config.model_path)
            result["details"]["model_path"] = self.config.model_path
            result["details"]["engine_type"] = self.config.engine_type
        else:
            result["details"]["model_path"] = "not configured"

        # 检查 GPU 可用性
        device = self.config.device
        try:
            if device == "cuda":
                import torch
                result["gpu_available"] = torch.cuda.is_available()
                if result["gpu_available"]:
                    result["details"]["gpu_name"] = torch.cuda.get_device_name(0)
                    result["details"]["gpu_memory_gb"] = round(
                        torch.cuda.get_device_properties(0).total_mem / 1e9, 1
                    )
            elif device == "vulkan":
                # llama-cpp-python Vulkan 后端：检查 llama_cpp 是否可用
                try:
                    import llama_cpp
                    result["gpu_available"] = True
                    result["details"]["vulkan_backend"] = "llama_cpp"
                except ImportError:
                    result["gpu_available"] = False
                    result["details"]["vulkan_error"] = "llama_cpp not available"
            elif device == "cpu":
                result["gpu_available"] = True  # CPU 模式无需 GPU
                result["details"]["device"] = "cpu"
            elif device == "mps":
                import torch
                result["gpu_available"] = torch.backends.mps.is_available()
                result["details"]["device"] = "mps"
            else:
                result["gpu_available"] = False
                result["details"]["device_error"] = f"unknown device: {device}"
        except ImportError:
            result["gpu_available"] = False
            result["details"]["gpu_error"] = f"dependencies not installed for device={device}"

        # 检查依赖
        deps_ok = self.is_available()
        result["healthy"] = result["model_loaded"] and deps_ok
        result["details"]["dependencies_ok"] = deps_ok

        return result

    async def chat_completion(
        self,
        request: ChatCompletionRequest,
        stats: 'Statistics'
    ) -> ChatCompletionResponse:
        """本地引擎非流式聊天补全"""
        start_time = time.time()
        stats.local_requests += 1

        self._ensure_engine()

        # 构造 prompt
        messages = request.messages
        prompt_parts = []
        for msg in messages:
            role = msg.role
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            prompt_parts.append(f"{role}: {content}")
        prompt = "\n".join(prompt_parts) + "\nassistant:"

        max_tokens = request.max_tokens or 4096
        temperature = request.temperature or 0.7
        return_hidden = self.config.hidden_states_bridge

        try:
            if isinstance(self._engine, TransformersEngine):
                text, hidden_states = self._engine.generate(
                    prompt=prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    return_hidden_states=return_hidden
                )

                # 桥接 hidden states
                if hidden_states is not None and self._bridge is not None:
                    bridged = self._bridge.transfer(
                        hidden_states,
                        source_layer=self.config.bridge_layer_index
                    )
                    stats.bridge_transfers += 1
                    # 桥接后的 hidden_states 可供下一个模型使用
                    # （当前为预留接口，实际跨模型传递需在 gateway 层协调）

            elif isinstance(self._engine, LlamaCppEngine):
                # 使用 chat_generate 获取 reasoning_content fallback
                chat_messages = []
                for msg in messages:
                    chat_messages.append({
                        "role": msg.role,
                        "content": msg.content if isinstance(msg.content, str) else str(msg.content)
                    })
                result = self._engine.chat_generate(
                    messages=chat_messages,
                    max_tokens=max_tokens,
                    temperature=temperature
                )
                text = result["content"]
            else:
                text = "[Local engine not available]"

            stats.local_inferences += 1
            stats.local_total_latency += time.time() - start_time

            return ChatCompletionResponse(
                id=f"local-{int(time.time())}",
                model=request.model,
                choices=[ChatChoice(
                    message=ChatMessageResponse(content=text.strip()),
                    finish_reason="stop"
                )],
                usage=Usage(
                    prompt_tokens=0,
                    completion_tokens=len(text) // 2,
                    total_tokens=len(text) // 2
                )
            )

        except Exception as e:
            logger.error(f"Local engine inference failed: {e}")
            stats.local_failures += 1
            stats.local_total_latency += time.time() - start_time

            return ChatCompletionResponse(
                id=f"local-err-{int(time.time())}",
                model=request.model,
                choices=[ChatChoice(
                    message=ChatMessageResponse(content=f"[Local engine error: {str(e)}]"),
                    finish_reason="stop"
                )],
                usage=Usage()
            )

    async def chat_completion_stream(
        self,
        request: ChatCompletionRequest,
        stats: 'Statistics'
    ) -> AsyncIterator[str]:
        """本地引擎流式聊天补全"""
        start_time = time.time()
        stats.local_requests += 1

        self._ensure_engine()

        # 构造 prompt
        messages = request.messages
        prompt_parts = []
        for msg in messages:
            role = msg.role
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            prompt_parts.append(f"{role}: {content}")
        prompt = "\n".join(prompt_parts) + "\nassistant:"

        max_tokens = request.max_tokens or 4096
        temperature = request.temperature or 0.7
        req_id = f"local-{int(time.time())}"

        try:
            if isinstance(self._engine, TransformersEngine):
                for chunk_text in self._engine.generate_stream(
                    prompt=prompt,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    chunk_size=4
                ):
                    yield format_sse_chunk(req_id, request.model, chunk_text)

            elif isinstance(self._engine, LlamaCppEngine):
                # llama-cpp-python 不支持真正的流式，退化为非流式后分块
                # 使用 chat_generate 获取 reasoning_content fallback
                chat_messages = []
                for msg in messages:
                    chat_messages.append({
                        "role": msg.role,
                        "content": msg.content if isinstance(msg.content, str) else str(msg.content)
                    })
                result = self._engine.chat_generate(
                    messages=chat_messages,
                    max_tokens=max_tokens,
                    temperature=temperature
                )
                text = result["content"]
                chunk_size = 4
                for i in range(0, len(text), chunk_size):
                    chunk_text = text[i:i + chunk_size]
                    yield format_sse_chunk(req_id, request.model, chunk_text)

            stats.local_inferences += 1

        except Exception as e:
            logger.error(f"Local engine stream failed: {e}")
            stats.local_failures += 1
            yield format_sse_chunk(req_id, request.model, f"[Error: {str(e)}]")

        yield format_sse_done()
        stats.local_total_latency += time.time() - start_time

    def chat_generate(
        self,
        messages: list,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        session_id: Optional[str] = None,
    ) -> dict:
        """统一聊天生成接口（支持 reasoning_content fallback）

        Args:
            messages: 消息列表 [{"role": "user", "content": "..."}]
            max_tokens: 最大生成token数
            temperature: 温度
            session_id: 可选会话ID，用于KV缓存复用

        Returns:
            {"content": str, "reasoning_content": str|None, "finish_reason": str,
             "kv_cache_hit": bool}
        """
        self._ensure_engine()

        if isinstance(self._engine, LlamaCppEngine):
            return self._engine.chat_generate(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature,
                session_id=session_id,
            )
        elif isinstance(self._engine, TransformersEngine):
            # TransformersEngine 使用 generate（文本补全），需构造 prompt
            prompt_parts = []
            for msg in messages:
                role = msg.get("role", "user") if isinstance(msg, dict) else msg.role
                content = msg.get("content", "") if isinstance(msg, dict) else (msg.content if isinstance(msg.content, str) else str(msg.content))
                prompt_parts.append(f"{role}: {content}")
            prompt = "\n".join(prompt_parts) + "\nassistant:"
            text = self._engine.generate(
                prompt=prompt,
                max_tokens=max_tokens,
                temperature=temperature
            )
            return {
                "content": text.strip() if text else "",
                "reasoning_content": None,
                "finish_reason": "stop"
            }
        else:
            return {
                "content": "[Local engine not available]",
                "reasoning_content": None,
                "finish_reason": "stop"
            }

    def chat_generate_stream(
        self,
        messages: list,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        chunk_size: int = 4
    ):
        """统一聊天流式生成接口

        LlamaCppEngine 不支持真正流式，退化为非流式后分块输出。
        TransformersEngine 使用 TextIteratorStreamer 实现真正流式。

        Yields:
            str: 每次产出的文本片段
        """
        self._ensure_engine()

        if isinstance(self._engine, TransformersEngine):
            # 构造 prompt
            prompt_parts = []
            for msg in messages:
                role = msg.get("role", "user") if isinstance(msg, dict) else msg.role
                content = msg.get("content", "") if isinstance(msg, dict) else (msg.content if isinstance(msg.content, str) else str(msg.content))
                prompt_parts.append(f"{role}: {content}")
            prompt = "\n".join(prompt_parts) + "\nassistant:"
            yield from self._engine.generate_stream(
                prompt=prompt,
                max_tokens=max_tokens,
                temperature=temperature,
                chunk_size=chunk_size
            )
        elif isinstance(self._engine, LlamaCppEngine):
            # llama-cpp-python 不支持真正流式，退化为非流式后分块
            result = self._engine.chat_generate(
                messages=messages,
                max_tokens=max_tokens,
                temperature=temperature
            )
            text = result["content"]
            for i in range(0, len(text), chunk_size):
                yield text[i:i + chunk_size]
        else:
            yield "[Local engine not available]"

    async def close(self):
        """清理资源"""
        # 持久化 KV 缓存到磁盘
        if self._kv_cache_manager:
            try:
                self._kv_cache_manager.flush()
                logger.info("KV cache flushed to disk on close")
            except Exception as e:
                logger.warning("Failed to flush KV cache on close: %s", e)

        if self._engine and isinstance(self._engine, TransformersEngine):
            try:
                import torch
                if self._engine._model is not None:
                    del self._engine._model
                    del self._engine._tokenizer
                    if torch.cuda.is_available():
                        torch.cuda.empty_cache()
            except Exception:
                pass

    @property
    def kv_cache_stats(self) -> Optional[dict]:
        """KV缓存统计信息

        Returns:
            dict with keys: total_entries, storage_bytes, max_capacity_bytes,
                            hits, misses, hit_rate, evictions
            或 None（KV缓存未启用时）
        """
        if self._kv_cache_manager:
            return self._kv_cache_manager.get_stats()
        return None

    def evict_kv_cache_expired(self) -> int:
        """主动驱逐过期KV缓存条目

        Returns:
            驱逐的条目数（KV缓存未启用时返回0）
        """
        if self._kv_cache_manager:
            return self._kv_cache_manager.evict_expired()
        return 0