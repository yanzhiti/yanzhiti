# -*- coding: utf-8 -*-
"""LLM 驱动的 RSI 端到端测试。

连接 LM Studio (http://localhost:1234/v1)，使用 qwythos-9b-claude-mythos-5-1m 模型，
执行完整的递归自进化循环：
  注入失败 → LLM 反思 → 生成修复 → LLM 验证 → 采纳执行 → 下一轮

运行方式：
    python -m auto_evolve.engine.test_llm_rsi

    # 或指定不同参数
    python -m auto_evolve.engine.test_llm_rsi --base-url http://localhost:1234/v1 --model qwythos-9b-claude-mythos-5-1m
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
import time

# ---- 在导入前设置测试数据目录 ----
_TEST_DIR = tempfile.mkdtemp(prefix="yzt_llm_rsi_test_")
os.environ["YZT_ENGINE_DATA"] = _TEST_DIR
os.environ["PYTHONUTF8"] = "1"
os.environ["PYTHONIOENCODING"] = "utf-8"

# 重置全局单例
import auto_evolve.engine.config as _cfg_mod
_cfg_mod._CONFIG = None
import auto_evolve.engine.orchestrator as _orch_mod
_orch_mod._ENGINE = None

from auto_evolve.engine import (
    EvolutionExecutor,
    LlmClient,
    LlmRsiAdapter,
)
from auto_evolve.engine.orchestrator import get_engine

# 配置日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger("yzt.test.llm_rsi")


def main():
    parser = argparse.ArgumentParser(description="LLM 驱动的 RSI 端到端测试")
    parser.add_argument(
        "--base-url", default="http://localhost:1234/v1",
        help="LM Studio API base URL",
    )
    parser.add_argument(
        "--model", default="qwythos-9b-claude-mythos-5-1m",
        help="模型名称",
    )
    parser.add_argument(
        "--api-key", default="",
        help="API Key（LM Studio 通常为空）",
    )
    parser.add_argument(
        "--rounds", type=int, default=3,
        help="RSI 循环轮数",
    )
    args = parser.parse_args()

    print("=" * 70)
    print("  YANZHITI LLM 驱动的递归自进化 — 端到端测试")
    print(f"  LLM: {args.base_url} / {args.model}")
    print(f"  数据目录: {_TEST_DIR}")
    print(f"  循环轮数: {args.rounds}")
    print("=" * 70)
    print()

    # ---- Step 1: 检查 LLM 可用性 ----
    print("[Step 1] 检查 LLM 连接...")
    llm = LlmClient(
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key,
        timeout=60,
    )
    if not llm.is_available():
        print("  [FAIL] LLM 不可用！请确认 LM Studio 已启动且模型已加载。")
        print(f"    base_url: {args.base_url}")
        print(f"    model: {args.model}")
        print("    提示: 在 LM Studio 中加载模型后，启动 Local Server (Developer tab)")
        sys.exit(1)
    print("  [OK] LLM 连接成功！")
    print()

    # ---- Step 2: 创建引擎并注入 LLM 适配器 ----
    print("[Step 2] 创建自进化引擎，注入 LLM 适配器...")
    engine = get_engine(_TEST_DIR)

    adapter = LlmRsiAdapter(llm)
    executor = EvolutionExecutor(_TEST_DIR, state_store=engine.evo_state)
    engine.rsi_loop.set_adapter(adapter)
    engine.rsi_loop.set_executor(executor)
    print(f"  [OK] 引擎已创建，LLM 适配器 + 进化状态存储器已注入")
    print()

    # ---- Step 3: 注入初始运行数据（模拟工具失败和用户反馈）----
    print("[Step 3] 注入初始运行数据（模拟系统运行中产生的失败）...")

    # 注入工具失败数据
    failure_scenarios = [
        ("search_documents", "ConnectionTimeout: Request timed out after 30s"),
        ("search_documents", "ConnectionTimeout: Request timed out after 30s"),
        ("search_documents", "ConnectionRefused: Unable to connect to search backend"),
        ("fetch_webpage", "HTTPError 503: Service temporarily unavailable"),
        ("fetch_webpage", "HTTPError 503: Service temporarily unavailable"),
        ("parse_json", "JSONDecodeError: Expecting property name enclosed in double quotes"),
        ("send_email", "SMTPAuthenticationError: Authentication failed for user agent"),
    ]
    for i, (tool, error) in enumerate(failure_scenarios):
        engine.on_tool_result(
            tool_name=tool,
            success=False,
            error=error,
            session_id="test_session",
            turn_id=f"turn_{i}",
        )
    print(f"  [OK] 注入了 {len(failure_scenarios)} 条工具失败记录")
    print()

    # ---- Step 4: 运行多轮 RSI 循环 ----
    print(f"[Step 4] 开始运行 {args.rounds} 轮 RSI 递归自进化循环")
    print("-" * 70)

    for round_num in range(1, args.rounds + 1):
        print(f"\n--- RSI Round {round_num} ---")

        # 运行一轮 RSI 循环
        result = engine.run_rsi_cycle()

        # 打印结果
        phase = result.get("phase", "unknown")
        obs_count = len(result.get("observations", []))
        weak_count = len(result.get("weaknesses", []))
        prop_count = len(result.get("proposals", []))
        val_count = len(result.get("validated", []))
        adopted_count = len(result.get("adopted", []))
        improvement = result.get("improvement_score", 0.0)
        inv_violations = result.get("invariant_violations", [])

        print(f"  Phase:          {phase}")
        print(f"  Observations:   {obs_count}")
        print(f"  Weaknesses:     {weak_count}")
        if result.get("weaknesses"):
            for w in result["weaknesses"][:3]:
                print(f"    - [{w.get('type','')}] {w.get('description', w.get('root_cause', ''))[:80]}")
        print(f"  Proposals:      {prop_count}")
        if result.get("proposals"):
            for p in result["proposals"][:3]:
                print(f"    - {p.get('name','')}: {p.get('remedy','')[:80]}")
        print(f"  Validated:      {val_count}")
        if result.get("validated"):
            for v in result["validated"][:3]:
                print(f"    - {v.get('name','')}: adopt={v.get('should_adopt',False)} "
                      f"conf={v.get('confidence',0):.2f} risk={v.get('risk','')}")
                if v.get("reasoning"):
                    print(f"      reasoning: {v['reasoning'][:100]}")
        print(f"  Adopted:        {adopted_count}")
        print(f"  Improvement:   {improvement:.4f}")
        print(f"  Invariant:     {'[PASS]' if not inv_violations else '[VIOLATED]'}")

        if phase == "halted":
            print("\n  [WARN] RSI 因不变量违反而停机！")
            break

        # 模拟新一轮运行产生新数据（递归：上轮的进化影响下轮的运行）
        if round_num < args.rounds:
            print(f"\n  模拟 Round {round_num + 1} 之前的运行...")
            # 注入一些新的失败（可能是之前修复后又出现的新问题）
            new_failures = [
                ("search_documents", "RateLimitExceeded: Too many requests"),
                ("search_documents", "RateLimitExceeded: Too many requests"),
                ("new_tool", "AttributeError: 'NoneType' object has no attribute 'data'"),
            ]
            for tool, error in new_failures:
                engine.on_tool_result(
                    tool_name=tool,
                    success=False,
                    error=error,
                    session_id=f"session_r{round_num}",
                )
            print(f"  [OK] 注入了 {len(new_failures)} 条新失败记录")

    print()
    print("-" * 70)

    # ---- Step 5: 最终状态报告 ----
    print()
    print("[Step 5] 最终状态报告")
    print()

    rsi_status = engine.rsi_status()
    print("RSI 循环:")
    print(f"  Total rounds:    {rsi_status['total_rounds']}")
    print(f"  Phase:           {rsi_status['phase']}")
    print(f"  Halted:          {rsi_status['halted']}")

    arch = rsi_status["archive"]
    print(f"\nArchive 存档树:")
    print(f"  Total entries:   {arch['total_entries']}")
    print(f"  Adopted:         {arch['adopted']}")
    print(f"  Adoption rate:   {arch['adoption_rate']:.1%}")
    print(f"  Avg chain len:   {arch['avg_chain_length']}")

    inv = rsi_status["invariants"]
    print(f"\nInvariant Guard:")
    print(f"  Total:           {inv['total']}")
    print(f"  Violated:        {inv['violated']}")

    sat = rsi_status["saturation"]
    print(f"\nSaturation:")
    print(f"  Current dir:     {sat['current_direction']}")
    print(f"  Saturated:       {sat['saturated']}")
    print(f"  Trend:           {sat['trend']}")
    print(f"  Avg improvement: {sat['avg_improvement']:.4f}")

    exec_summary = executor.summary()
    print(f"\nEvolution Executor:")
    print(f"  Total actions:   {exec_summary['total_actions']}")
    print(f"  Executed:        {exec_summary['executed']}")
    print(f"  By type:         {exec_summary['by_type']}")

    # 进化状态报告
    evo_state = engine.evo_state.summary()
    print(f"\nEvolution State Store:")
    print(f"  Total evolutions: {evo_state['total_evolutions']}")
    print(f"  Active:          {evo_state['active']}")
    print(f"  Ineffective:     {evo_state['ineffective']}")
    print(f"  By type:         {evo_state['by_type']}")
    print(f"  By target:       {evo_state['by_target']}")
    print(f"  Total triggered: {evo_state['total_triggered']}")
    print(f"  Total effective: {evo_state['total_effective']}")
    print(f"  Overall eff:     {evo_state['overall_effectiveness']:.1%}")

    snap = engine.flywheel_snapshot()
    fb = snap["feedback"]
    print(f"\nFlywheel Snapshot:")
    print(f"  Feedback total:  {fb['total']}")
    print(f"  Negatives:       {fb['negatives']}")
    print(f"  Tool failures:   {fb['tool_failures']}")
    print(f"  Negative rate:   {fb['negative_rate']:.1%}")
    print(f"  Skills mined:    {snap['skills']['skills_mined']}")

    # 打印进化动作历史
    actions = executor.history()
    if actions:
        print(f"\n进化动作历史 ({len(actions)} 条):")
        for a in actions[:10]:
            print(f"  [{a.get('action','')}] {a.get('target','')}: "
                  f"{'[OK]' if a.get('executed') else '[FAIL]'} {a.get('result','')[:80]}")

    # 打印存档树中已采纳的条目
    adopted = engine.archive.adopted_entries()
    if adopted:
        print(f"\n已采纳的进化条目 ({len(adopted)} 个):")
        for e in adopted[:5]:
            prop = e.get("proposal", {})
            print(f"  Round {e.get('round','')}: {prop.get('name','')} "
                  f"-> {prop.get('remedy','')[:80]}")
            actions_in_entry = prop.get("evolution_actions", [])
            if actions_in_entry:
                for act in actions_in_entry[:2]:
                    print(f"    action: [{act.get('action','')}] {act.get('target','')}: "
                          f"{act.get('result','')[:80]}")

    print()
    print("=" * 70)
    if rsi_status["halted"]:
        print("  [WARN] RSI 循环已停机（不变量违反）")
    else:
        print("  [OK] RSI 递归自进化测试完成！")
    print("=" * 70)

    # 清理
    shutil.rmtree(_TEST_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
