"""
30轮连续聊天压力测试
目标：验证LM Studio API + Gateway端到端稳定性
模型：qwen3.8-14b-instruct-turbo-i1
测试类型：简单问答、数学计算、代码生成、长文本、多轮上下文引用
"""

import asyncio
import time
import json
import sys
import traceback
from datetime import datetime
from dataclasses import dataclass, field, asdict
from typing import Optional

import httpx

# ============ 配置 ============
LM_STUDIO_URL = "http://127.0.0.1:1234/v1"
GATEWAY_URL = "http://127.0.0.1:8000/v1"
MODEL_NAME = "qwen3.8-14b-instruct-turbo-i1"
MAX_ROUNDS = 30
TIMEOUT_PER_ROUND = 600.0  # 秒，14B模型thinking模式推理较慢，600s安全余量
CONCURRENT_DELAY = 2.0  # 每轮间隔秒数
MAX_CONTEXT_MESSAGES = 8  # context类型最大历史消息数（引用轮次+最近对话）

# ============ 30轮测试问题 ============
TEST_QUESTIONS = [
    # 第1-5轮：简单问答（热身）
    {"round": 1, "type": "simple_qa", "question": "你好，请简单介绍一下你自己。"},
    {"round": 2, "type": "simple_qa", "question": "中国的首都是哪个城市？"},
    {"round": 3, "type": "simple_qa", "question": "一年有多少天？闰年呢？"},
    {"round": 4, "type": "simple_qa", "question": "水的化学式是什么？"},
    {"round": 5, "type": "simple_qa", "question": "请列举三种编程语言的名称。"},

    # 第6-10轮：数学计算
    {"round": 6, "type": "math", "question": "计算 123 * 456 等于多少？"},
    {"round": 7, "type": "math", "question": "如果一个圆的半径是5cm，它的面积是多少？"},
    {"round": 8, "type": "math", "question": "解方程 2x + 3 = 11，x等于多少？"},
    {"round": 9, "type": "math", "question": "1到100的所有整数之和是多少？"},
    {"round": 10, "type": "math", "question": "一个正方体的边长为3cm，它的体积和表面积分别是多少？"},

    # 第11-15轮：代码生成
    {"round": 11, "type": "code", "question": "写一个Python函数，判断一个数是否为质数。"},
    {"round": 12, "type": "code", "question": "用Python实现一个简单的冒泡排序算法。"},
    {"round": 13, "type": "code", "question": "写一个Python函数，将一个列表反转，不使用内置的reverse方法。"},
    {"round": 14, "type": "code", "question": "用Python实现一个简单的LRU缓存类。"},
    {"round": 15, "type": "code", "question": "写一个Python函数，计算两个字符串的最长公共子序列长度。"},

    # 第16-20轮：长文本/知识
    {"round": 16, "type": "knowledge", "question": "请简要介绍量子计算的基本原理。"},
    {"round": 17, "type": "knowledge", "question": "解释什么是机器学习中的过拟合，以及如何防止过拟合。"},
    {"round": 18, "type": "knowledge", "question": "简述TCP三次握手的过程。"},
    {"round": 19, "type": "knowledge", "question": "什么是分布式系统中的CAP定理？请详细解释。"},
    {"round": 20, "type": "knowledge", "question": "解释Docker容器和虚拟机的区别。"},

    # 第21-25轮：多轮上下文引用（需要记住之前对话）
    {"round": 21, "type": "context", "question": "我之前问过你关于质数的问题，现在请用那个函数检查17是否为质数。", "context_round": 11},
    {"round": 22, "type": "context", "question": "还记得我刚才问的LRU缓存吗？请说明它的get操作的时间复杂度。", "context_round": 14},
    {"round": 23, "type": "context", "question": "结合之前讨论的TCP三次握手，为什么不能用两次握手？", "context_round": 18},
    {"round": 24, "type": "context", "question": "前面提到的CAP定理中，如果一个系统选择了CP，它牺牲了什么？举例说明。", "context_round": 19},
    {"round": 25, "type": "context", "question": "之前你写了冒泡排序，现在请比较冒泡排序和快速排序的时间复杂度。", "context_round": 12},

    # 第26-30轮：混合/压力测试
    {"round": 26, "type": "mixed", "question": "用Python写一个函数，输入一个整数n，返回斐波那契数列的前n项。然后计算第20项的值。"},
    {"round": 27, "type": "mixed", "question": "解释什么是Transformer架构中的自注意力机制，并给出一个简单的数学公式说明。"},
    {"round": 28, "type": "mixed", "question": "设计一个简单的键值存储系统的API接口，包括get/set/delete操作，用JSON格式描述。"},
    {"round": 29, "type": "mixed", "question": "比较B树和B+树的区别，并说明为什么数据库索引通常使用B+树。"},
    {"round": 30, "type": "mixed", "question": "总结我们这30轮对话中讨论过的主要话题，并给出一个简短的分类总结。"},
]


