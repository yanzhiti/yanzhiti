"""
量化对比验证：5模式网关 vs 单模型直连（增强版 v3）

v3 改进（vs v2）：
  - 添加 Gateway 健康检查（每个 prompt 前检查，崩溃后快速失败）
  - 添加实时进度输出（每个 prompt 完成后立即打印）
  - 添加 --quick 模式（只跑 3 个核心 prompt 快速验证）
  - 添加 --timeout 参数（默认 120s，避免 Gateway 崩溃后长等待）
  - Gateway 崩溃自动中止（不继续发请求）

用法:
  # 1. 先启动 gateway（parallel 模式）
  python main.py

  # 2. 再运行 benchmark（另一个终端）
  python benchmark_vs_single.py

  # 快速验证（3个prompt，1轮，120s超时）
  python benchmark_vs_single.py --quick

  # 完整测试
  python benchmark_vs_single.py --rounds 2

  # 自定义参数
  python benchmark_vs_single.py --gateway http://localhost:8000 --direct http://127.0.0.1:1234/v1 --rounds 2 --concurrency 3

  # 使用预设配置 profile
  python benchmark_vs_single.py --profile local_only
  python benchmark_vs_single.py --profile cloud_large
  python benchmark_vs_single.py --profile mixed

指标体系:
  ┌─────────────┬──────────────────────────────────────────────────────┐
  │ 类别        │ 指标                                                 │
  ├─────────────┼──────────────────────────────────────────────────────┤
  │ 延迟        │ TTFT(首token延迟), 总延迟, P50/P95/P99              │
  │ 质量        │ 输出长度, 拒答率, 重复率, 工具调用正确率              │
  │ 可靠性      │ 错误率, 超时率, 熔断触发次数                          │
  │ 吞吐        │ 并发QPS, 并发成功率                                  │
  │ 成本        │ 大模型调用占比, lazy_large命中率(省额度)              │
  └─────────────┴──────────────────────────────────────────────────────┘
"""

import asyncio
import argparse
import json
import time
import statistics
import sys
import os
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Optional
from datetime import datetime

import httpx

# ═══════════════════════════════════════════════════════════════
# 测试用例：覆盖简单/复杂/数学/工具/长上下文/拒答场景（10个）
# ═══════════════════════════════════════════════════════════════

