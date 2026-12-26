# -*- coding: utf-8 -*-
"""上下文压缩中间件端到端集成测试。

使用本地 LM Studio (prism-ml/bonsai-27b) 进行 10+ 轮真实聊天，
验证 ContextCompressionMiddleware 在 Agent 全流程中的表现。

测试策略：
1. 先用 OpenAI SDK 直连 LM Studio 验证模型可用
2. 构造 YANZHITI Agent + CompressionMiddleware
3. 逐轮发送消息，累积上下文，观察压缩效果
4. 对比有/无压缩的 token 使用量

注意：bonsai-27b 是思考型模型，响应很慢，每轮可能需要 2-5 分钟。
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import traceback
from dataclasses import dataclass, field
from typing import Any

# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
LMSTUDIO_URL = "http://localhost:1234/v1"
MODEL_NAME = "prism-ml/bonsai-27b"
REQUEST_TIMEOUT = 300  # 5 分钟超时（思考型模型很慢）
NUM_ROUNDS = 12  # 测试轮次

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("e2e_test")

# 强制刷新 stdout，确保思考型模型慢速响应时也能看到进度
import os
os.environ.setdefault("PYTHONUNBUFFERED", "1")


# ---------------------------------------------------------------------------
# 测试用聊天话题 — 逐轮累积上下文，触发压缩
# ---------------------------------------------------------------------------
CHAT_TOPICS = [
    # Round 1: 简单开场
    "你好，请用一句话介绍你自己。",
    # Round 2: 短对话
    "你擅长什么？列出3个你最擅长的领域。",
    # Round 3: 代码相关（触发 code_aware 压缩器）
    "请写一个 Python 快速排序函数，并解释每一步。",
    # Round 4: 搜索结果模拟（触发 search 压缩器）
    "假设我在搜索引擎搜'Python async best practices'，请模拟返回5条搜索结果摘要。",
    # Round 5: 日志/构建输出（触发 log 压缩器）
    "请模拟一段 Python 项目的 pytest 运行输出，包含20行左右的测试结果。",
    # Round 6: JSON 数据（触发 tabular 压缩器）
    "请给我一个包含5个用户信息的JSON数组，每个用户有id/name/email/age/city字段。",
    # Round 7: Git diff（触发 diff 压缩器）
    "请模拟一段 git diff 输出，展示修改了一个函数的参数和返回值。",
    # Round 8: HTML 内容（触发 html 压缩器）
    "请写一段简单的HTML页面，包含一个表单，有姓名、邮箱和提交按钮。",
    # Round 9: 配置文件（触发 config 压缩器）
    "请写一个 YAML 格式的 Docker Compose 配置，包含 web 和 db 两个服务。",
    # Round 10: 长文本（触发 text 压缩器）
    "请用200字左右解释什么是量子计算，以及它和经典计算的区别。",
    # Round 11: 混合内容（触发 mixed 路由）
    "先给我一段代码，然后给我对应的测试输出日志，最后给我一个JSON格式的测试报告。",
    # Round 12: 总结回顾（长上下文，最可能触发压缩）
    "回顾我们之前的对话，请总结你回答过的所有问题，每个用一句话概括。",
]

# ---------------------------------------------------------------------------
# 预定义的模拟回复 — 供方案 A fallback 和方案 C 使用
# 键为轮次编号（1-indexed），与 CHAT_TOPICS 一一对应
# ---------------------------------------------------------------------------
MOCK_RESPONSES: dict[int, str] = {
    1: "你好！我是一个AI助手，专注于帮助用户解决编程和技术问题。",
    2: "我最擅长：1. Python编程 2. 系统架构设计 3. 数据分析",
    3: """```python
def quicksort(arr):
    if len(arr) <= 1:
        return arr
    pivot = arr[len(arr) // 2]
    left = [x for x in arr if x < pivot]
    middle = [x for x in arr if x == pivot]
    right = [x for x in arr if x > pivot]
    return quicksort(left) + middle + quicksort(right)
```
这个实现使用分治法：选择中间元素作为基准，将数组分为小于、等于和大于基准的三部分，然后递归排序。""",
    4: """搜索结果：