@dataclass
class RoundResult:
    """单轮测试结果"""
    round: int
    question_type: str
    question: str
    success: bool
    response_text: str = ""
    reasoning_text: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    reasoning_tokens: int = 0
    latency_seconds: float = 0.0
    error_message: str = ""
    timestamp: str = ""


@dataclass
class TestReport:
    """测试报告"""
    model_name: str
    target_url: str
    start_time: str = ""
    end_time: str = ""
    total_rounds: int = 0
    success_rounds: int = 0
    fail_rounds: int = 0
    total_latency: float = 0.0
    avg_latency: float = 0.0
    min_latency: float = float('inf')
    max_latency: float = 0.0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    total_reasoning_tokens: int = 0
    results: list = field(default_factory=list)
    errors: list = field(default_factory=list)

    def to_dict(self):
        d = asdict(self)
        # 移除inf值
        if d['min_latency'] == float('inf'):
            d['min_latency'] = 0
        return d


async def call_api(
    client: httpx.AsyncClient,
    url: str,
    messages: list[dict],
    model: str = MODEL_NAME,
) -> dict:
    """调用OpenAI兼容API"""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "max_tokens": 1024,
        "temperature": 0.7,
    }
    resp = await client.post(
        f"{url}/chat/completions",
        json=payload,
        timeout=TIMEOUT_PER_ROUND,
    )
    resp.raise_for_status()
    return resp.json()


def extract_response(data: dict) -> tuple[str, str, dict]:
    """提取响应文本、reasoning文本和token统计"""
    choice = data.get("choices", [{}])[0]
    message = choice.get("message", {})

    # 提取内容
    content = message.get("content", "") or ""
    reasoning = message.get("reasoning_content", "") or ""

    # 提取token统计
    usage = data.get("usage", {})
    token_stats = {
        "prompt_tokens": usage.get("prompt_tokens", 0),
        "completion_tokens": usage.get("completion_tokens", 0),
        "total_tokens": usage.get("total_tokens", 0),
        "reasoning_tokens": usage.get("completion_tokens_details", {}).get("reasoning_tokens", 0)
            if isinstance(usage.get("completion_tokens_details"), dict) else 0,
    }

    return content, reasoning, token_stats


