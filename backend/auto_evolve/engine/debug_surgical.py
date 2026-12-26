# -*- coding: utf-8 -*-
"""调试脚本：用真实 RSI LLM 跑一次外科式编辑，打印每一步的中间产物。"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from .llm_rsi import LlmClient, EvolutionExecutor
from .agent_dev import AgentSourceEvolutionExecutor

ENGINE_DIR = os.path.dirname(os.path.abspath(__file__))
AUTO_EVOLVE_DIR = os.path.dirname(ENGINE_DIR)
PROJECT_ROOT = os.path.dirname(AUTO_EVOLVE_DIR)
DATA_DIR = os.path.join(ENGINE_DIR, "data")

def load_rsi_cfg():
    path = os.path.join(DATA_DIR, "rsi_llm.json")
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def main():
    cfg = load_rsi_cfg()
    print(f"[cfg] base_url={cfg.get('base_url')} model={cfg.get('model')} key={'***' if cfg.get('api_key') else ''}")
    llm = LlmClient(
        base_url=cfg.get("base_url") or "https://api.kilo.ai/api/gateway",
        model="inclusionai/ling-3.0-flash-vl:free",
        api_key=cfg.get("api_key") or "",
        scope="evolve",
    )
    base = EvolutionExecutor(data_dir=DATA_DIR, llm=llm)
    agent = AgentSourceEvolutionExecutor(
        data_dir=DATA_DIR,
        llm=llm,
        base_executor=base,
        state_store=None,
        mentor_goal="完成《成长视角下的自我审视-详细规划》8.2.3：在 skill_atoms.py 的 SkillComposer 中实现依赖图构建、Kahn 拓扑排序、DFS 循环依赖检测与最小循环路径返回",
    )
    target = "auto_evolve/engine/skill_atoms.py"
    full = os.path.join(PROJECT_ROOT, target)
    old_content = open(full, "r", encoding="utf-8").read()
    print(f"[file] {target} size={len(old_content)} lines={old_content.count(chr(10))+1}")

    index = agent._structure_index(old_content)
    print(f"[index] funcs={len(index['funcs'])} classes={len(index['classes'])}")
    # 找 SkillComposer 类
    sc = index["classes"].get("SkillComposer")
    if sc:
        print(f"[SkillComposer] L{sc['start']}-L{sc['end']} methods={list(sc['methods'].keys())[:20]}")
    else:
        # 打印类名看看
        print("[classes]", list(index["classes"].keys())[:30])

    # 直接测逐成员协议（单次请求已被证实对 kilo 推理模型太重）
    new_content = agent._surgical_per_member(target, old_content, index, agent.mentor_goal, debug=True)
    if new_content:
        print(f"\n[SUCCESS] 外科式编辑产出 {len(new_content)} bytes")
        tmp = full + ".surgical.out"
        open(tmp, "w", encoding="utf-8").write(new_content)
        print(f"[saved] {tmp}")
    else:
        print("\n[FAILED] 外科式编辑无有效产出")
        # 打印聚焦索引效果
        focused = agent._render_focused_index(target, index, agent.mentor_goal)
        print(f"[focused_index] {len(focused)} chars vs full {len(agent._render_index(target, index))} chars")

if __name__ == "__main__":
    main()