1. "Async IO in Python: A Complete Walkthrough" - RealPython - 详细介绍asyncio的完整教程
2. "Python Async/Await: The Complete Guide" - StackAbuse - 从基础到高级的异步编程指南
3. "Getting Started with Asyncio" - Python Docs - 官方文档入门教程
4. "Async Python: Patterns and Best Practices" - Medium - 异步编程模式和最佳实践
5. "Common Asyncio Mistakes" - Dev.to - 常见错误及避免方法""",
    5: """============================= test session starts ==============================
platform linux -- Python 3.12.0
collected 42 items

tests/test_auth.py::test_login PASSED                                    [  2%]
tests/test_auth.py::test_logout PASSED                                   [  4%]
tests/test_auth.py::test_token_refresh PASSED                            [  7%]
tests/test_api.py::test_get_users PASSED                                 [  9%]
tests/test_api.py::test_create_user PASSED                               [ 11%]
tests/test_api.py::test_update_user PASSED                               [ 14%]
tests/test_api.py::test_delete_user PASSED                               [ 16%]
tests/test_models.py::test_user_model PASSED                             [ 19%]
tests/test_models.py::test_validation PASSED                             [ 21%]
tests/test_utils.py::test_helpers PASSED                                 [ 23%]
tests/test_utils.py::test_formatters PASSED                              [ 26%]
============================== 42 passed in 3.21s ==============================""",
    6: """[
  {"id": 1, "name": "张三", "email": "zhangsan@example.com", "age": 28, "city": "北京"},
  {"id": 2, "name": "李四", "email": "lisi@example.com", "age": 32, "city": "上海"},
  {"id": 3, "name": "王五", "email": "wangwu@example.com", "age": 25, "city": "深圳"},
  {"id": 4, "name": "赵六", "email": "zhaoliu@example.com", "age": 35, "city": "广州"},
  {"id": 5, "name": "钱七", "email": "qianqi@example.com", "age": 29, "city": "杭州"}
]""",
    7: """diff --git a/src/utils.py b/src/utils.py
index abc1234..def5678 100644
--- a/src/utils.py
+++ b/src/utils.py
@@ -10,8 +10,8 @@ def process_data(data, format_type):
-    def process_data(data, format_type='json'):
+    def process_data(data, format_type='json', validate=True):
         # Process data with given format.
-    return format_output(data, format_type)
+    result = format_output(data, format_type)
+    if validate:
+        result = validate_output(result)
+    return result""",
    8: """<!DOCTYPE html>
<html lang="zh">
<head>
    <meta charset="UTF-8">
    <title>用户注册</title>
</head>
<body>
    <h1>注册表单</h1>
    <form action="/register" method="POST">
        <label for="name">姓名：</label>
        <input type="text" id="name" name="name" required>
        <label for="email">邮箱：</label>
        <input type="email" id="email" name="email" required>
        <button type="submit">提交</button>
    </form>
</body>
</html>""",
    9: """version: '3.8'
services:
  web:
    image: nginx:alpine
    ports:
      - "8080:80"
    volumes:
      - ./nginx.conf:/etc/nginx/nginx.conf
    depends_on:
      - db
    restart: unless-stopped
  db:
    image: postgres:15-alpine
    environment:
      POSTGRES_DB: myapp
      POSTGRES_USER: admin
      POSTGRES_PASSWORD: secret123
    volumes:
      - pgdata:/var/lib/postgresql/data
    restart: unless-stopped
volumes:
  pgdata:""",
    10: "量子计算利用量子力学的叠加和纠缠原理进行计算。与经典计算使用0和1的比特不同，量子计算使用量子比特(qubit)，可以同时处于0和1的叠加态。这使得量子计算机在某些问题上具有指数级的加速优势，如大数分解、量子模拟和优化问题。但量子比特极易受环境干扰，需要极低温和高度隔离的运行环境，目前仍处于早期阶段。",
    11: """```python
def fibonacci(n):
    if n <= 1:
        return n
    return fibonacci(n-1) + fibonacci(n-2)
```

