"""
Dual-Model Gateway 主入口

FastAPI 应用，提供 OpenAI 兼容 API
"""

import os
import sys
import logging
import asyncio
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import datetime

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse, HTMLResponse, PlainTextResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

try:
    from .config import load_config, get_config, validate_config
    from .models import (
        ChatCompletionRequest, ChatCompletionResponse,
        ModelListResponse, ModelInfo, Statistics, HealthStatus,
        GatewayError
    )
    from .gateway import DualModelGateway
except ImportError:  # 直接以脚本方式运行（python dual_model_gateway/main.py）时
    _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if _ROOT not in sys.path:
        sys.path.insert(0, _ROOT)
    from dual_model_gateway.config import load_config, get_config, validate_config
    from dual_model_gateway.models import (
        ChatCompletionRequest, ChatCompletionResponse,
        ModelListResponse, ModelInfo, Statistics, HealthStatus,
        GatewayError
    )
    from dual_model_gateway.gateway import DualModelGateway


# ============ 配置和初始化 ============

def setup_logging(config):
    """设置日志"""
    log_dir = Path(config.logging.file).parent
    log_dir.mkdir(parents=True, exist_ok=True)

    # 将 RequestIdFilter 加到根 logger，确保所有日志记录都有 request_id 字段
    from dual_model_gateway.gateway import RequestIdFilter
    _rid_filter = RequestIdFilter()

    logging.basicConfig(
        level=getattr(logging, config.logging.level),
        format='%(asctime)s - %(name)s - %(levelname)s - [%(request_id)s] %(message)s',
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(config.logging.file, encoding='utf-8')
        ]
    )
    # 为所有 handler 添加 filter，同时为根 logger 也添加
    for handler in logging.root.handlers:
        handler.addFilter(_rid_filter)
    logging.root.addFilter(_rid_filter)


# 全局变量
gateway: DualModelGateway = None
config = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """应用生命周期管理"""
    global gateway, config

    # 加载配置
    config = load_config()
    setup_logging(config)

    # 验证配置
    config_warnings = validate_config(config)
    for w in config_warnings:
        logging.warning(f"CONFIG: {w}")
    if any("not configured" in w and "cannot work" in w for w in config_warnings):
        logging.error("Critical configuration missing — some modes will fail at runtime")

    # 初始化网关
    gateway = DualModelGateway(config)

    logging.info(f"Dual-Model Gateway starting...")
    logging.info(f"Scheduling mode: {config.gateway.mode}")
    if config.gateway.mode == "parallel":
        small_names = [m.name for m in config.models.small]
        logging.info(f"Small models (concurrent): {small_names}")
        logging.info(f"Large model (quality anchor): {config.models.large.name if config.models.large else 'NONE'}")
        logging.info(f"Parallel lazy_large: {config.gateway.parallel.lazy_large}")
    elif config.gateway.mode == "speculative":
        sc = config.gateway.speculative
        logging.info(f"Speculative: draft={sc.draft_model.name}, verify={sc.verify_model.name}")
        logging.info(f"  max_draft_tokens={sc.max_draft_tokens}, max_draft_rounds={sc.max_draft_rounds}")
    elif config.gateway.mode == "prefill_decode":
        pc = config.gateway.prefill_decode
        logging.info(f"Prefill-Decode: prefill={pc.prefill_model.name}, decode={pc.decode_model.name}")
        logging.info(f"  kv_transfer_mode={pc.kv_transfer_mode}")
    elif config.gateway.mode == "local_engine":
        lc = config.gateway.local_engine
        logging.info(f"Local Engine: type={lc.engine_type}, device={lc.device}")
        logging.info(f"  hidden_states_bridge={lc.hidden_states_bridge}, bridge_mode={lc.bridge_mode}")
    else:
        logging.info(f"Router model: {config.models.router.name}")
        logging.info(f"Expert model: {config.models.expert.name}")
    logging.info(f"Server: http://{config.server.host}:{config.server.port}")

    yield

    # Shutdown：关闭子引擎资源
    logging.info("Dual-Model Gateway shutting down...")
    if gateway is not None:
        # 关闭 speculative decoder
        if gateway.speculative_decoder is not None:
            try:
                await gateway.speculative_decoder.close()
                logging.info("Speculative decoder closed")
            except Exception as e:
                logging.warning(f"Error closing speculative decoder: {e}")
        # 关闭 prefill-decode engine
        if gateway.prefill_decode_engine is not None:
            try:
                await gateway.prefill_decode_engine.close()
                logging.info("Prefill-decode engine closed")
            except Exception as e:
                logging.warning(f"Error closing prefill-decode engine: {e}")
        # 关闭 local engine
        if gateway.local_engine is not None:
            try:
                await gateway.local_engine.close()
                logging.info("Local engine closed")
            except Exception as e:
                logging.warning(f"Error closing local engine: {e}")