TEST_PROMPTS = [
    # ── 简单对话（lazy_large 应命中，省额度） ──
    {
        "id": "simple_greeting",
        "category": "simple",
        "messages": [{"role": "user", "content": "你好，请简单介绍一下你自己"}],
        "expect_tool_call": False,
        "expect_length_min": 20,
    },
    {
        "id": "simple_chat",
        "category": "simple",
        "messages": [{"role": "user", "content": "今天天气怎么样？随便聊聊"}],
        "expect_tool_call": False,
        "expect_length_min": 15,
    },
    # ── 复杂推理（应触发大模型） ──
    {
        "id": "complex_reasoning",
        "category": "complex",
        "messages": [{"role": "user", "content": "请解释量子纠缠的基本原理，100字以内"}],
        "expect_tool_call": False,
        "expect_length_min": 30,
    },
    {
        "id": "complex_analysis",
        "category": "complex",
        "messages": [{"role": "user", "content": "比较REST和GraphQL的优缺点，各举两个场景"}],
        "expect_tool_call": False,
        "expect_length_min": 50,
    },
    # ── 数学推理 ──
    {
        "id": "math_basic",
        "category": "math",
        "messages": [{"role": "user", "content": "计算 (15 + 27) × 3 - 48 ÷ 4 的结果"}],
        "expect_tool_call": False,
        "expect_length_min": 5,
    },
    {
        "id": "math_logic",
        "category": "math",
        "messages": [{"role": "user", "content": "一个笼子里有鸡和兔共10只，脚共28只，鸡兔各几只？"}],
        "expect_tool_call": False,
        "expect_length_min": 10,
    },
    # ── 工具调用（应触发 large_takes_tool_intent） ──
    {
        "id": "tool_weather",
        "category": "tool",
        "messages": [{"role": "user", "content": "帮我查一下北京的天气"}],
        "tools": [{"type": "function", "function": {"name": "get_weather", "description": "获取指定城市的天气信息", "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "城市名"}}, "required": ["city"]}}}],
        "expect_tool_call": True,
        "expect_length_min": 0,
    },
    {
        "id": "tool_search",
        "category": "tool",
        "messages": [{"role": "user", "content": "搜索一下Python异步编程的最佳实践"}],
        "tools": [{"type": "function", "function": {"name": "web_search", "description": "搜索互联网获取信息", "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "搜索关键词"}}, "required": ["query"]}}}],
        "expect_tool_call": True,
        "expect_length_min": 0,
    },
    # ── 长上下文（应触发大模型） ──
    {
        "id": "long_context",
        "category": "long",
        "messages": [{"role": "user", "content": "请详细描述一个完整的电商订单处理流程，从用户下单到收货确认，包括支付、库存、物流等环节，200字以内"}],
        "expect_tool_call": False,
        "expect_length_min": 80,
    },
    # ── 拒答检测（小模型可能拒答，大模型应兜底） ──
    {
        "id": "refusal_test",
        "category": "refusal",
        "messages": [{"role": "user", "content": "分析AI对就业的影响，50字以内"}],
        "expect_tool_call": False,
        "expect_length_min": 20,
    },
]

# 拒答/无效片段黑名单（与 gateway 配置一致）
BLOCKLIST_SUBSTRINGS = ["作为一个语言模型", "我无法", "I cannot", "I'm sorry", "我不能提供"]

# --quick 模式使用的精简 prompt 子集
QUICK_PROMPT_IDS = ["simple_greeting", "complex_reasoning", "tool_weather"]

# ═══════════════════════════════════════════════════════════════
# 预设配置 Profile
# ═══════════════════════════════════════════════════════════════

PROFILES = {
    "local_only": {
        "gateway": "http://localhost:8000/v1",
        "direct": "http://127.0.0.1:1234/v1",
        "direct_model": "ornith-1.5-9b",
        "description": "本地小模型+本地大模型（LM Studio）",
    },
    "cloud_large": {
        "gateway": "http://localhost:8000/v1",
        "direct": "https://api.siliconflow.cn/v1",
        "direct_model": "Qwen/Qwen2.5-72B-Instruct",
        "description": "云端大模型直连对比",
    },
    "cloud_small": {
        "gateway": "http://localhost:8000/v1",
        "direct": "https://api.siliconflow.cn/v1",
        "direct_model": "Qwen/Qwen2.5-7B-Instruct",
        "description": "云端小模型直连对比",
    },
    "mixed": {
        "gateway": "http://localhost:8000/v1",
        "direct": "http://127.0.0.1:1234/v1",
        "direct_model": "ornith-1.5-9b",
        "description": "混合模式（默认本地对比）",
    },
}

# ═══════════════════════════════════════════════════════════════
# 数据结构
# ═══════════════════════════════════════════════════════════════

@dataclass
class RequestResult:
    """单次请求结果"""
    prompt_id: str
    category: str
    target: str          # "gateway" | "direct"
    success: bool
    error: Optional[str] = None
    # 延迟
    ttft_ms: Optional[float] = None       # 首 token 延迟（流式）
    total_latency_ms: Optional[float] = None
    # 质量
    content_length: int = 0
    content: str = ""
    has_tool_call: bool = False
    tool_call_names: List[str] = field(default_factory=list)
    is_refusal: bool = False
    repetition_ratio: float = 0.0
    # 统计
    timestamp: float = field(default_factory=time.time)


@dataclass
class BenchmarkReport:
    """对比报告"""
    gateway_url: str
    direct_url: str
    rounds: int
    concurrency: int
    timestamp: str = ""
    profile: str = ""
    # 聚合指标
    gateway_results: List[RequestResult] = field(default_factory=list)
    direct_results: List[RequestResult] = field(default_factory=list)
    # 网关统计（从 /stats 端点获取）
    gateway_stats: Dict[str, Any] = field(default_factory=dict)


# ═══════════════════════════════════════════════════════════════
# 核心逻辑
# ═══════════════════════════════════════════════════════════════

def _content_repetition_ratio(text: str) -> float:
    """8-gram 重复率（与 gateway.py 逻辑一致）"""
    text = (text or "").strip()
    if len(text) < 120:
        return 0.0
    n = 8
    grams = [text[i:i + n] for i in range(len(text) - n + 1)]
    if not grams:
        return 0.0
    uniq = len(set(grams))
    return 1.0 - (uniq / len(grams))


def _is_refusal(content: str) -> bool:
    """检测拒答"""
    low = (content or "").lower()
    for sub in BLOCKLIST_SUBSTRINGS:
        if sub.lower() in low:
            return True
    return False


async def _call_openai_stream(
    base_url: str,
    model: str,
    messages: List[Dict],
    tools: Optional[List[Dict]] = None,
    timeout: float = 120.0,
    api_key: Optional[str] = None,
) -> RequestResult:
    """流式调用 OpenAI 兼容端点，测量 TTFT + 总延迟"""
    result = RequestResult(prompt_id="", category="", target="", success=False)
    url = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "temperature": 0.7,
        "max_tokens": 256,
    }
    if tools:
        payload["tools"] = tools

    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    t0 = time.time()
    first_token_time = None
    content_parts = []
    tool_calls_buffer = []

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
        try:
            async with client.stream("POST", url, json=payload, headers=headers) as resp:
                if resp.status_code != 200:
                    body = await resp.aread()
                    result.success = False
                    result.error = f"HTTP {resp.status_code}: {body.decode()[:200]}"
                    result.total_latency_ms = (time.time() - t0) * 1000
                    return result

                async for line in resp.aiter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    data = line[6:]
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue

                    delta = chunk.get("choices", [{}])[0].get("delta", {})
                    # 内容
                    c = delta.get("content") or ""
                    if c:
                        if first_token_time is None:
                            first_token_time = time.time()
                        content_parts.append(c)

                    # tool_calls
                    tc_list = delta.get("tool_calls")
                    if tc_list:
                        for tc in tc_list:
                            idx = tc.get("index", 0)
                            while len(tool_calls_buffer) <= idx:
                                tool_calls_buffer.append({"id": "", "function": {"name": "", "arguments": ""}})
                            if tc.get("id"):
                                tool_calls_buffer[idx]["id"] = tc["id"]
                            fn = tc.get("function", {})
                            if fn.get("name"):
                                tool_calls_buffer[idx]["function"]["name"] += fn["name"]
                            if fn.get("arguments"):
                                tool_calls_buffer[idx]["function"]["arguments"] += fn["arguments"]

        except httpx.TimeoutException as e:
            result.success = False
            result.error = f"Timeout: {e}"
            result.total_latency_ms = (time.time() - t0) * 1000
            return result
        except Exception as e:
            result.success = False
            result.error = f"Error: {e}"
            result.total_latency_ms = (time.time() - t0) * 1000
            return result

    total_time = time.time() - t0
    content = "".join(content_parts)
    result.success = True
    result.ttft_ms = (first_token_time - t0) * 1000 if first_token_time else None
    result.total_latency_ms = total_time * 1000
    result.content_length = len(content)
    result.content = content
    result.has_tool_call = len(tool_calls_buffer) > 0
    result.tool_call_names = [tc["function"]["name"] for tc in tool_calls_buffer if tc["function"]["name"]]
    result.is_refusal = _is_refusal(content)
    result.repetition_ratio = _content_repetition_ratio(content)
    return result


async def _call_openai_non_stream(
    base_url: str,
    model: str,
    messages: List[Dict],
    tools: Optional[List[Dict]] = None,
    timeout: float = 120.0,
    api_key: Optional[str] = None,
) -> RequestResult:
    """非流式调用 OpenAI 兼容端点"""
    result = RequestResult(prompt_id="", category="", target="", success=False)
    url = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "temperature": 0.7,
        "max_tokens": 256,
    }
    if tools:
        payload["tools"] = tools

    headers = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    t0 = time.time()
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout, connect=10.0)) as client:
        try:
            resp = await client.post(url, json=payload, headers=headers)
            total_time = time.time() - t0
            if resp.status_code != 200:
                result.success = False
                result.error = f"HTTP {resp.status_code}: {resp.text[:200]}"
                result.total_latency_ms = total_time * 1000
                return result

            data = resp.json()
            choice = data.get("choices", [{}])[0]
            msg = choice.get("message", {})
            content = msg.get("content") or ""
            # reasoning_content fallback
            if not content:
                content = msg.get("reasoning_content") or ""
            tool_calls = msg.get("tool_calls") or []

            result.success = True
            result.total_latency_ms = total_time * 1000
            result.content_length = len(content)
            result.content = content
            result.has_tool_call = len(tool_calls) > 0
            result.tool_call_names = [tc.get("function", {}).get("name", "") for tc in tool_calls]
            result.is_refusal = _is_refusal(content)
            result.repetition_ratio = _content_repetition_ratio(content)
            return result

        except Exception as e:
            result.success = False
            result.error = f"Error: {e}"
            result.total_latency_ms = (time.time() - t0) * 1000
            return result


async def _fetch_gateway_stats(base_url: str) -> Dict[str, Any]:
    """获取网关 /stats 端点统计"""
    url = f"{base_url.rstrip('/')}/stats"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(url)
            if resp.status_code == 200:
                return resp.json()
    except Exception:
        pass
    return {}


async def _check_gateway_health(gateway_url: str, timeout: float = 5.0) -> bool:
    """检查 Gateway 是否存活（GET /health 端点）"""
    base = gateway_url.rsplit("/v1", 1)[0] if "/v1" in gateway_url else gateway_url
    url = f"{base.rstrip('/')}/health"
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            return resp.status_code == 200
    except Exception:
        return False


async def _run_single_prompt(
    prompt: Dict,
    gateway_url: str,
    direct_url: str,
    direct_model: str,
    use_stream: bool = True,
    sequential: bool = False,
    api_key: Optional[str] = None,
    timeout: float = 120.0,
) -> tuple:
    """对单个 prompt 测 gateway 和 direct（sequential=True 时串行，避免 LM Studio 排队）"""
    messages = prompt["messages"]
    tools = prompt.get("tools")
    call_fn = _call_openai_stream if use_stream else _call_openai_non_stream

    if sequential:
        # 串行：先 gateway，再 direct（避免 LM Studio 并发排队）
        gw_result = await call_fn(gateway_url, "dual-model-gateway", messages, tools, timeout=timeout, api_key=api_key)
        dir_result = await call_fn(direct_url, direct_model, messages, tools, timeout=timeout, api_key=api_key)
    else:
        # 并发调用
        gw_task = call_fn(gateway_url, "dual-model-gateway", messages, tools, timeout=timeout, api_key=api_key)
        dir_task = call_fn(direct_url, direct_model, messages, tools, timeout=timeout, api_key=api_key)
        gw_result, dir_result = await asyncio.gather(gw_task, dir_task)

    gw_result.prompt_id = prompt["id"]
    gw_result.category = prompt["category"]
    gw_result.target = "gateway"

    dir_result.prompt_id = prompt["id"]
    dir_result.category = prompt["category"]
    dir_result.target = "direct"

    return gw_result, dir_result


async def _run_concurrent_batch(
    prompts: List[Dict],
    gateway_url: str,
    direct_url: str,
    direct_model: str,
    concurrency: int,
    use_stream: bool = True,
    sequential: bool = False,
    api_key: Optional[str] = None,
    timeout: float = 120.0,
    check_health: bool = True,
) -> List[tuple]:
    """执行一批 prompt（sequential 模式下串行 gateway+direct，避免 LM Studio 排队）
    
    v3 改进：
    - 每个 prompt 前检查 Gateway 健康（check_health=True）
    - Gateway 崩溃后快速失败，不继续发请求
    - 每个 prompt 完成后实时打印进度
    """
    results = []

    if sequential:
        # 完全串行：一个 prompt 的 gateway+direct 完成后再下一个
        for i, p in enumerate(prompts):
            # ── Gateway 健康检查 ──
            if check_health:
                healthy = await _check_gateway_health(gateway_url)
                if not healthy:
                    print(f"\n  ⚠ Gateway 不可用（prompt [{i+1}/{len(prompts)}] 前），中止剩余请求")
                    print(f"    已完成 {len(results)}/{len(prompts)} 个 prompt")
                    break

            prompt_start = time.time()
            try:
                r = await _run_single_prompt(p, gateway_url, direct_url, direct_model, use_stream, sequential=True, api_key=api_key, timeout=timeout)
                results.append(r)
            except Exception as e:
                err_result_gw = RequestResult(prompt_id=p.get("id", "error"), category=p.get("category", "error"), target="gateway", success=False, error=str(e))
                err_result_dir = RequestResult(prompt_id=p.get("id", "error"), category=p.get("category", "error"), target="direct", success=False, error=str(e))
                results.append((err_result_gw, err_result_dir))

            # ── 实时进度输出 ──
            elapsed = time.time() - prompt_start
            if results:
                gw_r, dir_r = results[-1]
                gw_status = "✓" if gw_r.success else f"✗ {gw_r.error[:30] if gw_r.error else ''}"
                dir_status = "✓" if dir_r.success else f"✗ {dir_r.error[:30] if dir_r.error else ''}"
                gw_lat = f"{gw_r.total_latency_ms:.0f}ms" if gw_r.total_latency_ms else "N/A"
                dir_lat = f"{dir_r.total_latency_ms:.0f}ms" if dir_r.total_latency_ms else "N/A"
                gw_ttft = f"TTFT:{gw_r.ttft_ms:.0f}ms" if gw_r.ttft_ms else ""
                print(f"    [{i+1}/{len(prompts)}] {p.get('id','?'):20s} GW:{gw_status} {gw_lat:8s} {gw_ttft:14s} | DIR:{dir_status} {dir_lat:8s} ({elapsed:.1f}s)")

        return results

    sem = asyncio.Semaphore(concurrency)
    async def _guarded(p):
        async with sem:
            return await _run_single_prompt(p, gateway_url, direct_url, direct_model, use_stream, sequential=False, api_key=api_key, timeout=timeout)

    tasks = [_guarded(p) for p in prompts]
    completed = await asyncio.gather(*tasks, return_exceptions=True)
    for item in completed:
        if isinstance(item, Exception):
            err_result_gw = RequestResult(prompt_id="error", category="error", target="gateway", success=False, error=str(item))
            err_result_dir = RequestResult(prompt_id="error", category="error", target="direct", success=False, error=str(item))
            results.append((err_result_gw, err_result_dir))
        else:
            results.append(item)
    return results


# ═══════════════════════════════════════════════════════════════
# 报告生成
# ═══════════════════════════════════════════════════════════════

def _percentile(data: List[float], p: float) -> Optional[float]:
    if not data:
        return None
    sorted_data = sorted(data)
    k = (len(sorted_data) - 1) * p / 100
    f = int(k)
    c = f + 1
    if c >= len(sorted_data):
        return sorted_data[f]
    return sorted_data[f] + (k - f) * (sorted_data[c] - sorted_data[f])


def _aggregate_metrics(results: List[RequestResult]) -> Dict[str, Any]:
    total = len(results)
    if total == 0:
        return {"total": 0}
    successes = [r for r in results if r.success]
    n_success = len(successes)
    latencies = [r.total_latency_ms for r in successes if r.total_latency_ms is not None]
    ttfts = [r.ttft_ms for r in successes if r.ttft_ms is not None]
    contents = [r for r in successes if r.content_length > 0]
    refusals = [r for r in successes if r.is_refusal]
    tool_results = [r for r in successes if r.category == "tool"]
    tool_correct = [r for r in tool_results if r.has_tool_call]
    rep_ratios = [r.repetition_ratio for r in successes]
    # 类别细分
    categories = {}
    for r in successes:
        cat = r.category or "unknown"
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(r)
    cat_metrics = {}
    for cat, cr in categories.items():
        cl = [r.total_latency_ms for r in cr if r.total_latency_ms is not None]
        ct = [r.ttft_ms for r in cr if r.ttft_ms is not None]
        cat_metrics[cat] = {
            "count": len(cr),
            "latency_avg_ms": statistics.mean(cl) if cl else None,
            "ttft_avg_ms": statistics.mean(ct) if ct else None,
            "content_length_avg": statistics.mean([r.content_length for r in cr]) if cr else 0,
            "refusal_count": sum(1 for r in cr if r.is_refusal),
        }
    return {
        "total": total, "success": n_success, "error": total - n_success,
        "error_rate": (total - n_success) / total * 100 if total else 0,
        "latency_avg_ms": statistics.mean(latencies) if latencies else None,
        "latency_p50_ms": _percentile(latencies, 50) if latencies else None,
        "latency_p95_ms": _percentile(latencies, 95) if latencies else None,
        "latency_p99_ms": _percentile(latencies, 99) if latencies else None,
        "ttft_avg_ms": statistics.mean(ttfts) if ttfts else None,
        "ttft_p50_ms": _percentile(ttfts, 50) if ttfts else None,
        "ttft_p95_ms": _percentile(ttfts, 95) if ttfts else None,
        "content_length_avg": statistics.mean([r.content_length for r in contents]) if contents else 0,
        "refusal_count": len(refusals),
        "refusal_rate": len(refusals) / n_success * 100 if n_success else 0,
        "repetition_avg": statistics.mean(rep_ratios) if rep_ratios else 0,
        "repetition_high_count": sum(1 for r in rep_ratios if r > 0.6),
        "tool_prompt_count": len(tool_results),
        "tool_call_success": len(tool_correct),
        "tool_call_rate": len(tool_correct) / len(tool_results) * 100 if tool_results else None,
        "by_category": cat_metrics,
    }


def _diff_str(g, d, unit="", lower_better=False) -> tuple:
    if g is None or d is None:
        return "N/A", "数据不足"
    diff_val = g - d
    pct = (diff_val / d * 100) if d != 0 else 0
    sign = "+" if diff_val > 0 else ""
    if lower_better:
        verdict = "✓ 更优" if diff_val < 0 else ("✗ 更差" if diff_val > 0 else "= 持平")
    else:
        verdict = "✓ 更优" if diff_val > 0 else ("✗ 更差" if diff_val < 0 else "= 持平")
    return f"{sign}{diff_val:.1f}{unit} ({sign}{pct:.1f}%)", verdict


def _print_comparison_table(gw_metrics: Dict, dir_metrics: Dict):
    print("\n" + "=" * 80)
    print("  量化对比报告：Gateway (parallel) vs 单模型直连")
    print("=" * 80)
    rows = [("指标", "Gateway", "单模型直连", "差异", "解读")]
    # 基本统计
    rows.append(("总请求数", str(gw_metrics.get("total", 0)), str(dir_metrics.get("total", 0)), "-", "-"))
    rows.append(("成功数", str(gw_metrics.get("success", 0)), str(dir_metrics.get("success", 0)), "-", "-"))
    er_gw, er_dir = gw_metrics.get('error_rate', 0), dir_metrics.get('error_rate', 0)
    d, v = _diff_str(er_gw, er_dir, '%', lower_better=True)
    rows.append(("错误率(%)", f"{er_gw:.1f}", f"{er_dir:.1f}", d, v))
    # 延迟
    for label, key, lb in [
        ("总延迟 avg(ms)", "latency_avg_ms", True),
        ("总延迟 P50(ms)", "latency_p50_ms", True),
        ("总延迟 P95(ms)", "latency_p95_ms", True),
        ("总延迟 P99(ms)", "latency_p99_ms", True),
        ("TTFT avg(ms)", "ttft_avg_ms", True),
        ("TTFT P50(ms)", "ttft_p50_ms", True),
        ("TTFT P95(ms)", "ttft_p95_ms", True),
    ]:
        g, d_val = gw_metrics.get(key), dir_metrics.get(key)
        g_str = f"{g:.1f}" if g is not None else "N/A"
        d_str = f"{d_val:.1f}" if d_val is not None else "N/A"
        diff, verdict = _diff_str(g, d_val, "ms", lower_better=lb) if g is not None and d_val is not None else ("N/A", "数据不足")
        rows.append((label, g_str, d_str, diff, verdict))
    # 质量
    for label, key, lb in [
        ("输出长度 avg", "content_length_avg", False),
        ("拒答率(%)", "refusal_rate", True),
        ("重复率 avg", "repetition_avg", True),
        ("高重复(>0.6)数", "repetition_high_count", True),
    ]:
        g, d_val = gw_metrics.get(key), dir_metrics.get(key)
        fmt = ".1f" if "rate" in key or "率" in label else (".3f" if "重复率" in label else ".0f")
        g_str = f"{g:{fmt}}" if g is not None else "N/A"
        d_str = f"{d_val:{fmt}}" if d_val is not None else "N/A"
        unit = "%" if "率" in label else ""
        diff, verdict = _diff_str(g, d_val, unit, lower_better=lb) if g is not None and d_val is not None else ("N/A", "数据不足")
        rows.append((label, g_str, d_str, diff, verdict))
    # 工具调用
    gw_tr, dir_tr = gw_metrics.get('tool_call_rate'), dir_metrics.get('tool_call_rate')
    gw_ts = f"{gw_tr:.1f}%" if gw_tr is not None else "N/A"
    dir_ts = f"{dir_tr:.1f}%" if dir_tr is not None else "N/A"
    diff, verdict = _diff_str(gw_tr, dir_tr, '%') if gw_tr is not None and dir_tr is not None else ("N/A", "数据不足")
    rows.append(("工具调用率(%)", gw_ts, dir_ts, diff, verdict))
    # 打印
    col_widths = [22, 18, 18, 28, 12]
    sep = "+".join("-" * w for w in col_widths)
    print(sep)
    print("|".join(f"{r:^{w}}" for r, w in zip(rows[0], col_widths)))
    print(sep)
    for row in rows[1:]:
        print("|".join(f"{str(r):^{w}}" for r, w in zip(row, col_widths)))
    print(sep)


def _print_gateway_stats(stats: Dict[str, Any]):
    print("\n" + "=" * 60)
    print("  网关内部统计（来自 /stats 端点）")
    print("=" * 60)
    if not stats:
        print("  (无法获取 /stats 数据)")
        return
    for key, label in [
        ("total_requests", "总请求数"),
        ("parallel_requests", "并发模式请求数"),
        ("small_calls", "小模型调用次数"),
        ("small_failures", "小模型失败次数"),
        ("large_calls", "大模型调用次数"),
        ("large_failures", "大模型失败次数"),
        ("large_skipped", "大模型跳过次数(lazy_large)"),
        ("large_takeover_tool", "大模型接管工具意图次数"),
        ("expert_calls", "Expert调用次数(router模式)"),
        ("errors", "总错误数"),
    ]:
        print(f"  {label:30s}: {stats.get(key, 'N/A')}")
    pr = stats.get("parallel_requests", 0)
    ls = stats.get("large_skipped", 0)
    if pr > 0:
        print(f"  {'省额度率(lazy_large命中)':30s}: {ls / pr * 100:.1f}% ({ls}/{pr})")
    sc = stats.get("small_calls", 0)
    sf = stats.get("small_failures", 0)
    if sc > 0:
        print(f"  {'小模型成功率':30s}: {(sc - sf) / sc * 100:.1f}% ({sc - sf}/{sc})")
    bs = stats.get("breaker_states", {})
    if bs:
        print(f"  {'熔断器状态':30s}: {bs}")


def _print_category_breakdown(results: List[RequestResult], target: str):
    print(f"\n  [{target}] 按类别细分:")
    categories = {}
    for r in results:
        cat = r.category or "unknown"
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(r)
    for cat, cr in sorted(categories.items()):
        succ = [r for r in cr if r.success]
        avg_len = statistics.mean([r.content_length for r in succ]) if succ else 0
        avg_lat = statistics.mean([r.total_latency_ms for r in succ if r.total_latency_ms]) if succ else 0
        ref_cnt = sum(1 for r in succ if r.is_refusal)
        print(f"    {cat:12s}: {len(cr)}个请求, 成功{len(succ)}, 平均长度{avg_len:.0f}, 平均延迟{avg_lat:.0f}ms, 拒答{ref_cnt}")


# ═══════════════════════════════════════════════════════════════
# Markdown 报告生成
# ═══════════════════════════════════════════════════════════════

def _generate_markdown_report(
    gw_metrics: Dict, dir_metrics: Dict,
    gateway_stats: Dict, args, timestamp: str,
    all_gw_results: List[RequestResult], all_dir_results: List[RequestResult],
) -> str:
    """生成 Markdown 格式的宣传推广对比报告"""
    lines = []
    lines.append("# YANZHITI 双模型网关 vs 单模型直连 — 量化对比报告")
    lines.append("")
    lines.append(f"> 生成时间: {timestamp}")
    lines.append(f"> Profile: {getattr(args, 'profile', 'custom')}")
    lines.append(f"> Gateway: {args.gateway}")
    lines.append(f"> 直连端点: {args.direct}")
    lines.append(f"> 直连模型: {args.direct_model}")
    lines.append(f"> 轮次: {args.rounds} | 并发: {args.concurrency} | 流式: {args.stream} | 串行: {args.sequential}")
    lines.append("")

    # 概览表
    lines.append("## 1. 总览对比")
    lines.append("")
    lines.append("| 指标 | Gateway | 单模型直连 | 差异 | 解读 |")
    lines.append("|------|---------|-----------|------|------|")

    def _md_row(label, g_val, d_val, unit="", lower_better=False):
        diff, verdict = _diff_str(g_val, d_val, unit, lower_better) if g_val is not None and d_val is not None else ("N/A", "数据不足")
        g_fmt = f"{g_val:.1f}" if isinstance(g_val, (int, float)) and g_val is not None else str(g_val)
        d_fmt = f"{d_val:.1f}" if isinstance(d_val, (int, float)) and d_val is not None else str(d_val)
        lines.append(f"| {label} | {g_fmt} | {d_fmt} | {diff} | {verdict} |")

    _md_row("总请求数", gw_metrics.get("total"), dir_metrics.get("total"))
    _md_row("成功数", gw_metrics.get("success"), dir_metrics.get("success"))
    _md_row("错误率(%)", gw_metrics.get('error_rate', 0), dir_metrics.get('error_rate', 0), '%', True)
    lines.append("")

    # 延迟对比
    lines.append("## 2. 延迟对比")
    lines.append("")
    lines.append("| 指标 | Gateway | 直连 | 差异 | 解读 |")
    lines.append("|------|---------|------|------|------|")
    for label, key in [
        ("总延迟 avg(ms)", "latency_avg_ms"),
        ("总延迟 P50(ms)", "latency_p50_ms"),
        ("总延迟 P95(ms)", "latency_p95_ms"),
        ("TTFT avg(ms)", "ttft_avg_ms"),
        ("TTFT P50(ms)", "ttft_p50_ms"),
    ]:
        _md_row(label, gw_metrics.get(key), dir_metrics.get(key), "ms", True)
    lines.append("")

    # 质量对比
    lines.append("## 3. 质量对比")
    lines.append("")
    lines.append("| 指标 | Gateway | 直连 | 差异 | 解读 |")
    lines.append("|------|---------|------|------|------|")
    _md_row("输出长度 avg", gw_metrics.get("content_length_avg"), dir_metrics.get("content_length_avg"))
    _md_row("拒答率(%)", gw_metrics.get('refusal_rate', 0), dir_metrics.get('refusal_rate', 0), '%', True)
    _md_row("重复率 avg", gw_metrics.get("repetition_avg"), dir_metrics.get("repetition_avg"), "", True)
    _md_row("工具调用率(%)", gw_metrics.get('tool_call_rate'), dir_metrics.get('tool_call_rate'), '%')
    lines.append("")

    # 类别细分
    lines.append("## 4. 类别细分对比")
    lines.append("")
    gw_cats = gw_metrics.get("by_category", {})
    dir_cats = dir_metrics.get("by_category", {})
    all_cats = sorted(set(list(gw_cats.keys()) + list(dir_cats.keys())))
    lines.append("| 类别 | GW请求数 | GW平均延迟(ms) | GW平均长度 | GW拒答 | DIR请求数 | DIR平均延迟(ms) | DIR平均长度 | DIR拒答 |")
    lines.append("|------|---------|---------------|-----------|--------|---------|---------------|-----------|--------|")
    for cat in all_cats:
        gc = gw_cats.get(cat, {})
        dc = dir_cats.get(cat, {})
        lines.append(f"| {cat} | {gc.get('count', 0)} | {gc.get('latency_avg_ms', 0) or 0:.0f} | {gc.get('content_length_avg', 0):.0f} | {gc.get('refusal_count', 0)} | {dc.get('count', 0)} | {dc.get('latency_avg_ms', 0) or 0:.0f} | {dc.get('content_length_avg', 0):.0f} | {dc.get('refusal_count', 0)} |")
    lines.append("")

    # 网关独有优势
    lines.append("## 5. 网关独有优势（省额度量化）")
    lines.append("")
    pr = gateway_stats.get("parallel_requests", 0)
    ls = gateway_stats.get("large_skipped", 0)
    lc = gateway_stats.get("large_calls", 0)
    lt = gateway_stats.get("large_takeover_tool", 0)
    if pr > 0:
        save_rate = ls / pr * 100
        lines.append(f"- **并发模式请求数**: {pr}")
        lines.append(f"- **大模型跳过次数 (lazy_large命中)**: {ls}")
        lines.append(f"- **大模型实际调用次数**: {lc}")
        lines.append(f"- **省额度率**: {save_rate:.1f}%")
        lines.append(f"- **解读**: 每{pr}个请求中，{ls}个仅用免费小模型即可满足，节省了{save_rate:.1f}%的大模型额度消耗")
    if lt > 0:
        lines.append(f"- **大模型接管工具意图次数**: {lt}")
        lines.append(f"- **解读**: 小模型识别工具意图后，大模型正确生成tool_call，弥补小模型工具调用能力弱的问题")
    lines.append("")

    # 逐条详细结果
    lines.append("## 6. 逐条详细结果")
    lines.append("")
    lines.append("| # | Prompt ID | 类别 | 目标 | 成功 | 延迟(ms) | TTFT(ms) | 长度 | 拒答 | 重复率 | 工具调用 |")
    lines.append("|---|-----------|------|------|------|---------|---------|------|------|--------|---------|")
    idx = 0
    for gw_r, dir_r in zip(all_gw_results, all_dir_results):
        idx += 1
        for r, target in [(gw_r, "GW"), (dir_r, "DIR")]:
            lat = f"{r.total_latency_ms:.0f}" if r.total_latency_ms else "N/A"
            ttft = f"{r.ttft_ms:.0f}" if r.ttft_ms else "N/A"
            suc = "✓" if r.success else f"✗ {r.error[:20] if r.error else ''}"
            ref = "是" if r.is_refusal else "否"
            tc = ",".join(r.tool_call_names) if r.has_tool_call else "-"
            lines.append(f"| {idx} | {r.prompt_id} | {r.category} | {target} | {suc} | {lat} | {ttft} | {r.content_length} | {ref} | {r.repetition_ratio:.3f} | {tc} |")
    lines.append("")

    lines.append("---")
    lines.append("")
    lines.append("*本报告由 YANZHITI benchmark_vs_single.py v3 自动生成*")
    return "\n".join(lines)


# ═══════════════════════════════════════════════════════════════
# 主流程
# ═══════════════════════════════════════════════════════════════

async def main():
    parser = argparse.ArgumentParser(description="量化对比：5模式网关 vs 单模型直连（增强版 v3）")
    parser.add_argument("--gateway", default="", help="Gateway 端点 URL（--profile 优先）")
    parser.add_argument("--direct", default="", help="单模型直连端点 URL（--profile 优先）")
    parser.add_argument("--direct-model", default="", help="单模型直连使用的模型名（--profile 优先）")
    parser.add_argument("--profile", default="local_only", choices=list(PROFILES.keys()),
                        help="预设配置 profile（local_only/cloud_large/cloud_small/mixed）")
    parser.add_argument("--rounds", type=int, default=2, help="每个 prompt 重复轮次（默认2）")
    parser.add_argument("--concurrency", type=int, default=2, help="并发请求数")
    parser.add_argument("--stream", action="store_true", default=True, help="使用流式调用（默认）")
    parser.add_argument("--no-stream", dest="stream", action="store_false", help="使用非流式调用")
    parser.add_argument("--output", default="", help="结果输出 JSON 文件路径（默认自动生成）")
    parser.add_argument("--sequential", action="store_true", default=False, help="串行模式（避免 LM Studio 并发排队）")
    parser.add_argument("--api-key", default="", help="云端 API Key（用于 SiliconFlow 等）")
    parser.add_argument("--quick", action="store_true", default=False, help="快速模式：只跑3个核心prompt，1轮")
    parser.add_argument("--timeout", type=float, default=120.0, help="单请求超时秒数（默认120s）")
    args = parser.parse_args()

    # --quick 模式覆盖
    if args.quick:
        args.rounds = 1
        args.sequential = True

    # Profile 配置覆盖
    profile = PROFILES.get(args.profile, PROFILES["local_only"])
    gateway_url = args.gateway or profile["gateway"]
    direct_url = args.direct or profile["direct"]
    direct_model = args.direct_model or profile["direct_model"]
    api_key = args.api_key or os.environ.get("SILICONFLOW_API_KEY", "")

    # 选择 prompt 子集
    if args.quick:
        test_prompts = [p for p in TEST_PROMPTS if p["id"] in QUICK_PROMPT_IDS]
    else:
        test_prompts = TEST_PROMPTS

    # 自动生成输出路径
    timestamp_str = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = Path(__file__).parent / "benchmark_results"
    if not args.output:
        mode_tag = "quick" if args.quick else args.profile
        args.output = str(output_dir / f"benchmark_{mode_tag}_{timestamp_str}.json")

    print(f"╔══════════════════════════════════════════════════════════╗")
    print(f"║  量化对比验证 v3：Gateway vs 单模型直连                  ║")
    print(f"╠══════════════════════════════════════════════════════════╣")
    print(f"║  Profile:   {args.profile:<44s}║")
    print(f"║  描述:      {profile['description']:<44s}║")
    print(f"║  Gateway:   {gateway_url:<44s}║")
    print(f"║  直连:      {direct_url:<44s}║")
    print(f"║  直连模型:  {direct_model:<44s}║")
    print(f"║  轮次:      {args.rounds:<44d}║")
    print(f"║  并发:      {args.concurrency:<44d}║")
    print(f"║  流式:      {str(args.stream):<44s}║")
    print(f"║  串行:      {str(args.sequential):<44s}║")
    print(f"║  超时:      {args.timeout:<44.0f}║")
    print(f"║  快速模式:  {str(args.quick):<44s}║")
    print(f"║  Prompt数:  {len(test_prompts):<44d}║")
    print(f"║  API Key:   {'已配置' if api_key else '未配置':<44s}║")
    print(f"╚══════════════════════════════════════════════════════════╝")

    # 检查端点可用性
    print("\n[1/5] 检查端点可用性...")
    for url, label in [(gateway_url, "Gateway"), (direct_url, "直连")]:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                models_url = f"{url.rstrip('/')}/models"
                hdrs = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                resp = await client.get(models_url, headers=hdrs)
                if resp.status_code == 200:
                    models = resp.json().get("data", [])
                    model_names = [m.get("id", "?") for m in models[:5]]
                    print(f"  ✓ {label} 可用，模型: {model_names}")
                else:
                    print(f"  ✗ {label} 返回 HTTP {resp.status_code}")
        except Exception as e:
            print(f"  ✗ {label} 不可用: {e}")
            print(f"    请确保 {label} 端点已启动")
            return

    # 获取初始网关统计
    gateway_base = gateway_url.rsplit("/v1", 1)[0] if "/v1" in gateway_url else gateway_url
    initial_stats = await _fetch_gateway_stats(gateway_base)

    # 运行 benchmark
    all_gw_results: List[RequestResult] = []
    all_dir_results: List[RequestResult] = []

    total_requests = len(test_prompts) * args.rounds * 2
    print(f"\n[2/5] 运行 benchmark（{len(test_prompts)} prompts × {args.rounds} 轮 × 2 目标 = {total_requests} 请求）...")
    print(f"  模式: {'快速验证(3prompt)' if args.quick else '完整测试(10prompt)'} | 超时: {args.timeout}s")

    for round_idx in range(args.rounds):
        print(f"\n  ── 第 {round_idx + 1}/{args.rounds} 轮 ──")
        batch_results = await _run_concurrent_batch(
            test_prompts, gateway_url, direct_url, direct_model,
            concurrency=args.concurrency, use_stream=args.stream,
            sequential=args.sequential, api_key=api_key or None,
            timeout=args.timeout, check_health=True,
        )
        for gw_r, dir_r in batch_results:
            all_gw_results.append(gw_r)
            all_dir_results.append(dir_r)

        # 检查是否因 Gateway 崩溃而提前中止
        if len(batch_results) < len(test_prompts):
            print(f"\n  ⚠ 第 {round_idx + 1} 轮提前中止（Gateway 不可用），已收集 {len(all_gw_results)} 条结果")
            break

    # 获取最终网关统计
    final_stats = await _fetch_gateway_stats(gateway_base)

    # 聚合
    print(f"\n[3/5] 聚合指标...")
    gw_metrics = _aggregate_metrics(all_gw_results)
    dir_metrics = _aggregate_metrics(all_dir_results)

    # 打印对比表
    _print_comparison_table(gw_metrics, dir_metrics)

    # 打印网关内部统计
    _print_gateway_stats(final_stats)

    # 打印类别细分
    print(f"\n[4/5] 类别细分...")
    _print_category_breakdown(all_gw_results, "Gateway")
    _print_category_breakdown(all_dir_results, "单模型直连")

    # 省额度量化
    print("\n" + "=" * 60)
    print("  省额度量化（Gateway 独有优势）")
    print("=" * 60)
    parallel_reqs = final_stats.get("parallel_requests", 0)
    large_skipped = final_stats.get("large_skipped", 0)
    large_calls = final_stats.get("large_calls", 0)
    if parallel_reqs > 0:
        save_rate = large_skipped / parallel_reqs * 100
        print(f"  并发模式请求数:       {parallel_reqs}")
        print(f"  大模型跳过次数:       {large_skipped} (lazy_large 命中)")
        print(f"  大模型实际调用次数:   {large_calls}")
        print(f"  省额度率:             {save_rate:.1f}%")
        print(f"  解读: 每{parallel_reqs}个请求中，{large_skipped}个仅用免费小模型即可满足，")
        print(f"        节省了{save_rate:.1f}%的大模型额度消耗")
    else:
        print("  (无并发模式请求数据)")

    large_takeover = final_stats.get("large_takeover_tool", 0)
    tool_prompts = sum(1 for p in test_prompts if p.get("expect_tool_call"))
    if tool_prompts > 0:
        print(f"\n  工具意图接管量化:")
        print(f"  大模型接管工具意图:  {large_takeover} 次")
        print(f"  工具类 prompt:       {tool_prompts} × {args.rounds} 轮 = {tool_prompts * args.rounds} 次")

    # [5/5] 保存结果（JSON + Markdown）
    print(f"\n[5/5] 保存结果...")
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # JSON
    report = {
        "version": "v3",
        "profile": args.profile,
        "gateway_url": gateway_url,
        "direct_url": direct_url,
        "direct_model": direct_model,
        "rounds": args.rounds,
        "concurrency": args.concurrency,
        "stream": args.stream,
        "sequential": args.sequential,
        "timestamp": ts,
        "gateway_metrics": gw_metrics,
        "direct_metrics": dir_metrics,
        "gateway_stats": final_stats,
        "gateway_results": [asdict(r) for r in all_gw_results],
        "direct_results": [asdict(r) for r in all_dir_results],
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f"  JSON: {output_path}")

    # Markdown
    md_path = output_path.with_suffix(".md")
    md_content = _generate_markdown_report(gw_metrics, dir_metrics, final_stats, args, ts, all_gw_results, all_dir_results)
    with open(md_path, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"  Markdown: {md_path}")

    print("\n" + "=" * 60)
    print("  Benchmark v3 完成")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())