async def run_test(
    target_url: str = LM_STUDIO_URL,
    use_context: bool = True,
) -> TestReport:
    """运行30轮连续聊天测试"""
    report = TestReport(
        model_name=MODEL_NAME,
        target_url=target_url,
        start_time=datetime.now().isoformat(),
    )

    # 保存对话历史用于多轮上下文
    conversation_history: list[dict] = []
    # 保存每轮结果用于上下文引用
    round_results: dict[int, RoundResult] = {}

    print(f"\n{'='*70}")
    print(f"30轮连续聊天测试 - {MODEL_NAME}")
    print(f"目标: {target_url}")
    print(f"开始时间: {report.start_time}")
    print(f"{'='*70}\n")

    async with httpx.AsyncClient() as client:
        for i, test in enumerate(TEST_QUESTIONS):
            round_num = test["round"]
            q_type = test["type"]
            question = test["question"]

            print(f"[轮次 {round_num:2d}/30] 类型={q_type:10s} | ", end="", flush=True)

            # 构建消息列表
            if use_context and q_type == "context" and len(conversation_history) > 0:
                # 上下文引用：智能构建历史，包含引用轮次+最近对话
                # 1. 找到引用轮次的消息索引（每轮2条消息：user+assistant）
                context_msg_count = 0
                if "context_round" in test:
                    ref_round = test["context_round"]
                    # 引用轮次的消息索引: (ref_round-1)*2 到 (ref_round-1)*2+1
                    ref_start = (ref_round - 1) * 2
                    ref_end = ref_start + 2
                    if ref_end <= len(conversation_history):
                        context_msg_count = ref_end  # 包含到引用轮次结束
                
                # 2. 构建消息：引用轮次内容 + 最近4条消息 + 当前问题
                if context_msg_count > 0:
                    # 包含引用轮次的消息
                    ref_messages = conversation_history[ref_start:ref_end]
                    # 最近4条消息（2轮对话）
                    recent_messages = conversation_history[-4:] if len(conversation_history) > 4 else []
                    # 去重合并
                    messages = []
                    seen_idx = set()
                    for idx in list(range(ref_start, ref_end)) + list(range(max(0, len(conversation_history)-4), len(conversation_history))):
                        if idx not in seen_idx and idx < len(conversation_history):
                            messages.append(conversation_history[idx])
                            seen_idx.add(idx)
                else:
                    # 没有找到引用轮次，只用最近6条
                    messages = list(conversation_history[-6:])
                
                messages.append({"role": "user", "content": question})
                # 截断确保不超过最大消息数
                if len(messages) > MAX_CONTEXT_MESSAGES + 1:  # +1给当前问题
                    messages = messages[-(MAX_CONTEXT_MESSAGES + 1):]
            else:
                # 非上下文：只发送当前问题
                messages = [{"role": "user", "content": question}]

            result = RoundResult(
                round=round_num,
                question_type=q_type,
                question=question,
                success=False,
                timestamp=datetime.now().isoformat(),
            )

            start_time = time.time()
            try:
                data = await call_api(client, target_url, messages, MODEL_NAME)
                elapsed = time.time() - start_time

                content, reasoning, token_stats = extract_response(data)

                result.success = True
                result.response_text = content[:500] if content else "(空内容)"
                result.reasoning_text = reasoning[:200] if reasoning else ""
                result.prompt_tokens = token_stats["prompt_tokens"]
                result.completion_tokens = token_stats["completion_tokens"]
                result.total_tokens = token_stats["total_tokens"]
                result.reasoning_tokens = token_stats["reasoning_tokens"]
                result.latency_seconds = round(elapsed, 2)

                # 更新统计
                report.success_rounds += 1
                report.total_latency += elapsed
                report.min_latency = min(report.min_latency, elapsed)
                report.max_latency = max(report.max_latency, elapsed)
                report.total_prompt_tokens += token_stats["prompt_tokens"]
                report.total_completion_tokens += token_stats["completion_tokens"]
                report.total_tokens += token_stats["total_tokens"]
                report.total_reasoning_tokens += token_stats["reasoning_tokens"]

                # 保存对话历史
                conversation_history.append({"role": "user", "content": question})
                # Qwen3 thinking模式：content可能为空，reasoning有内容
                assistant_msg = content if content else reasoning[:500] if reasoning else "(无响应)"
                conversation_history.append({"role": "assistant", "content": assistant_msg})

                # 显示结果
                resp_preview = content[:80].replace('\n', ' ') if content else f"[thinking:{len(reasoning)}chars]"
                print(f"✅ {elapsed:.1f}s | tokens={token_stats['total_tokens']:4d} | {resp_preview}...")

            except httpx.TimeoutException as e:
                elapsed = time.time() - start_time
                result.latency_seconds = round(elapsed, 2)
                result.error_message = f"TIMEOUT after {elapsed:.1f}s"
                report.fail_rounds += 1
                report.errors.append(f"Round {round_num}: TIMEOUT - {str(e)[:100]}")
                print(f"❌ TIMEOUT after {elapsed:.1f}s")

            except httpx.HTTPStatusError as e:
                elapsed = time.time() - start_time
                result.latency_seconds = round(elapsed, 2)
                result.error_message = f"HTTP {e.response.status_code}: {e.response.text[:200]}"
                report.fail_rounds += 1
                report.errors.append(f"Round {round_num}: HTTP {e.response.status_code}")
                print(f"❌ HTTP {e.response.status_code}")

            except Exception as e:
                elapsed = time.time() - start_time
                result.latency_seconds = round(elapsed, 2)
                result.error_message = f"{type(e).__name__}: {str(e)[:200]}"
                report.fail_rounds += 1
                report.errors.append(f"Round {round_num}: {type(e).__name__} - {str(e)[:100]}")
                print(f"❌ {type(e).__name__}: {str(e)[:80]}")

            round_results[round_num] = result
            report.results.append(result)

            # 轮间延迟（避免过快请求）
            if i < len(TEST_QUESTIONS) - 1:
                await asyncio.sleep(CONCURRENT_DELAY)

    # 完成统计
    report.total_rounds = MAX_ROUNDS
    report.end_time = datetime.now().isoformat()
    if report.success_rounds > 0:
        report.avg_latency = round(report.total_latency / report.success_rounds, 2)

    return report