# ============ FastAPI 应用 ============

app = FastAPI(
    title="Dual-Model Gateway",
    description="智能双模型推理网关，兼容 OpenAI API",
    version="1.0.0",
    lifespan=lifespan
)

# CORS 中间件
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ============ API 端点 ============

@app.get("/health", response_model=HealthStatus)
async def health_check():
    """健康检查"""
    return await gateway.health_check()


@app.get("/stats", response_model=Statistics)
async def get_statistics():
    """获取统计信息"""
    return gateway.get_statistics()


@app.get("/metrics", response_class=PlainTextResponse)
async def prometheus_metrics():
    """Prometheus 指标端点（文本 exposition 格式，无需第三方依赖）。

    暴露并发聚合模式的关键工业级指标：请求量、小模型调用/失败、熔断状态、
    省额度命中、工具接管、平均延迟等，可直接被 Prometheus 抓取。
    """
    s = gateway.get_statistics()
    mode = config.gateway.mode
    lines = []
    # HELP/TYPE 头
    lines.append("# HELP dual_gateway_total_requests 总请求数")
    lines.append("# TYPE dual_gateway_total_requests counter")
    lines.append(f"dual_gateway_total_requests{{mode=\"{mode}\"}} {s.total_requests}")
    lines.append("# HELP dual_gateway_small_calls 累计小模型调用次数")
    lines.append("# TYPE dual_gateway_small_calls counter")
    lines.append(f"dual_gateway_small_calls {s.small_calls}")
    lines.append("# HELP dual_gateway_small_failures 小模型失败次数")
    lines.append("# TYPE dual_gateway_small_failures counter")
    lines.append(f"dual_gateway_small_failures {s.small_failures}")
    lines.append("# HELP dual_gateway_large_calls 大模型调用次数(含接管工具意图与重试)")
    lines.append("# TYPE dual_gateway_large_calls counter")
    lines.append(f"dual_gateway_large_calls {s.large_calls}")
    lines.append("# HELP dual_gateway_large_failures 大模型失败次数(超时/异常/限流)")
    lines.append("# TYPE dual_gateway_large_failures counter")
    lines.append(f"dual_gateway_large_failures {s.large_failures}")
    lines.append("# HELP dual_gateway_expert_calls 大模型调用次数")
    lines.append("# TYPE dual_gateway_expert_calls counter")
    lines.append(f"dual_gateway_expert_calls {s.expert_calls}")
    lines.append("# HELP dual_gateway_large_skipped lazy_large 命中（省大模型额度）次数")
    lines.append("# TYPE dual_gateway_large_skipped counter")
    lines.append(f"dual_gateway_large_skipped {s.large_skipped}")
    lines.append("# HELP dual_gateway_large_takeover_tool 大模型接管小模型工具意图次数")
    lines.append("# TYPE dual_gateway_large_takeover_tool counter")
    lines.append(f"dual_gateway_large_takeover_tool {s.large_takeover_tool}")
    lines.append("# HELP dual_gateway_parallel_requests 进入 parallel 模式请求数")
    lines.append("# TYPE dual_gateway_parallel_requests counter")
    lines.append(f"dual_gateway_parallel_requests {s.parallel_requests}")
    lines.append("# HELP dual_gateway_parallel_avg_latency_seconds parallel 路径平均耗时")
    lines.append("# TYPE dual_gateway_parallel_avg_latency_seconds gauge")
    lines.append(f"dual_gateway_parallel_avg_latency_seconds {s.parallel_avg_latency}")
    lines.append("# HELP dual_gateway_large_skip_rate lazy_large 命中率(0~1)")
    lines.append("# TYPE dual_gateway_large_skip_rate gauge")
    lines.append(f"dual_gateway_large_skip_rate {s.large_skip_rate}")
    # 每个 small 模型的熔断器状态：CLOSED=0, HALF_OPEN=1, OPEN=2
    lines.append("# HELP dual_gateway_breaker_state 小模型熔断器状态 0=CLOSED 1=HALF_OPEN 2=OPEN")
    lines.append("# TYPE dual_gateway_breaker_state gauge")
    state_map = {"CLOSED": 0, "HALF_OPEN": 1, "OPEN": 2}
    for name, st in s.breaker_states.items():
        lines.append(f"dual_gateway_breaker_state{{model=\"{name}\"}} {state_map.get(st, -1)}")

    # ─── Speculative Decoding 指标 ───
    if mode == "speculative":
        lines.append("# HELP dual_gateway_speculative_requests Speculative Decoding 请求数")
        lines.append("# TYPE dual_gateway_speculative_requests counter")
        lines.append(f"dual_gateway_speculative_requests {s.speculative_requests}")
        lines.append("# HELP dual_gateway_draft_calls Draft 小模型调用次数")
        lines.append("# TYPE dual_gateway_draft_calls counter")
        lines.append(f"dual_gateway_draft_calls {s.draft_calls}")
        lines.append("# HELP dual_gateway_draft_failures Draft 小模型失败次数")
        lines.append("# TYPE dual_gateway_draft_failures counter")
        lines.append(f"dual_gateway_draft_failures {s.draft_failures}")
        lines.append("# HELP dual_gateway_verify_calls Verify 大模型验证次数")
        lines.append("# TYPE dual_gateway_verify_calls counter")
        lines.append(f"dual_gateway_verify_calls {s.verify_calls}")
        lines.append("# HELP dual_gateway_verify_failures Verify 大模型失败次数")
        lines.append("# TYPE dual_gateway_verify_failures counter")
        lines.append(f"dual_gateway_verify_failures {s.verify_failures}")
        lines.append("# HELP dual_gateway_draft_tokens_total Draft 生成的 token 总数")
        lines.append("# TYPE dual_gateway_draft_tokens_total counter")
        lines.append(f"dual_gateway_draft_tokens_total {s.draft_tokens_total}")
        lines.append("# HELP dual_gateway_draft_tokens_accepted Draft 被 Verify 接受的 token 数")
        lines.append("# TYPE dual_gateway_draft_tokens_accepted counter")
        lines.append(f"dual_gateway_draft_tokens_accepted {s.draft_tokens_accepted}")
        lines.append("# HELP dual_gateway_draft_acceptance_rate Draft 接受率(0~1)")
        lines.append("# TYPE dual_gateway_draft_acceptance_rate gauge")
        lines.append(f"dual_gateway_draft_acceptance_rate {s.draft_acceptance_rate}")
        lines.append("# HELP dual_gateway_speculative_avg_latency_seconds Speculative 平均延迟")
        lines.append("# TYPE dual_gateway_speculative_avg_latency_seconds gauge")
        lines.append(f"dual_gateway_speculative_avg_latency_seconds {s.speculative_avg_latency}")

    # ─── Prefill-Decode 指标 ───
    elif mode == "prefill_decode":
        lines.append("# HELP dual_gateway_pd_requests Prefill-Decode 请求数")
        lines.append("# TYPE dual_gateway_pd_requests counter")
        lines.append(f"dual_gateway_pd_requests {s.pd_requests}")
        lines.append("# HELP dual_gateway_prefill_calls Prefill 大模型调用次数")
        lines.append("# TYPE dual_gateway_prefill_calls counter")
        lines.append(f"dual_gateway_prefill_calls {s.prefill_calls}")
        lines.append("# HELP dual_gateway_prefill_failures Prefill 大模型失败次数")
        lines.append("# TYPE dual_gateway_prefill_failures counter")
        lines.append(f"dual_gateway_prefill_failures {s.prefill_failures}")
        lines.append("# HELP dual_gateway_decode_calls Decode 小模型调用次数")
        lines.append("# TYPE dual_gateway_decode_calls counter")
        lines.append(f"dual_gateway_decode_calls {s.decode_calls}")
        lines.append("# HELP dual_gateway_decode_failures Decode 小模型失败次数")
        lines.append("# TYPE dual_gateway_decode_failures counter")
        lines.append(f"dual_gateway_decode_failures {s.decode_failures}")
        lines.append("# HELP dual_gateway_kv_transfers KV Cache 传输次数")
        lines.append("# TYPE dual_gateway_kv_transfers counter")
        lines.append(f"dual_gateway_kv_transfers {s.kv_transfers}")
        lines.append("# HELP dual_gateway_kv_transfer_failures KV Cache 传输失败次数")
        lines.append("# TYPE dual_gateway_kv_transfer_failures counter")
        lines.append(f"dual_gateway_kv_transfer_failures {s.kv_transfer_failures}")
        lines.append("# HELP dual_gateway_pd_avg_latency_seconds P/D 平均延迟")
        lines.append("# TYPE dual_gateway_pd_avg_latency_seconds gauge")
        lines.append(f"dual_gateway_pd_avg_latency_seconds {s.pd_avg_latency}")

    # ─── Local Engine 指标 ───
    elif mode == "local_engine":
        lines.append("# HELP dual_gateway_local_requests 本地引擎请求数")
        lines.append("# TYPE dual_gateway_local_requests counter")
        lines.append(f"dual_gateway_local_requests {s.local_requests}")
        lines.append("# HELP dual_gateway_local_inferences 本地推理次数")
        lines.append("# TYPE dual_gateway_local_inferences counter")
        lines.append(f"dual_gateway_local_inferences {s.local_inferences}")
        lines.append("# HELP dual_gateway_local_failures 本地引擎失败次数")
        lines.append("# TYPE dual_gateway_local_failures counter")
        lines.append(f"dual_gateway_local_failures {s.local_failures}")
        lines.append("# HELP dual_gateway_bridge_transfers Hidden States 桥接传输次数")
        lines.append("# TYPE dual_gateway_bridge_transfers counter")
        lines.append(f"dual_gateway_bridge_transfers {s.bridge_transfers}")
        lines.append("# HELP dual_gateway_bridge_transfer_failures Hidden States 桥接传输失败次数")
        lines.append("# TYPE dual_gateway_bridge_transfer_failures counter")
        lines.append(f"dual_gateway_bridge_transfer_failures {s.bridge_transfer_failures}")
        lines.append("# HELP dual_gateway_local_gpu_memory_used 本地 GPU 显存使用(bytes)")
        lines.append("# TYPE dual_gateway_local_gpu_memory_used gauge")
        lines.append(f"dual_gateway_local_gpu_memory_used {s.local_gpu_memory_used}")
        lines.append("# HELP dual_gateway_local_avg_latency_seconds 本地引擎平均延迟")
        lines.append("# TYPE dual_gateway_local_avg_latency_seconds gauge")
        lines.append(f"dual_gateway_local_avg_latency_seconds {s.local_avg_latency}")

    return "\n".join(lines) + "\n"


