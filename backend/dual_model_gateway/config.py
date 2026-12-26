"""
配置管理

加载和管理配置文件
"""

import os
import yaml
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class ModelConfig:
    """模型配置"""
    name: str
    base_url: str
    api_key: str = "lm-studio"


@dataclass
class ModelsConfig:
    """模型配置组

    - router / expert：兼容旧版串行(router)模式
    - small：并发(parallel)模式下的小模型列表（免费、工具调用弱、可多个）
    - large：并发(parallel)模式下的好大模型（质量锚）
    small / large 中每个模型均可独立配置 base_url / api_key，方便混用
    本地 LM Studio 与云端免费 API。
    """
    router: Optional[ModelConfig] = None
    expert: Optional[ModelConfig] = None
    small: List[ModelConfig] = field(default_factory=list)
    large: Optional[ModelConfig] = None


@dataclass
class ServerConfig:
    """服务器配置"""
    host: str = "0.0.0.0"
    port: int = 8000


@dataclass
class ParallelConfig:
    """并发聚合模式配置（工业级）

    parallel 模式下，同一请求会被并发派发给所有 small 模型（小模型，
    工具调用能力弱、免费额度充足）与 large 模型（好模型，质量锚）。

    工业级保证：
    - 并发度限制 + 限流退避：小模型池一大也不会打爆免费 API 的 RPM 限制；
    - 失败隔离：单个小模型崩/超时不影响其余，结果按质量评估择优；
    - 大模型接管：小模型发现的工具意图交由大模型正确生成 tool_calls，
      真正弥补「小模型工具调用差」；
    - 质量门禁：不止看长度，还校验内容截断/拒答/工具参数合法性；
    - 省额度：lazy_large 命中时跳过好大模型，明显省每日大模型额度。
    """
    # 同时并发调用小模型的最大数量（其余排队），防止打爆免费 API 限流。
    small_concurrency: int = 4
    # 小模型整体超时（秒），超时该小模型结果丢弃并计入失败统计。
    small_timeout: float = 60.0
    # 大模型整体超时（秒），超时退化为仅用小模型结果。
    large_timeout: float = 120.0
    # 小模型遇 429/5xx 时的重试次数与退避基数（秒），指数退避。
    small_max_retries: int = 2
    small_retry_base: float = 0.5
    # 单模型连续失败达到此次数后熔断（OPEN），cooldown 秒内直接短路，
    # 不再打该模型，避免无效请求雪崩打爆免费 API 限流。
    small_breaker_threshold: int = 3
    small_breaker_cooldown: float = 30.0

    # ── 大模型（质量锚）韧性：重试 + 熔断 ──
    # 大模型遇 429/5xx 时的重试次数与退避基数（秒），指数退避。
    # 大模型通常额度贵/限流严格，默认重试 1 次即可，避免过度消耗额度。
    large_max_retries: int = 1
    large_retry_base: float = 1.0
    # 大模型连续失败达到此次数后熔断（OPEN），cooldown 秒内直接退化到
    # 仅用小模型结果，不再打大模型（避免昂贵请求雪崩 + 省额度）。
    large_breaker_threshold: int = 3
    large_breaker_cooldown: float = 60.0

    # 小模型结果「足够好」的最低字符数（质量门禁之一）。
    small_confidence_min_len: int = 50
    # 小模型内容出现这些片段视为「拒答 / 无效」（质量门禁之一）。
    small_blocklist_substrings: tuple = ("作为一个语言模型", "我无法", "I cannot", "I'm sorry")
    # 小模型内容去重率超过此比例视为「车轱辘话」（质量门禁之一）。
    small_max_repetition_ratio: float = 0.6

    # 仅在「小模型结果经质量门禁判定为够好」时才采用小模型、跳过好大模型。
    lazy_large: bool = True
    # 大模型是否接管小模型发现的工具意图（小模型工具调用差 -> 大模型补正确 tool_calls）。
    large_takes_tool_intent: bool = True
    # 流式：小模型先出，大模型精修块追加在末尾。
    stream_small_first: bool = True