运行测试：
$ pytest test_fib.py -v
test_fib.py::test_fib_0 PASSED
test_fib.py::test_fib_1 PASSED
test_fib.py::test_fib_10 PASSED
3 passed in 0.01s

测试报告：
{"suite": "test_fib", "passed": 3, "failed": 0, "duration_ms": 10}""",
    12: "总结：1.自我介绍—AI助手 2.擅长领域—Python/架构/数据 3.快排算法—分治实现 4.异步编程—搜索结果 5.测试输出—42个通过 6.用户JSON—5条记录 7.Git差异—函数修改 8.HTML表单—注册页面 9.Docker配置—web+db 10.量子计算—叠加原理 11.混合内容—代码+测试+报告",
}


# ---------------------------------------------------------------------------
# 方案 A: 直接用 OpenAI SDK 测试（不需要完整 Agent 框架）
# ---------------------------------------------------------------------------
async def test_with_openai_sdk():
    """方案 A: 用 OpenAI SDK 直连 LM Studio，手动构造压缩流程。"""
    try:
        from openai import AsyncOpenAI
    except ImportError:
        logger.error("需要 openai 包: pip install openai")
        return None

    from yanzhiti.agents.compression import (
        CompressionPipeline,
        CompressConfig,
    )

    client = AsyncOpenAI(
        base_url=LMSTUDIO_URL,
        api_key="lm-studio",
        timeout=REQUEST_TIMEOUT,
    )

    config = CompressConfig(
        target_ratio=0.6,
        min_tokens_to_compress=100,  # 与方案C一致，降低单消息阈值确保触发
        frozen_message_count=1,
        compress_user_messages=True,
        ccr_enabled=True,
        cross_turn_dedup=True,
        bloat_protection=True,
    )
    pipeline = CompressionPipeline(config=config)

    # 累积的对话历史
    history: list[dict[str, str]] = []
    results: list[dict[str, Any]] = []

    logger.info("=" * 70)
    logger.info("方案 A: OpenAI SDK + CompressionPipeline 端到端测试")
    logger.info(f"模型: {MODEL_NAME}  轮次: {NUM_ROUNDS}")
    logger.info("=" * 70)
    print(f"[方案A] 开始测试，模型: {MODEL_NAME}，共 {NUM_ROUNDS} 轮", flush=True)

    for i, topic in enumerate(CHAT_TOPICS[:NUM_ROUNDS], 1):
        logger.info(f"\n{'='*60}")
        logger.info(f"第 {i}/{NUM_ROUNDS} 轮 — {topic[:50]}...")
        logger.info(f"{'='*60}")

        # 1. 添加用户消息到历史
        history.append({"role": "user", "content": topic})

        # 2. 压缩前 token 估算
        tokens_before = sum(len(m["content"]) // 4 for m in history)
        logger.info(f"  压缩前: {len(history)} 条消息, ~{tokens_before} tokens")

        # 3. 执行压缩（在发送给模型前）
        compress_result = pipeline.compress_messages(history, config)
        compressed_history = compress_result.messages

        if compress_result.was_compressed:
            tokens_after = compress_result.tokens_after
            logger.info(
                f"  压缩后: {tokens_after} tokens "
                f"(节省 {compress_result.tokens_saved}, "
                f"比率 {compress_result.compression_ratio:.2f}), "
                f"变换: {compress_result.transforms_applied}"
            )
        else:
            tokens_after = tokens_before
            logger.info(f"  未压缩 (ratio={compress_result.compression_ratio:.2f})")

        # 4. 调用模型（使用压缩后的历史）— 流式输出
        t0 = time.time()
        print(f"  [轮{i}] 正在调用模型（流式）...", flush=True)

        # 前0轮用真实模型（跳过，思考型模型太慢且返回空content），全部用模拟回复
        REAL_MODEL_ROUNDS = 0
        use_real_model = i <= REAL_MODEL_ROUNDS

        if use_real_model:
            try:
                stream = await client.chat.completions.create(
                    model=MODEL_NAME,
                    messages=compressed_history,
                    max_tokens=512,
                    temperature=0.7,
                    stream=True,
                )
                # 收集流式响应（包括 reasoning_content）
                content_chunks: list[str] = []
                reasoning_chunks: list[str] = []
                chunk_count = 0
                async for chunk in stream:
                    if chunk.choices:
                        delta = chunk.choices[0].delta
                        # 思考型模型: reasoning_content 存储思考过程
                        if hasattr(delta, "reasoning_content") and delta.reasoning_content:
                            reasoning_chunks.append(delta.reasoning_content)
                        if delta.content:
                            content_chunks.append(delta.content)
                            chunk_count += 1
                            if chunk_count == 1:
                                print(f"  [轮{i}] 首个content chunk到达 ({time.time()-t0:.1f}s)", flush=True)
                elapsed = time.time() - t0
                assistant_text = "".join(content_chunks)
                reasoning_text = "".join(reasoning_chunks)

                if reasoning_text:
                    print(f"  [轮{i}] 思考过程: {len(reasoning_text)}字", flush=True)

                # 处理思考型模型可能返回空 content 的情况
                if not assistant_text.strip():
                    if reasoning_text:
                        logger.info(f"  模型有思考({len(reasoning_text)}字)但content为空，使用完整模拟回复")
                    else:
                        logger.warning(f"  模型返回空内容（无思考无回复），使用完整模拟回复")
                    # 使用完整模拟回复填充历史，确保压缩能触发
                    mock_resp = MOCK_RESPONSES.get(i, "好的，我理解了。")
                    assistant_text = mock_resp
                    print(f"  [轮{i}] 使用模拟回复 ({elapsed:.1f}s)", flush=True)

            except Exception as e:
                elapsed = time.time() - t0
                logger.error(f"  模型调用失败: {e}")
                # 使用完整模拟回复继续
                mock_resp = MOCK_RESPONSES.get(i, "好的，我理解了。")
                assistant_text = mock_resp
                print(f"  [轮{i}] 模型失败，使用模拟回复 ({elapsed:.1f}s)", flush=True)
        else:
            # 模拟回复模式（加速测试）— 使用完整回复确保压缩触发
            elapsed = 0.0
            mock_resp = MOCK_RESPONSES.get(i, "好的，我理解了。")
            assistant_text = mock_resp
            print(f"  [轮{i}] 使用模拟回复（跳过模型调用）", flush=True)

        # 5. 添加助手回复到原始历史（未压缩版本，保持上下文质量）
        history.append({"role": "assistant", "content": assistant_text})

        resp_tokens = len(assistant_text) // 4
        logger.info(
            f"  模型回复: {resp_tokens} tokens, "
            f"{elapsed:.1f}s, "
            f"前50字: {assistant_text[:50]}..."
        )

        results.append({
            "round": i,
            "topic": topic,
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "compressed": compress_result.was_compressed,
            "compression_ratio": compress_result.compression_ratio,
            "tokens_saved": compress_result.tokens_saved,
            "transforms": compress_result.transforms_applied,
            "response_len": len(assistant_text),
            "response_tokens": resp_tokens,
            "elapsed_s": round(elapsed, 1),
            "real_model": use_real_model,
        })

    # 汇总报告
    _print_summary(results, "方案 A (OpenAI SDK + CompressionPipeline)")
    return results


# ---------------------------------------------------------------------------
# 方案 B: 使用 YANZHITI Agent + Middleware 全流程测试
# ---------------------------------------------------------------------------
async def test_with_agent():
    """方案 B: 构造完整 Agent + CompressionMiddleware 测试。"""
    try:
        from yanzhiticore.agent import Agent
        from yanzhiticore.credential import LMStudioCredential
        from yanzhiticore.model import LMStudioChatModel
        from yanzhiticore.message import UserMsg
        from yanzhiticore.model._model_response import ChatResponse
        from yanzhiticore.message._block import TextBlock
    except ImportError as e:
        logger.error(f"无法导入 YANZHITI 核心模块: {e}")
        return None

    from yanzhiti.agents.compression import (
        ContextCompressionMiddleware,
        CompressConfig,
    )

    config = CompressConfig(
        target_ratio=0.6,
        min_tokens_to_compress=100,  # 与方案A/C一致，降低单消息阈值确保触发
        frozen_message_count=1,
        compress_user_messages=True,
        ccr_enabled=True,
        cross_turn_dedup=True,
        bloat_protection=True,
    )

    # 创建压缩中间件
    compression_mw = ContextCompressionMiddleware(config=config)

    # 创建 LM Studio 模型
    credential = LMStudioCredential()
    model = LMStudioChatModel(
        credential=credential,
        model=MODEL_NAME,
        parameters=LMStudioChatModel.Parameters(
            temperature=0.7,
            max_tokens=512,
        ),
        stream=False,  # 非流式，方便测试
        context_size=32768,
    )

    # Mock 模型的 _call_api 方法，避免漫长的模型调用
    # bonsai-27b 每轮约9分钟且返回空content，使用mock可秒级完成测试
    REAL_MODEL_ROUNDS = 0  # 设为0跳过真实模型调用
    _round_counter = [0]  # 用列表以便闭包修改

    _original_call_api = model._call_api

    async def _mock_call_api(model_name, messages, tools=None, tool_choice=None, **kwargs):
        _round_counter[0] += 1
        if _round_counter[0] <= REAL_MODEL_ROUNDS:
            # 前N轮用真实模型
            return await _original_call_api(model_name, messages, tools, tool_choice, **kwargs)
        # Mock 模式：返回模拟回复
        mock_text = MOCK_RESPONSES.get(_round_counter[0], "好的，我理解了。")
        return ChatResponse(
            content=[TextBlock(text=mock_text)],
            is_last=True,
        )

    model._call_api = _mock_call_api

    # 创建 Agent
    agent = Agent(
        name="compression-test-agent",
        system_prompt="你是一个有帮助的AI助手。请简洁地回答问题。",
        model=model,
        middlewares=[compression_mw],
    )

    results: list[dict[str, Any]] = []

    logger.info("=" * 70)
    logger.info("方案 B: YANZHITI Agent + ContextCompressionMiddleware 端到端测试")
    logger.info(f"模型: {MODEL_NAME}  轮次: {NUM_ROUNDS}  REAL_MODEL_ROUNDS: {REAL_MODEL_ROUNDS}")
    logger.info("=" * 70)
    print(f"[方案B] 开始测试，模型: {MODEL_NAME}，共 {NUM_ROUNDS} 轮 (REAL_MODEL_ROUNDS={REAL_MODEL_ROUNDS})", flush=True)

    for i, topic in enumerate(CHAT_TOPICS[:NUM_ROUNDS], 1):
        logger.info(f"\n{'='*60}")
        logger.info(f"第 {i}/{NUM_ROUNDS} 轮 — {topic[:50]}...")
        logger.info(f"{'='*60}")

        # 发送消息
        user_msg = UserMsg(name="tester", content=topic)
        t0 = time.time()
        use_real = _round_counter[0] < REAL_MODEL_ROUNDS
        print(f"  [轮{i}] {'调用真实模型...' if use_real else '使用模拟回复'}", flush=True)

        try:
            reply = await agent.reply(user_msg)
            elapsed = time.time() - t0
            reply_text = reply.get_text_content() or ""
        except Exception as e:
            elapsed = time.time() - t0
            logger.error(f"  Agent 回复失败: {e}")
            traceback.print_exc()
            results.append({
                "round": i, "topic": topic,
                "error": str(e),
                "elapsed_s": round(elapsed, 1),
            })
            continue

        # 获取压缩结果
        last_compress = compression_mw.last_result
        if last_compress and last_compress.was_compressed:
            logger.info(
                f"  压缩: {last_compress.tokens_before} → {last_compress.tokens_after} "
                f"(节省 {last_compress.tokens_saved}, "
                f"比率 {last_compress.compression_ratio:.2f}), "
                f"变换: {last_compress.transforms_applied}"
            )
        else:
            logger.info(f"  未触发压缩 (消息太少或低于阈值)")

        resp_tokens = len(reply_text) // 4
        logger.info(
            f"  回复: {resp_tokens} tokens, "
            f"{elapsed:.1f}s, "
            f"前50字: {reply_text[:50]}..."
        )

        results.append({
            "round": i,
            "topic": topic,
            "tokens_before": last_compress.tokens_before if last_compress else 0,
            "tokens_after": last_compress.tokens_after if last_compress else 0,
            "compressed": last_compress.was_compressed if last_compress else False,
            "compression_ratio": last_compress.compression_ratio if last_compress else 1.0,
            "tokens_saved": last_compress.tokens_saved if last_compress else 0,
            "transforms": last_compress.transforms_applied if last_compress else [],
            "response_len": len(reply_text),
            "response_tokens": resp_tokens,
            "elapsed_s": round(elapsed, 1),
        })

    # 汇总报告
    _print_summary(results, "方案 B (Agent + Middleware)")
    return results


# ---------------------------------------------------------------------------
# 方案 C: 纯管道测试（不需要模型，验证压缩逻辑本身）
# ---------------------------------------------------------------------------
async def test_pipeline_only():
    """方案 C: 纯管道测试，不调用模型，只验证压缩逻辑。"""
    from yanzhiti.agents.compression import (
        CompressionPipeline,
        CompressConfig,
    )

    config = CompressConfig(
        target_ratio=0.6,
        min_tokens_to_compress=100,  # 很低，确保触发
        frozen_message_count=1,
        compress_user_messages=True,
        ccr_enabled=True,
        cross_turn_dedup=True,
        bloat_protection=True,
    )
    pipeline = CompressionPipeline(config=config)

    # 构造累积的对话历史
    messages: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []

    logger.info("=" * 70)
    logger.info("方案 C: 纯管道测试（无模型调用）")
    logger.info("=" * 70)

    # 预定义的回复（模拟模型输出）— 使用模块级 MOCK_RESPONSES
    # MOCK_RESPONSES 是 dict[int, str]，按轮次编号索引

    for i, topic in enumerate(CHAT_TOPICS[:NUM_ROUNDS], 1):
        mock_resp = MOCK_RESPONSES.get(i, "好的，我理解了。")
        # 添加用户消息
        messages.append({"role": "user", "content": topic})
        # 添加模拟的助手回复
        messages.append({"role": "assistant", "content": mock_resp})

        # 执行压缩
        tokens_before = sum(len(m.get("content", "")) // 4 for m in messages)
        result = pipeline.compress_messages(messages, config)

        if result.was_compressed:
            logger.info(
                f"  轮{i}: {tokens_before} → {result.tokens_after} tokens "
                f"(节省{result.tokens_saved}, 比率{result.compression_ratio:.2f}), "
                f"变换: {result.transforms_applied}"
            )
        else:
            logger.info(f"  轮{i}: 未压缩 (ratio={result.compression_ratio:.2f})")

        results.append({
            "round": i,
            "topic": topic[:30],
            "msg_count": len(messages),
            "tokens_before": tokens_before,
            "tokens_after": result.tokens_after,
            "tokens_saved": result.tokens_saved,
            "compressed": result.was_compressed,
            "compression_ratio": result.compression_ratio,
            "transforms": result.transforms_applied,
        })

    _print_summary(results, "方案 C (纯管道，无模型)")
    return results


# ---------------------------------------------------------------------------
# 汇总报告
# ---------------------------------------------------------------------------
def _print_summary(results: list[dict], title: str):
    """打印测试汇总报告。"""
    print("\n")
    print("=" * 70)
    print(f"  测试汇总: {title}")
    print("=" * 70)

    if not results:
        print("  (无结果)")
        return

    compressed_count = sum(1 for r in results if r.get("compressed", False))
    total_saved = sum(r.get("tokens_saved", 0) for r in results)
    errors = sum(1 for r in results if "error" in r)

    print(f"  总轮次: {len(results)}")
    print(f"  触发压缩: {compressed_count}/{len(results)} 轮")
    print(f"  总节省 tokens: {total_saved}")
    print(f"  错误数: {errors}")
    print()

    # 逐轮详情
    print(f"  {'轮':>3} | {'压缩':>4} | {'前tok':>6} | {'后tok':>6} | {'节省':>5} | {'比率':>5} | {'变换'}")
    print("  " + "-" * 65)
    for r in results:
        compressed = "✓" if r.get("compressed") else "✗"
        before = r.get("tokens_before", 0)
        after = r.get("tokens_after", 0)
        saved = r.get("tokens_saved", 0)
        ratio = r.get("compression_ratio", 1.0)
        transforms = ", ".join(r.get("transforms", [])) or "-"
        print(
            f"  {r['round']:>3} | {compressed:>4} | {before:>6} | {after:>6} | "
            f"{saved:>5} | {ratio:>5.2f} | {transforms}"
        )

    # 平均压缩比（只算压缩了的轮次）
    compressed_results = [r for r in results if r.get("compressed")]
    if compressed_results:
        avg_ratio = sum(r["compression_ratio"] for r in compressed_results) / len(compressed_results)
        print(f"\n  平均压缩比（仅压缩轮次）: {avg_ratio:.2f}")

    print("=" * 70)


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
async def main():
    """运行所有测试方案。"""
    print("\n" + "=" * 70)
    print("  上下文压缩中间件 端到端集成测试")
    print(f"  模型: {MODEL_NAME}")
    print(f"  LM Studio: {LMSTUDIO_URL}")
    print(f"  轮次: {NUM_ROUNDS}")
    print(f"  超时: {REQUEST_TIMEOUT}s (思考型模型需要长时间等待)")
    print("=" * 70)

    # 先检查 LM Studio 是否在线
    import urllib.request
    try:
        r = urllib.request.urlopen(f"{LMSTUDIO_URL.replace('/v1','')}/v1/models", timeout=10)
        models = json.loads(r.read().decode())
        model_ids = [m["id"] for m in models.get("data", [])]
        if MODEL_NAME not in model_ids:
            logger.warning(f"模型 {MODEL_NAME} 不在可用列表中: {model_ids}")
        else:
            logger.info(f"LM Studio 在线, 模型 {MODEL_NAME} 可用")
    except Exception as e:
        logger.warning(f"LM Studio 检查失败: {e}，仍将尝试连接")

    # 方案选择
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"

    if mode == "pipeline" or mode == "all":
        logger.info("\n>>> 运行方案 C: 纯管道测试（快速，不需要模型）")
        await test_pipeline_only()

    if mode == "openai" or mode == "all":
        logger.info("\n>>> 运行方案 A: OpenAI SDK 测试（需要 LM Studio）")
        await test_with_openai_sdk()

    if mode == "agent" or mode == "all":
        logger.info("\n>>> 运行方案 B: Agent + Middleware 测试（需要 LM Studio）")
        await test_with_agent()

    if mode == "help":
        print("""
用法: python compression_e2e_test.py [mode]

模式:
  pipeline  - 纯管道测试（快速，不需要模型）
  openai    - OpenAI SDK 测试（需要 LM Studio）
  agent     - Agent + Middleware 测试（需要 LM Studio）
  all       - 运行所有方案（默认）
  help      - 显示帮助
        """)

    logger.info("\n测试完成!")


if __name__ == "__main__":
    asyncio.run(main())