@app.get("/v1/models", response_model=ModelListResponse)
async def list_models():
    """列出可用模型"""
    ids = [config.gateway.model_name]
    if config.gateway.mode == "parallel":
        ids += [m.name for m in config.models.small]
        if config.models.large:
            ids.append(config.models.large.name)
    elif config.gateway.mode == "speculative":
        sc = config.gateway.speculative
        ids += [sc.draft_model.name, sc.verify_model.name]
    elif config.gateway.mode == "prefill_decode":
        pc = config.gateway.prefill_decode
        ids += [pc.prefill_model.name, pc.decode_model.name]
    elif config.gateway.mode == "local_engine":
        ids.append(config.gateway.local_engine.model_path or "local")
    else:
        ids += [config.models.router.name, config.models.expert.name]
    return ModelListResponse(data=[ModelInfo(id=i) for i in ids])


@app.get("/v1/models/{model_id}", response_model=ModelInfo)
async def get_model(model_id: str):
    """获取模型信息"""
    valid = {config.gateway.model_name}
    if config.gateway.mode == "parallel":
        valid.update(m.name for m in config.models.small)
        if config.models.large:
            valid.add(config.models.large.name)
    elif config.gateway.mode == "speculative":
        sc = config.gateway.speculative
        valid.update({sc.draft_model.name, sc.verify_model.name})
    elif config.gateway.mode == "prefill_decode":
        pc = config.gateway.prefill_decode
        valid.update({pc.prefill_model.name, pc.decode_model.name})
    elif config.gateway.mode == "local_engine":
        valid.add(config.gateway.local_engine.model_path or "local")
    else:
        valid.update({config.models.router.name, config.models.expert.name})

    if model_id not in valid:
        raise HTTPException(status_code=404, detail="Model not found")

    return ModelInfo(id=model_id)