@dataclass
class SpeculativeDecodeConfig:
    """Speculative Decoding 模式配置

    大模型做 Prefill + verify，小模型做 draft（猜测式解码）。
    流程：小模型快速生成 draft tokens → 大模型一次 verify → 接受/拒绝。
    在现有 API 协议上即可工作，无需 KV Cache 传输。

    关键参数：
    - draft_model：起草模型（小模型，快但精度低）
    - verify_model：验证模型（大模型，慢但精度高）
    - max_draft_tokens：每轮最大起草 token 数
    - max_draft_rounds：单次请求最大起草轮数
    """
    # 起草模型（小模型，快速生成候选 token）
    draft_model: Optional[ModelConfig] = None
    # 验证模型（大模型，验证并接受/拒绝 draft tokens）
    verify_model: Optional[ModelConfig] = None
    # 每轮最大起草 token 数（5~8 为典型值，越大延迟越高但可能吞吐更好）
    max_draft_tokens: int = 5
    # 单次请求最大起草轮数（防止无限循环）
    max_draft_rounds: int = 20
    # 起草模型温度（略高于验证模型，增加多样性）
    draft_temperature: float = 0.8
    # 验证模型温度
    verify_temperature: float = 0.7
    # 起草模型超时（秒）
    draft_timeout: float = 30.0
    # 验证模型超时（秒）
    verify_timeout: float = 60.0
    # 起草模型重试次数
    draft_max_retries: int = 2
    # 验证模型重试次数
    verify_max_retries: int = 1
    # 启用统计日志
    enable_stats: bool = True


@dataclass
class PrefillDecodeConfig:
    """Prefill-Decode 分离模式配置（Mostik 架构概念映射）

    大模型做 Prefill（处理 prompt，生成 KV Cache），小模型做 Decode（自回归生成）。
    需要 KV Cache 跨节点传输能力（vLLM 0.7+ / RDMA / NIXL / Mooncake）。

    关键参数：
    - prefill_model：预填充模型（大模型，处理长 prompt）
    - decode_model：解码模型（小模型，快速自回归）
    - kv_transfer：KV Cache 传输配置
    """
    # 预填充模型（大模型，处理 prompt + 生成 KV Cache）
    prefill_model: Optional[ModelConfig] = None
    # 解码模型（小模型，接收 KV Cache 后自回归生成）
    decode_model: Optional[ModelConfig] = None
    # KV Cache 传输方式：
    #   "api"     - 通过 API 层传递（兼容性最好，但效率低）
    #   "vllm"    - vLLM 内部 KV Transfer（需 vLLM 0.7+ + kv-transfer-config）
    #   "nixl"    - NVIDIA NIXL 传输（需 RDMA 硬件）
    #   "mooncake" - Mooncake Transfer Engine（需 Mooncake 部署）
    kv_transfer_mode: str = "api"
    # vLLM KV Transfer 配置（仅 kv_transfer_mode="vllm" 时生效）
    # 对应 vLLM 的 KVTransferConfig 参数
    vllm_kv_role: str = ""  # "kv_producer" 或 "kv_consumer"
    vllm_kv_connector: str = ""  # 如 "MooncakeConnector", "NIXLConnector"
    vllm_kv_buffer_size: float = 1.0  # GB
    # Prefill 超时（秒）
    prefill_timeout: float = 120.0
    # Decode 超时（秒）
    decode_timeout: float = 60.0
    # Prefill 重试次数
    prefill_max_retries: int = 1
    # Decode 重试次数
    decode_max_retries: int = 2
    # 启用统计日志
    enable_stats: bool = True


