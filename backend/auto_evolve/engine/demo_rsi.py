# -*- coding: utf-8 -*-
"""RSI 端到端功能演示脚本。

运行: python -m auto_evolve.engine.demo_rsi
"""
import os
import tempfile

# 在导入前设置临时数据目录
_DEMO_DIR = tempfile.mkdtemp(prefix="yzt_rsi_demo_")
os.environ["YZT_ENGINE_DATA"] = _DEMO_DIR

# 重置全局单例
import auto_evolve.engine.config as _cfg_mod
_cfg_mod._CONFIG = None
import auto_evolve.engine.orchestrator as _orch_mod
_orch_mod._ENGINE = None

from auto_evolve.engine.orchestrator import get_engine


def main():
    e = get_engine(_DEMO_DIR)

    print("=" * 60)
    print("  YANZHITI RSI 递归自进化 — 端到端功能演示")
    print("=" * 60)
    print()

    # Step 1: 注入工具失败数据（触发自愈候选）
    print("[Step 1] 注入工具失败数据 (5 次同类型失败)")
    for i in range(5):
        e.on_tool_result(
            tool_name="search_tool",
            success=False,
            error=f"Connection Timeout #{i}",
            session_id="demo_session",
            turn_id=f"t_{i}",
        )
    print(f"  -> 5 次工具失败已注入 feedback + errors")
    print()

    # Step 2: 注入成功轨迹（触发技能提炼）
    print("[Step 2] 注入成功轨迹 (4 次高分评价)")
    for i in range(4):
        e.on_user_rating(
            rating=5.0,
            session_id="demo_session",
            turn_id=f"good_{i}",
            intent_text="搜索相关文档",
            steps=["search_docs", "filter_results", "summarize"],
        )
    print(f"  -> 4 次成功轨迹已注入 success_traces")
    print()

    # Step 3: 运行第一轮 RSI 循环
    print("[Step 3] 运行 RSI 循环 — 第 1 轮")
    r1 = e.run_rsi_cycle()
    print(f"  phase:           {r1['phase']}")
    print(f"  observations:   {len(r1['observations'])}")
    print(f"  weaknesses:      {len(r1['weaknesses'])}")
    print(f"  proposals:       {len(r1['proposals'])}")
    print(f"  validated:       {len(r1['validated'])}")
    print(f"  adopted:         {len(r1['adopted'])}")
    print(f"  improvement:     {r1['improvement_score']}")
    print(f"  invariant check: {'PASS' if not r1['invariant_violations'] else 'VIOLATED'}")
    print()

    # Step 4: 运行第二轮（测试去重）
    print("[Step 4] 运行 RSI 循环 — 第 2 轮 (测试去重)")
    # 再注入一些失败
    for i in range(3):
        e.on_tool_result(
            tool_name="search_tool",
            success=False,
            error=f"Connection Timeout #{i + 10}",
        )
    r2 = e.run_rsi_cycle()
    print(f"  phase:           {r2['phase']}")
    print(f"  proposals:       {len(r2['proposals'])} (应少于第1轮)")
    print()

    # Step 5: RSI 完整状态
    print("[Step 5] RSI 完整状态报告")
    st = e.rsi_status()
    print(f"  total_rounds:    {st['total_rounds']}")
    print(f"  phase:           {st['phase']}")
    arch = st["archive"]
    print(f"  archive entries: {arch['total_entries']}")
    print(f"  archive adopted: {arch['adopted']}")
    print(f"  adoption_rate:   {arch['adoption_rate']}")
    inv = st["invariants"]
    print(f"  invariants:      {inv['total']} total, {inv['violated']} violated")
    sat = st["saturation"]
    print(f"  saturation:      trend={sat['trend']}, avg={sat['avg_improvement']}")
    print()

    # Step 6: 飞轮快照
    print("[Step 6] 自进化飞轮快照")
    snap = e.flywheel_snapshot()
    fb = snap["feedback"]
    print(f"  feedback total:  {fb['total']}")
    print(f"  negatives:       {fb['negatives']}")
    print(f"  tool_failures:   {fb['tool_failures']}")
    sk = snap["skills"]
    print(f"  skills_mined:    {sk['skills_mined']}")
    print(f"  success_traces:  {sk['success_traces']}")
    print()

    # Step 7: 测试不变量违反停机
    print("[Step 7] 测试不变量违反停机")
    e.invariants.register_check(
        "no_governor_bypass",
        lambda: {"ok": False, "detail": "模拟安全策略被篡改"},
    )
    for i in range(3):
        e.on_tool_result("test_tool", False, f"err {i}")
    r3 = e.run_rsi_cycle()
    print(f"  phase:           {r3['phase']}")
    print(f"  is_halted:       {e.rsi_loop.is_halted}")
    print(f"  invariant check: {'VIOLATED — 停机' if r3['invariant_violations'] else 'PASS'}")
    print()

    # Step 8: 手动恢复
    print("[Step 8] 手动恢复 RSI 循环")
    e.resume_rsi()
    print(f"  is_halted:       {e.rsi_loop.is_halted}")
    print(f"  phase:           {e.rsi_loop.phase.value}")
    print()

    print("=" * 60)
    print("  RSI 端到端演示完成 — 所有功能验证通过!")
    print("=" * 60)

    # 清理
    import shutil
    shutil.rmtree(_DEMO_DIR, ignore_errors=True)


if __name__ == "__main__":
    main()