@app.post("/v1/chat/completions")
async def chat_completions(request: ChatCompletionRequest):
    """聊天补全"""
    # 验证消息
    if not request.messages:
        raise HTTPException(status_code=400, detail="Messages cannot be empty")

    try:
        if config.gateway.mode == "parallel":
            # 并发聚合模式：多个免费小模型 + 好大模型同时跑，聚合输出
            if request.stream:
                return StreamingResponse(
                    gateway.chat_completion_stream_parallel(request),
                    media_type="text/event-stream"
                )
            else:
                response = await gateway.chat_completion_parallel(request)
                return response

        elif config.gateway.mode == "speculative":
            # Speculative Decoding 模式：小模型 draft + 大模型 verify
            if request.stream:
                return StreamingResponse(
                    gateway.chat_completion_stream_speculative(request),
                    media_type="text/event-stream"
                )
            else:
                response = await gateway.chat_completion_speculative(request)
                return response

        elif config.gateway.mode == "prefill_decode":
            # Prefill-Decode 分离模式：大模型 Prefill + 小模型 Decode
            if request.stream:
                return StreamingResponse(
                    gateway.chat_completion_stream_prefill_decode(request),
                    media_type="text/event-stream"
                )
            else:
                response = await gateway.chat_completion_prefill_decode(request)
                return response

        elif config.gateway.mode == "local_engine":
            # 本地引擎直连模式：transformers / llama.cpp
            if request.stream:
                return StreamingResponse(
                    gateway.chat_completion_stream_local(request),
                    media_type="text/event-stream"
                )
            else:
                response = await gateway.chat_completion_local(request)
                return response

        # 串行模式（router 小模型判断是否升级到 expert 大模型）
        if request.stream:
            return StreamingResponse(
                gateway.chat_completion_stream(request),
                media_type="text/event-stream"
            )
        else:
            response = await gateway.chat_completion(request)
            return response

    except GatewayError as e:
        logging.error(f"Chat completion gateway error [{e.error_type}]: {e.message}")
        raise HTTPException(status_code=e.status_code, detail=e.to_dict())
    except Exception as e:
        logging.error(f"Chat completion error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ============ Web UI ============

@app.get("/", response_class=HTMLResponse)
async def root():
    """Web UI 首页"""
    html_path = Path(__file__).parent / "static" / "index.html"
    if html_path.exists():
        return HTMLResponse(content=html_path.read_text(encoding='utf-8'))
    return HTMLResponse(content=get_simple_ui_html())


@app.get("/ui", response_class=HTMLResponse)
async def ui():
    """Web UI 页面"""
    return await root()


def get_simple_ui_html() -> str:
    """获取简单的 UI HTML"""
    return """
<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Dual-Model Gateway</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
            color: #eee;
            min-height: 100vh;
            padding: 20px;
        }
        .container { max-width: 1200px; margin: 0 auto; }
        h1 {
            text-align: center;
            margin-bottom: 30px;
            color: #4ecca3;
        }
        .dashboard {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
            gap: 20px;
            margin-bottom: 30px;
        }
        .card {
            background: rgba(255,255,255,0.05);
            border-radius: 12px;
            padding: 20px;
            border: 1px solid rgba(255,255,255,0.1);
        }
        .card h2 {
            color: #4ecca3;
            margin-bottom: 15px;
            font-size: 18px;
        }
        .status-item {
            display: flex;
            justify-content: space-between;
            padding: 10px 0;
            border-bottom: 1px solid rgba(255,255,255,0.05);
        }
        .status-value { color: #4ecca3; font-weight: bold; }
        .status-dot {
            width: 10px;
            height: 10px;
            border-radius: 50%;
            display: inline-block;
            margin-right: 8px;
        }
        .status-dot.connected { background: #4ecca3; }
        .status-dot.disconnected { background: #e74c3c; }
        .logs {
            background: rgba(0,0,0,0.3);
            border-radius: 8px;
            padding: 15px;
            max-height: 400px;
            overflow-y: auto;
            font-family: monospace;
            font-size: 13px;
        }
        .log-entry {
            padding: 8px 0;
            border-bottom: 1px solid rgba(255,255,255,0.05);
        }
        .log-time { color: #888; margin-right: 10px; }
        .log-router { color: #3498db; }
        .log-expert { color: #e74c3c; }
        .chat-section {
            margin-top: 30px;
        }
        .model-selector {
            display: flex;
            gap: 10px;
            margin-bottom: 15px;
            flex-wrap: wrap;
        }
        .model-btn {
            padding: 10px 20px;
            border-radius: 8px;
            border: 1px solid rgba(255,255,255,0.2);
            background: rgba(255,255,255,0.05);
            color: #eee;
            cursor: pointer;
            transition: all 0.2s;
        }
        .model-btn:hover { background: rgba(255,255,255,0.1); }
        .model-btn.active {
            background: #4ecca3;
            color: #1a1a2e;
            border-color: #4ecca3;
        }
        .model-btn.auto { border-color: #4ecca3; }
        .model-btn.router { border-color: #3498db; }
        .model-btn.expert { border-color: #e74c3c; }
        .model-btn.auto.active { background: #4ecca3; }
        .model-btn.router.active { background: #3498db; }
        .model-btn.expert.active { background: #e74c3c; }
        .chat-input {
            width: 100%;
            padding: 15px;
            border-radius: 8px;
            border: 1px solid rgba(255,255,255,0.1);
            background: rgba(255,255,255,0.05);
            color: #eee;
            font-size: 16px;
            margin-bottom: 10px;
        }
        .chat-input:focus { outline: none; border-color: #4ecca3; }
        .btn {
            background: #4ecca3;
            color: #1a1a2e;
            border: none;
            padding: 12px 24px;
            border-radius: 8px;
            cursor: pointer;
            font-weight: bold;
        }
        .btn:hover { background: #3db892; }
        .chat-response {
            background: rgba(0,0,0,0.3);
            border-radius: 8px;
            padding: 15px;
            margin-top: 15px;
            min-height: 100px;
            white-space: pre-wrap;
        }
    </style>
</head>
<body>
    <div class="container">
        <h1>Dual-Model Gateway Dashboard</h1>

        <div class="dashboard">
            <div class="card">
                <h2>📊 系统状态</h2>
                <div class="status-item">
                    <span>Router 模型</span>
                    <span class="status-value" id="router-status">
                        <span class="status-dot disconnected"></span>检查中...
                    </span>
                </div>
                <div class="status-item">
                    <span>Expert 模型</span>
                    <span class="status-value" id="expert-status">
                        <span class="status-dot disconnected"></span>检查中...
                    </span>
                </div>
            </div>

            <div class="card">
                <h2>📈 统计信息</h2>
                <div class="status-item">
                    <span>总请求数</span>
                    <span class="status-value" id="total-requests">0</span>
                </div>
                <div class="status-item">
                    <span>Router 调用</span>
                    <span class="status-value" id="router-calls">0</span>
                </div>
                <div class="status-item">
                    <span>Expert 调用</span>
                    <span class="status-value" id="expert-calls">0</span>
                </div>
                <div class="status-item">
                    <span>运行时间</span>
                    <span class="status-value" id="uptime">0s</span>
                </div>
            </div>
        </div>

        <div class="card">
            <h2>💬 测试对话</h2>
            <div class="model-selector">
                <button class="model-btn auto active" onclick="selectModel('dual-model-gateway', this)">
                    🔄 自动调度 (推荐)
                </button>
                <button class="model-btn router" onclick="selectModel('qwen3.5-0.8b', this)">
                    🔹 Router 模型
                </button>
                <button class="model-btn expert" onclick="selectModel('vibethinker-3b-mlx', this)">
                    🔴 Expert 模型
                </button>
            </div>
            <input type="text" class="chat-input" id="chat-input"
                   placeholder="输入消息测试..." onkeypress="handleKeyPress(event)">
            <button class="btn" onclick="sendMessage()">发送</button>
            <div class="chat-response" id="chat-response">等待输入...</div>
        </div>

        <div class="card" style="margin-top: 20px;">
            <h2>📝 最近日志</h2>
            <div class="logs" id="logs">
                <div class="log-entry">系统启动中...</div>
            </div>
        </div>
    </div>

    <script>
        // 当前选择的模型
        let selectedModel = 'dual-model-gateway';

        function selectModel(model, btn) {
            selectedModel = model;
            // 更新按钮状态
            document.querySelectorAll('.model-btn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
        }

        async function checkHealth() {
            try {
                const res = await fetch('/health');
                const data = await res.json();

                const routerStatus = document.getElementById('router-status');
                const expertStatus = document.getElementById('expert-status');

                if (data.router_connected) {
                    routerStatus.innerHTML = '<span class="status-dot connected"></span>已连接';
                } else {
                    routerStatus.innerHTML = '<span class="status-dot disconnected"></span>未连接';
                }

                if (data.expert_connected) {
                    expertStatus.innerHTML = '<span class="status-dot connected"></span>已连接';
                } else {
                    expertStatus.innerHTML = '<span class="status-dot disconnected"></span>未连接';
                }
            } catch (e) {
                console.error('Health check failed:', e);
            }
        }

        async function updateStats() {
            try {
                const res = await fetch('/stats');
                const data = await res.json();

                document.getElementById('total-requests').textContent = data.total_requests;
                document.getElementById('router-calls').textContent = data.router_calls;
                document.getElementById('expert-calls').textContent = data.expert_calls;

                const uptime = Math.floor(data.uptime_seconds);
                const minutes = Math.floor(uptime / 60);
                const seconds = uptime % 60;
                document.getElementById('uptime').textContent =
                    minutes > 0 ? `${minutes}m ${seconds}s` : `${seconds}s`;
            } catch (e) {
                console.error('Stats update failed:', e);
            }
        }

        async function sendMessage() {
            const input = document.getElementById('chat-input');
            const response = document.getElementById('chat-response');
            const message = input.value.trim();

            if (!message) return;

            response.textContent = '思考中...';
            input.value = '';

            try {
                const res = await fetch('/v1/chat/completions', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        model: selectedModel,
                        messages: [{ role: 'user', content: message }],
                        stream: false
                    })
                });

                const data = await res.json();
                response.textContent = data.choices[0].message.content || '(无内容)';

                updateStats();
            } catch (e) {
                response.textContent = '错误: ' + e.message;
            }
        }

        function handleKeyPress(e) {
            if (e.key === 'Enter') sendMessage();
        }

        // 定期更新
        checkHealth();
        updateStats();
        setInterval(checkHealth, 5000);
        setInterval(updateStats, 3000);
    </script>
</body>
</html>
"""


# ============ 主入口 ============

if __name__ == "__main__":
    import uvicorn

    config = load_config()
    uvicorn.run(
        "main:app",
        host=config.server.host,
        port=config.server.port,
        reload=False,
        log_level="info",
        # ─── v4: 稳定性加固 ───
        # LM Studio CPU 推理单次 50-130s，默认 keep-alive 5s 会导致长推理连接被杀。
        # 设为 300s 确保长推理请求不会被 Uvicorn 主动断开。
        timeout_keep_alive=300,
        # 限制并发请求数，防止 LM Studio 排队导致连接堆积崩溃。
        limit_concurrency=10,
        # 每个 worker 处理 max_requests 后重启，防止内存泄漏累积。
        limit_max_requests=500,
    )