@dataclass
class LocalEngineConfig:
    """本地引擎直连模式配置

    绕过 API 层，直接通过 transformers / vLLM Python SDK 访问模型内部状态。
    可获取 hidden states / KV Cache 等内部张量，实现真正的跨模型状态桥接。

    关键参数：
    - model_path：本地模型路径（HuggingFace 格式或 GGUF）
    - engine_type：引擎类型（transformers / vllm / llamacpp）
    - hidden_states_bridge：是否启用 hidden states 桥接
    """
    # 本地模型路径（HuggingFace 格式目录或 GGUF 文件路径）
    model_path: str = ""
    # 引擎类型：
    #   "transformers" - HuggingFace transformers（最灵活，可访问所有内部状态）
    #   "vllm"         - vLLM Python SDK（高性能推理，部分内部状态访问）
    #   "llamacpp"     - llama-cpp-python（轻量级，GGUF 格式）
    engine_type: str = "transformers"
    # 设备："cuda", "cpu", "mps"（Apple Silicon）, "vulkan"
    device: str = "cuda"
    # GPU 索引（多 GPU 环境）
    gpu_index: int = 0
    # 最大 GPU 内存（GB，0 = 自动）
    max_gpu_memory: float = 0
    # 是否启用 hidden states 桥接（跨模型传递中间表示）
    hidden_states_bridge: bool = False
    # 桥接层索引（从哪一层提取 hidden states，-1 = 最后一层）
    bridge_layer_index: int = -1
    # 桥接模式：
    #   "direct"   - 直接传递 hidden states 到下一个模型
    #   "project"  - 通过线性投影层映射到目标模型维度
    #   "quantize" - 量化后传递（节省内存）
    bridge_mode: str = "direct"
    # 投影层维度（bridge_mode="project" 时生效，0 = 自动推断）
    bridge_projection_dim: int = 0
    # 量化位数（bridge_mode="quantize" 时生效）
    bridge_quantize_bits: int = 8
    # 数据类型："float16", "bfloat16", "float32"
    dtype: str = "float16"
    # 最大序列长度
    max_seq_length: int = 4096
    # 启用统计日志
    enable_stats: bool = True

    # ── KV缓存持久化配置（FlashAccel灵感）──
    # KV缓存存储目录（空=不启用KV缓存持久化）
    kv_cache_dir: str = ""
    # KV缓存最大容量（字节，默认256MB）
    kv_cache_max_bytes: int = 256 * 1024 * 1024
    # KV缓存TTL（秒，默认1小时）
    kv_cache_ttl_seconds: float = 3600.0
    # KV块大小（字节，FlashAccel参考值256KB）
    kv_block_size: int = 256 * 1024


@dataclass
class GatewayConfig:
    """网关配置"""
    model_name: str = "dual-model-gateway"
    max_tokens: int = 4096
    temperature: float = 0.7
    # 调度模式：
    #   "router"          - 串行（router 小模型判断是否升级到 expert 大模型）
    #   "parallel"        - 并发聚合（所有 small + large 同时跑，聚合输出）
    #   "speculative"     - Speculative Decoding（小模型 draft + 大模型 verify）
    #   "prefill_decode"  - Prefill-Decode 分离（大模型 Prefill + 小模型 Decode）
    #   "local_engine"    - 本地引擎直连（绕过 API，直接访问模型内部状态）
    mode: str = "router"
    parallel: ParallelConfig = field(default_factory=ParallelConfig)
    speculative: SpeculativeDecodeConfig = field(default_factory=SpeculativeDecodeConfig)
    prefill_decode: PrefillDecodeConfig = field(default_factory=PrefillDecodeConfig)
    local_engine: LocalEngineConfig = field(default_factory=LocalEngineConfig)


@dataclass
class LoggingConfig:
    """日志配置"""
    level: str = "INFO"
    file: str = "logs/gateway.log"


@dataclass
class Config:
    """完整配置"""
    server: ServerConfig
    models: ModelsConfig
    gateway: GatewayConfig
    logging: LoggingConfig
    router_system_prompt: str
    internal_tools: List[Dict[str, Any]] = field(default_factory=list)


