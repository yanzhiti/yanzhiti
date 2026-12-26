# -*- coding: utf-8 -*-
"""模型能力探针（ModelCapabilityProbe）— 运行时探测 LLM 能力画像。

在 RSI 启动时运行一组轻量级探针，生成当前模型的"能力画像"，
驱动 RSI 反思链路动态适配策略（prompt 模板、grammar 约束、解析策略等）。

设计原则：
  - 不依赖模型名称判断（if model == "xxx"），纯运行时探测
  - 探针轻量，总耗时 < 30s，不拖慢 RSI 启动
  - 结果缓存，同一模型不重复探测
  - 探测失败时安全降级到 conservative 配置
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

logger = logging.getLogger("yzt.engine.model_probe")


# ── 能力等级 ──

class JsonReliability(str, Enum):
    """JSON 输出遵循能力。"""
    HIGH = "high"       # 严格 JSON，几乎不失败
    MEDIUM = "medium"   # 大部分成功，偶尔格式漂移
    LOW = "low"         # 频繁格式错误，需要 grammar + 模糊解析


class InstructionStrength(str, Enum):
    """指令跟随强度。"""
    STRONG = "strong"   # 复杂格式约束（嵌套 JSON、多字段）能遵守
    MODERATE = "moderate"  # 简单格式能遵守，复杂格式易漂移
    WEAK = "weak"       # 即使简单格式也经常不遵守


@dataclass
class ModelProfile:
    """模型能力画像 — 由探针生成，驱动 RSI 策略选择。"""
    model_name: str = ""

    # ── 探针结果 ──
    json_reliability: JsonReliability = JsonReliability.LOW
    instruction_following: InstructionStrength = InstructionStrength.WEAK
    effective_context_tokens: int = 4096       # 有效上下文长度（token）
    tokens_per_second: float = 0.0             # 推理速度
    grammar_supported: bool = False            # 是否支持 GBNF grammar

    # ── 探测元数据 ──
    probe_elapsed_s: float = 0.0               # 探测总耗时
    probe_success: bool = False                # 探测是否全部成功
    probe_timestamp: float = 0.0               # 探测时间戳

    # ── 推导策略（由画像自动推导，无需手动配置）──
    max_reflect_tokens: int = 2048             # 反思阶段 max_tokens（8192对4tps本地模型太慢）
    max_observation_chars: int = 3000          # 观测数据最大字符数
    use_grammar: bool = True                   # 是否启用 grammar 约束
    parser_strategy: str = "lenient"           # strict / lenient / llm_repair
    prompt_style: str = "compact"              # full / compact / minimal

    def derive_strategy(self) -> None:
        """根据探针结果推导最优策略组合。"""
        # JSON 可靠性 → 解析策略 + grammar
        if self.json_reliability == JsonReliability.HIGH:
            self.parser_strategy = "lenient"       # strict优先+降级路径，兼容思考模型无标签推理
            self.use_grammar = self.grammar_supported  # 启用grammar约束，强制JSON输出
            self.prompt_style = "full"
            self.max_observation_chars = 8000
            self.max_reflect_tokens = 2048  # 8192对4tps本地模型太慢(~34min)，2048约8min
        elif self.json_reliability == JsonReliability.MEDIUM:
            self.parser_strategy = "lenient"
            self.use_grammar = self.grammar_supported
            self.prompt_style = "compact"
            self.max_observation_chars = 5000
            self.max_reflect_tokens = 4096
        else:  # LOW
            self.parser_strategy = "llm_repair"
            self.use_grammar = self.grammar_supported  # 弱模型更需要 grammar
            self.prompt_style = "minimal"
            self.max_observation_chars = 3000
            self.max_reflect_tokens = 2000

        # 指令跟随强度 → prompt 风格微调
        if self.instruction_following == InstructionStrength.WEAK:
            # 弱指令跟随：极简 prompt，减少格式要求
            if self.prompt_style == "full":
                self.prompt_style = "compact"
            self.max_observation_chars = min(self.max_observation_chars, 3000)

        # 有效上下文 → 观测数据上限
        if self.effective_context_tokens < 8192:
            self.max_observation_chars = min(self.max_observation_chars, 2000)
            self.max_reflect_tokens = min(self.max_reflect_tokens, 1500)

        # ── tps 感知：基于推理速度动态限制 max_reflect_tokens ──
        # llama.cpp 是同步推理，无法安全超时取消。通过限制 max_tokens 控制推理时长。
        # 目标：单次 LLM 调用不超过 _MAX_REFLECT_SECONDS（默认 120s = 2min）。
        if self.tokens_per_second > 0:
            _MAX_REFLECT_SECONDS = 120  # 单次反思推理时间上限
            _tps_cap = int(self.tokens_per_second * _MAX_REFLECT_SECONDS)
            if _tps_cap < self.max_reflect_tokens:
                logger.info(
                    "derive_strategy: tps=%.1f 限制 max_reflect_tokens: %d → %d (≤%ds推理时间)",
                    self.tokens_per_second, self.max_reflect_tokens, _tps_cap, _MAX_REFLECT_SECONDS,
                )
                self.max_reflect_tokens = _tps_cap

        # ── 环境变量覆盖（优先级最高）──
        import os
        _env_tokens = os.environ.get("YZT_RSI_MAX_REFLECT_TOKENS")
        if _env_tokens:
            try:
                self.max_reflect_tokens = int(_env_tokens)
            except ValueError:
                pass
        _env_chars = os.environ.get("YZT_RSI_MAX_OBSERVATION_CHARS")
        if _env_chars:
            try:
                self.max_observation_chars = int(_env_chars)
            except ValueError:
                pass

    def to_dict(self) -> dict[str, Any]:
        """序列化为字典。"""
        return {
            "model_name": self.model_name,
            "json_reliability": self.json_reliability.value,
            "instruction_following": self.instruction_following.value,
            "effective_context_tokens": self.effective_context_tokens,
            "tokens_per_second": self.tokens_per_second,
            "grammar_supported": self.grammar_supported,
            "probe_elapsed_s": round(self.probe_elapsed_s, 2),
            "probe_success": self.probe_success,
            "probe_timestamp": self.probe_timestamp,
            "max_reflect_tokens": self.max_reflect_tokens,
            "max_observation_chars": self.max_observation_chars,
            "use_grammar": self.use_grammar,
            "parser_strategy": self.parser_strategy,
            "prompt_style": self.prompt_style,
        }


# ── 探针测试集 ──

# 极简 JSON 测试：检测模型是否能输出合法 JSON 数组
_PROBE_SIMPLE_JSON = [
    {"role": "user", "content": '输出一个JSON数组，包含一个对象: [{"type":"test","value":1}]\n只输出JSON，不要其他文本。'}
]

# 中等复杂度 JSON 测试：嵌套字段 + 中文
_PROBE_MEDIUM_JSON = [
    {"role": "system", "content": "你是一个JSON输出机器。只输出JSON。"},
    {"role": "user", "content": '分析以下问题，输出JSON数组:\nsystem_error\n\n格式:\n[{"type":"类型","description":"描述","root_cause":"根因","severity":0.8,"remedy":"修复","target":"模块"}]'}
]

# 指令跟随测试：要求特定格式
_PROBE_INSTRUCTION = [
    {"role": "user", "content": '请用以下格式输出3个水果:\n[{"name":"水果名","color":"颜色"}]\n只输出JSON数组。'}
]


class ModelCapabilityProbe:
    """模型能力探针 — 运行时探测 LLM 能力画像。

    使用方法：
        probe = ModelCapabilityProbe(llm_client)
        profile = probe.run()
        print(profile.to_dict())
    """

    def __init__(self, llm_client: Any) -> None:
        self.llm = llm_client
        self._results: dict[str, Any] = {}

    def run(self, model_name: str = "") -> ModelProfile:
        """运行全部探针，生成模型能力画像。

        Args:
            model_name: 模型名称（用于日志和缓存 key）

        Returns:
            ModelProfile 实例，包含探针结果和推导策略
        """
        start = time.time()
        profile = ModelProfile(model_name=model_name or getattr(self.llm, 'model_name', 'unknown'))

        logger.info("模型能力探针启动: model=%s", profile.model_name)

        # 1. JSON 遵循能力探测
        json_score = self._probe_json_reliability()
        if json_score >= 0.8:
            profile.json_reliability = JsonReliability.HIGH
        elif json_score >= 0.4:
            profile.json_reliability = JsonReliability.MEDIUM
        else:
            profile.json_reliability = JsonReliability.LOW

        # 2. 指令跟随强度探测
        instr_score = self._probe_instruction_following()
        if instr_score >= 0.8:
            profile.instruction_following = InstructionStrength.STRONG
        elif instr_score >= 0.4:
            profile.instruction_following = InstructionStrength.MODERATE
        else:
            profile.instruction_following = InstructionStrength.WEAK

        # 3. 推理速度测量
        profile.tokens_per_second = self._probe_speed()

        # 4. Grammar 支持检测
        profile.grammar_supported = self._probe_grammar_support()

        # 5. 有效上下文长度估算（基于模型配置，非运行时探测）
        profile.effective_context_tokens = self._estimate_effective_context()

        # 推导策略
        profile.derive_strategy()

        elapsed = time.time() - start
        profile.probe_elapsed_s = elapsed
        profile.probe_success = True
        profile.probe_timestamp = time.time()

        logger.info(
            "模型能力探针完成: model=%s json=%s instr=%s ctx=%d tps=%.1f "
            "grammar=%s strategy=%s prompt=%s elapsed=%.1fs",
            profile.model_name,
            profile.json_reliability.value,
            profile.instruction_following.value,
            profile.effective_context_tokens,
            profile.tokens_per_second,
            profile.grammar_supported,
            profile.parser_strategy,
            profile.prompt_style,
            elapsed,
        )

        return profile

    def _probe_json_reliability(self) -> float:
        """探测 JSON 输出遵循能力，返回 0.0-1.0 的得分。"""
        from .llm_rsi import _extract_json

        scores = []

        # 测试1: 极简 JSON
        try:
            reply = self.llm.chat(_PROBE_SIMPLE_JSON, temperature=0.1, max_tokens=200)
            result = _extract_json(reply)
            scores.append(1.0 if isinstance(result, list) and len(result) > 0 else 0.0)
        except Exception as exc:
            logger.debug("JSON探针(简单)失败: %s", exc)
            scores.append(0.0)

        # 测试2: 中等复杂度 JSON
        try:
            reply = self.llm.chat(_PROBE_MEDIUM_JSON, temperature=0.3, max_tokens=500)
            result = _extract_json(reply)
            if isinstance(result, list) and len(result) > 0:
                # 检查字段完整性
                first = result[0] if isinstance(result[0], dict) else {}
                has_fields = sum(1 for f in ("type", "description", "severity") if f in first)
                scores.append(has_fields / 3.0)
            else:
                scores.append(0.0)
        except Exception as exc:
            logger.debug("JSON探针(中等)失败: %s", exc)
            scores.append(0.0)

        avg = sum(scores) / len(scores) if scores else 0.0
        logger.debug("JSON可靠性得分: %.2f (samples=%d)", avg, len(scores))
        return avg

    def _probe_instruction_following(self) -> float:
        """探测指令跟随强度，返回 0.0-1.0 的得分。"""
        from .llm_rsi import _extract_json

        try:
            reply = self.llm.chat(_PROBE_INSTRUCTION, temperature=0.3, max_tokens=300)
            result = _extract_json(reply)
            if not isinstance(result, list):
                return 0.0
            # 检查是否输出了3个对象
            count_score = min(len(result) / 3.0, 1.0)
            # 检查字段是否匹配要求
            field_score = 0.0
            if result and isinstance(result[0], dict):
                has_name = "name" in result[0]
                has_color = "color" in result[0]
                field_score = (has_name + has_color) / 2.0
            return (count_score + field_score) / 2.0
        except Exception as exc:
            logger.debug("指令跟随探针失败: %s", exc)
            return 0.0

    def _probe_speed(self) -> float:
        """测量推理速度（tokens/second）。"""
        try:
            start = time.time()
            reply = self.llm.chat(
                [{"role": "user", "content": "用一句话描述春天。"}],
                temperature=0.5, max_tokens=100,
            )
            elapsed = time.time() - start
            if elapsed > 0 and reply:
                # 粗估：1 token ≈ 1.5 中文字符
                estimated_tokens = max(len(reply) / 1.5, 1)
                return estimated_tokens / elapsed
            return 0.0
        except Exception:
            return 0.0

    def _probe_grammar_support(self) -> bool:
        """检测是否支持 GBNF grammar。"""
        try:
            import inspect
            sig = inspect.signature(self.llm.chat)
            if 'grammar' not in sig.parameters:
                return False
            # 尝试加载 grammar
            from .llm_rsi import _get_json_array_grammar
            grammar = _get_json_array_grammar()
            return grammar is not None
        except Exception:
            return False

    def _estimate_effective_context(self) -> int:
        """估算有效上下文长度。"""
        # 从模型配置中读取 n_ctx
        n_ctx = getattr(self.llm, 'n_ctx', 0)
        if n_ctx > 0:
            # 有效上下文约为 n_ctx 的 70%（留余量给输出 + 系统提示）
            return int(n_ctx * 0.7)
        # 默认保守值
        return 4096


# ── 缓存 + 工厂 ──

_profile_cache: dict[str, ModelProfile] = {}
_profile_cache_lock = threading.Lock()


def get_model_profile(llm_client: Any, model_name: str = "", force: bool = False) -> ModelProfile:
    """获取模型能力画像（缓存复用）。

    Args:
        llm_client: LLM 客户端实例
        model_name: 模型名称（缓存 key）
        force: 是否强制重新探测

    Returns:
        ModelProfile 实例
    """
    key = model_name or getattr(llm_client, 'model_name', 'default')

    if not force:
        with _profile_cache_lock:
            if key in _profile_cache:
                logger.debug("使用缓存的模型画像: %s", key)
                return _profile_cache[key]

    probe = ModelCapabilityProbe(llm_client)
    profile = probe.run(model_name=key)

    with _profile_cache_lock:
        _profile_cache[key] = profile

    return profile