def print_report(report: TestReport):
    """打印测试报告"""
    print(f"\n{'='*70}")
    print(f"30轮连续聊天测试报告")
    print(f"{'='*70}")
    print(f"模型: {report.model_name}")
    print(f"目标: {report.target_url}")
    print(f"时间: {report.start_time} ~ {report.end_time}")
    print(f"")
    print(f"── 总体结果 ──")
    print(f"  成功轮次: {report.success_rounds}/{report.total_rounds}")
    print(f"  失败轮次: {report.fail_rounds}/{report.total_rounds}")
    success_rate = (report.success_rounds / report.total_rounds * 100) if report.total_rounds > 0 else 0
    print(f"  成功率:   {success_rate:.1f}%")
    print(f"")
    print(f"── 延迟统计 ──")
    print(f"  平均延迟: {report.avg_latency:.2f}s")
    print(f"  最小延迟: {report.min_latency:.2f}s" if report.min_latency != float('inf') else "  最小延迟: N/A")
    print(f"  最大延迟: {report.max_latency:.2f}s")
    print(f"  总耗时:   {report.total_latency:.2f}s")
    print(f"")
    print(f"── Token统计 ──")
    print(f"  总Prompt tokens:    {report.total_prompt_tokens}")
    print(f"  总Completion tokens: {report.total_completion_tokens}")
    print(f"  总Tokens:           {report.total_tokens}")
    print(f"  总Reasoning tokens: {report.total_reasoning_tokens}")
    print(f"")

    # 按类型统计
    type_stats = {}
    for r in report.results:
        t = r.question_type
        if t not in type_stats:
            type_stats[t] = {"count": 0, "success": 0, "total_latency": 0.0}
        type_stats[t]["count"] += 1
        if r.success:
            type_stats[t]["success"] += 1
            type_stats[t]["total_latency"] += r.latency_seconds

    print(f"── 按问题类型统计 ──")
    for t, s in type_stats.items():
        avg = s["total_latency"] / s["success"] if s["success"] > 0 else 0
        print(f"  {t:12s}: {s['success']}/{s['count']} 成功, 平均延迟 {avg:.2f}s")

    if report.errors:
        print(f"\n── 错误列表 ──")
        for e in report.errors:
            print(f"  ❌ {e}")

    # 最终判定
    print(f"\n{'='*70}")
    if report.fail_rounds == 0:
        print(f"🎉 测试通过！30轮全部成功，无错误！")
    elif report.fail_rounds <= 3:
        print(f"⚠️  测试基本通过，{report.fail_rounds}轮失败（<=3轮可接受）")
    else:
        print(f"❌ 测试失败，{report.fail_rounds}轮失败（>3轮需排查）")
    print(f"{'='*70}\n")


async def main():
    """主入口"""
    # 检查命令行参数
    target = LM_STUDIO_URL
    if len(sys.argv) > 1:
        if sys.argv[1] == "--gateway":
            target = GATEWAY_URL
            print("使用Gateway端点测试")
        elif sys.argv[1] == "--lmstudio":
            target = LM_STUDIO_URL
            print("使用LM Studio直连测试")
        else:
            print(f"用法: python {sys.argv[0]} [--gateway|--lmstudio]")
            print("  --lmstudio  直接测试LM Studio API (默认)")
            print("  --gateway   通过Gateway测试")
            sys.exit(1)

    # 先检查API可用性
    print(f"检查API可用性: {target}/models ...")
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{target}/models", timeout=10.0)
            if resp.status_code == 200:
                models = resp.json().get("data", [])
                model_ids = [m.get("id", "") for m in models]
                print(f"API可用，共{len(models)}个模型")
                if MODEL_NAME in model_ids:
                    print(f"✅ 目标模型 {MODEL_NAME} 已找到")
                else:
                    print(f"⚠️  目标模型 {MODEL_NAME} 未找到！可用模型:")
                    for mid in model_ids[:10]:
                        print(f"    - {mid}")
                    if len(model_ids) > 10:
                        print(f"    ... 还有{len(model_ids)-10}个")
            else:
                print(f"❌ API返回状态码 {resp.status_code}")
                sys.exit(1)
    except Exception as e:
        print(f"❌ 无法连接API: {e}")
        sys.exit(1)

    # 运行测试
    report = await run_test(target_url=target)

    # 打印报告
    print_report(report)

    # 保存JSON报告
    report_file = f"dual_model_gateway/benchmark_results/chat_30rounds_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    try:
        with open(report_file, "w", encoding="utf-8") as f:
            json.dump(report.to_dict(), f, ensure_ascii=False, indent=2)
        print(f"报告已保存: {report_file}")
    except Exception as e:
        print(f"保存报告失败: {e}")

    # 返回退出码
    sys.exit(0 if report.fail_rounds == 0 else 1)


if __name__ == "__main__":
    asyncio.run(main())