def load_config(config_path: str = "config.yaml") -> Config:
    """加载配置文件"""
    # 查找配置文件
    path = Path(config_path)
    if not path.is_absolute():
        # 尝试多个路径
        search_paths = [
            Path(config_path),
            Path(__file__).parent / config_path,
            Path.cwd() / config_path,
        ]
        for p in search_paths:
            if p.exists():
                path = p
                break
        else:
            raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(path, 'r', encoding='utf-8') as f:
        data = yaml.safe_load(f)

    # 兼容旧结构：若仍用 router/expert 扁平写法，则同时填充 down-level
    models_data = data.get('models', {})
    router_cfg = None
    expert_cfg = None
    if 'router' in models_data and 'expert' in models_data:
        router_cfg = ModelConfig(
            name=models_data['router']['name'],
            base_url=models_data['router']['base_url'],
            api_key=models_data['router'].get('api_key', 'lm-studio')
        )
        expert_cfg = ModelConfig(
            name=models_data['expert']['name'],
            base_url=models_data['expert']['base_url'],
            api_key=models_data['expert'].get('api_key', 'lm-studio')
        )

    # parallel 模式所需的 small / large
    small_cfgs: List[ModelConfig] = []
    for m in models_data.get('small', []) or []:
        small_cfgs.append(ModelConfig(
            name=m['name'],
            base_url=m['base_url'],
            api_key=m.get('api_key', 'lm-studio')
        ))
    large_cfg = None
    if models_data.get('large'):
        large_cfg = ModelConfig(
            name=models_data['large']['name'],
            base_url=models_data['large']['base_url'],
            api_key=models_data['large'].get('api_key', 'lm-studio')
        )

    # 若配置了 parallel 但没写 router/expert，从 small[0]/large 兜底，
    # 保证 gateway.py 在 router 模式下也能运行。
    if router_cfg is None and small_cfgs:
        router_cfg = small_cfgs[0]
    if expert_cfg is None and large_cfg is not None:
        expert_cfg = large_cfg

    gw_data = data.get('gateway', {})
    parallel_data = gw_data.get('parallel', {})

    # ── Speculative Decoding 模式配置 ──
    spec_data = gw_data.get('speculative', {})
    # draft/verify 模型可引用 models.small[0] / models.large 作为兜底
    draft_cfg = None
    if spec_data.get('draft_model'):
        dm = spec_data['draft_model']
        draft_cfg = ModelConfig(
            name=dm['name'], base_url=dm['base_url'],
            api_key=dm.get('api_key', 'lm-studio')
        )
    elif small_cfgs:
        draft_cfg = small_cfgs[0]  # 兜底：用第一个小模型做 draft

    verify_cfg = None
    if spec_data.get('verify_model'):
        vm = spec_data['verify_model']
        verify_cfg = ModelConfig(
            name=vm['name'], base_url=vm['base_url'],
            api_key=vm.get('api_key', 'lm-studio')
        )
    elif large_cfg is not None:
        verify_cfg = large_cfg  # 兜底：用大模型做 verify

    # ── Prefill-Decode 分离模式配置 ──
    pd_data = gw_data.get('prefill_decode', {})
    prefill_cfg = None
    if pd_data.get('prefill_model'):
        pm = pd_data['prefill_model']
        prefill_cfg = ModelConfig(
            name=pm['name'], base_url=pm['base_url'],
            api_key=pm.get('api_key', 'lm-studio')
        )
    elif large_cfg is not None:
        prefill_cfg = large_cfg  # 兜底：大模型做 Prefill

    decode_cfg = None
    if pd_data.get('decode_model'):
        dm = pd_data['decode_model']
        decode_cfg = ModelConfig(
            name=dm['name'], base_url=dm['base_url'],
            api_key=dm.get('api_key', 'lm-studio')
        )
    elif small_cfgs:
        decode_cfg = small_cfgs[0]  # 兜底：小模型做 Decode

    # ── 本地引擎直连模式配置 ──
    le_data = gw_data.get('local_engine', {})

    # 构建配置对象
    config = Config(
        server=ServerConfig(
            host=data.get('server', {}).get('host', '0.0.0.0'),
            port=data.get('server', {}).get('port', 8000)
        ),
        models=ModelsConfig(
            router=router_cfg,
            expert=expert_cfg,
            small=small_cfgs,
            large=large_cfg
        ),
        gateway=GatewayConfig(
            model_name=gw_data.get('model_name', 'dual-model-gateway'),
            max_tokens=gw_data.get('max_tokens', 4096),
            temperature=gw_data.get('temperature', 0.7),
            mode=gw_data.get('mode', 'router'),
            parallel=ParallelConfig(
                small_concurrency=parallel_data.get('small_concurrency', 4),
                small_timeout=parallel_data.get('small_timeout', 60.0),
                large_timeout=parallel_data.get('large_timeout', 120.0),
                small_max_retries=parallel_data.get('small_max_retries', 2),
                small_retry_base=parallel_data.get('small_retry_base', 0.5),
                small_breaker_threshold=parallel_data.get('small_breaker_threshold', 3),
                small_breaker_cooldown=parallel_data.get('small_breaker_cooldown', 30.0),
                large_max_retries=parallel_data.get('large_max_retries', 1),
                large_retry_base=parallel_data.get('large_retry_base', 1.0),
                large_breaker_threshold=parallel_data.get('large_breaker_threshold', 3),
                large_breaker_cooldown=parallel_data.get('large_breaker_cooldown', 60.0),
                small_confidence_min_len=parallel_data.get('small_confidence_min_len', 50),
                small_blocklist_substrings=tuple(
                    parallel_data.get('small_blocklist_substrings',
                                      ("作为一个语言模型", "我无法", "I cannot", "I'm sorry"))
                ),
                small_max_repetition_ratio=parallel_data.get('small_max_repetition_ratio', 0.6),
                lazy_large=parallel_data.get('lazy_large', True),
                large_takes_tool_intent=parallel_data.get('large_takes_tool_intent', True),
                stream_small_first=parallel_data.get('stream_small_first', True)
            ),
            speculative=SpeculativeDecodeConfig(
                draft_model=draft_cfg,
                verify_model=verify_cfg,
                max_draft_tokens=spec_data.get('max_draft_tokens', 5),
                max_draft_rounds=spec_data.get('max_draft_rounds', 20),
                draft_temperature=spec_data.get('draft_temperature', 0.8),
                verify_temperature=spec_data.get('verify_temperature', 0.7),
                draft_timeout=spec_data.get('draft_timeout', 30.0),
                verify_timeout=spec_data.get('verify_timeout', 60.0),
                draft_max_retries=spec_data.get('draft_max_retries', 2),
                verify_max_retries=spec_data.get('verify_max_retries', 1),
                enable_stats=spec_data.get('enable_stats', True),
            ),
            prefill_decode=PrefillDecodeConfig(
                prefill_model=prefill_cfg,
                decode_model=decode_cfg,
                kv_transfer_mode=pd_data.get('kv_transfer_mode', 'api'),
                vllm_kv_role=pd_data.get('vllm_kv_role', ''),
                vllm_kv_connector=pd_data.get('vllm_kv_connector', ''),
                vllm_kv_buffer_size=pd_data.get('vllm_kv_buffer_size', 1.0),
                prefill_timeout=pd_data.get('prefill_timeout', 120.0),
                decode_timeout=pd_data.get('decode_timeout', 60.0),
                prefill_max_retries=pd_data.get('prefill_max_retries', 1),
                decode_max_retries=pd_data.get('decode_max_retries', 2),
                enable_stats=pd_data.get('enable_stats', True),
            ),
            local_engine=LocalEngineConfig(
                model_path=le_data.get('model_path', ''),
                engine_type=le_data.get('engine_type', 'transformers'),
                device=le_data.get('device', 'cuda'),
                gpu_index=le_data.get('gpu_index', 0),
                max_gpu_memory=le_data.get('max_gpu_memory', 0),
                hidden_states_bridge=le_data.get('hidden_states_bridge', False),
                bridge_layer_index=le_data.get('bridge_layer_index', -1),
                bridge_mode=le_data.get('bridge_mode', 'direct'),
                bridge_projection_dim=le_data.get('bridge_projection_dim', 0),
                bridge_quantize_bits=le_data.get('bridge_quantize_bits', 8),
                dtype=le_data.get('dtype', 'float16'),
                max_seq_length=le_data.get('max_seq_length', 4096),
                enable_stats=le_data.get('enable_stats', True),
            ),
        ),
        logging=LoggingConfig(
            level=data.get('logging', {}).get('level', 'INFO'),
            file=data.get('logging', {}).get('file', 'logs/gateway.log')
        ),
        router_system_prompt=data.get('router_system_prompt', ''),
        internal_tools=data.get('internal_tools', [])
    )

    return config


def validate_config(config: Config) -> List[str]:
    """验证配置的完整性和一致性，返回警告列表（空列表表示无警告）

    检查项：
    - 模式特定必需配置是否存在
    - 模型端点是否已配置
    - 参数范围是否合理
    """
    warnings: List[str] = []
    mode = config.gateway.mode

    # ── 通用检查：router/expert 模式 ──
    if mode in ("router",):
        if config.models.router is None:
            warnings.append(f"[{mode}] router model not configured — requests will fail")
        if config.models.expert is None:
            warnings.append(f"[{mode}] expert model not configured — escalation will fail")

    # ── parallel 模式检查 ──
    elif mode == "parallel":
        if not config.models.small:
            warnings.append("[parallel] no small models configured — parallel mode requires at least one")
        if config.models.large is None:
            warnings.append("[parallel] large model not configured — quality anchor unavailable, degraded mode only")

    # ── speculative 模式检查 ──
    elif mode == "speculative":
        sc = config.gateway.speculative
        if sc.draft_model is None:
            warnings.append("[speculative] draft_model not configured — speculative decoding cannot work")
        if sc.verify_model is None:
            warnings.append("[speculative] verify_model not configured — speculative decoding cannot work")
        if sc.max_draft_tokens < 1:
            warnings.append(f"[speculative] max_draft_tokens={sc.max_draft_tokens} is too small, minimum is 1")
        if sc.max_draft_rounds < 1:
            warnings.append(f"[speculative] max_draft_rounds={sc.max_draft_rounds} is too small, minimum is 1")
        if sc.draft_timeout <= 0:
            warnings.append(f"[speculative] draft_timeout={sc.draft_timeout} must be positive")
        if sc.verify_timeout <= 0:
            warnings.append(f"[speculative] verify_timeout={sc.verify_timeout} must be positive")

    # ── prefill_decode 模式检查 ──
    elif mode == "prefill_decode":
        pc = config.gateway.prefill_decode
        if pc.prefill_model is None:
            warnings.append("[prefill_decode] prefill_model not configured — prefill phase cannot work")
        if pc.decode_model is None:
            warnings.append("[prefill_decode] decode_model not configured — decode phase cannot work")
        if pc.kv_transfer_mode not in ("api", "vllm", "nixl", "mooncake"):
            warnings.append(f"[prefill_decode] kv_transfer_mode='{pc.kv_transfer_mode}' is not one of api/vllm/nixl/mooncake")
        if pc.prefill_timeout <= 0:
            warnings.append(f"[prefill_decode] prefill_timeout={pc.prefill_timeout} must be positive")
        if pc.decode_timeout <= 0:
            warnings.append(f"[prefill_decode] decode_timeout={pc.decode_timeout} must be positive")

    # ── local_engine 模式检查 ──
    elif mode == "local_engine":
        lc = config.gateway.local_engine
        if not lc.model_path:
            warnings.append("[local_engine] model_path not configured — local engine cannot load model")
        if lc.engine_type not in ("transformers", "vllm", "llamacpp"):
            warnings.append(f"[local_engine] engine_type='{lc.engine_type}' is not one of transformers/vllm/llamacpp")
        if lc.device not in ("cuda", "cpu", "mps", "vulkan"):
            warnings.append(f"[local_engine] device='{lc.device}' is not one of cuda/cpu/mps/vulkan")
        if lc.max_seq_length < 128:
            warnings.append(f"[local_engine] max_seq_length={lc.max_seq_length} is too small, minimum is 128")

    # ── 通用参数范围检查 ──
    if config.gateway.max_tokens < 1:
        warnings.append(f"max_tokens={config.gateway.max_tokens} must be at least 1")
    if not (0.0 <= config.gateway.temperature <= 2.0):
        warnings.append(f"temperature={config.gateway.temperature} should be in [0.0, 2.0]")

    return warnings


# 全局配置实例
_config: Optional[Config] = None


def get_config() -> Config:
    """获取全局配置"""
    global _config
    if _config is None:
        _config = load_config()
    return _config
