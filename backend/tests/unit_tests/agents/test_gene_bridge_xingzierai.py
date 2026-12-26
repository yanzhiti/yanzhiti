# -*- coding: utf-8 -*-
"""跨仓库对接 XINGZIERAI agent_evolving 的拉马克回流桥（test_gene_bridge_xingzierai）。

验证：
1. build_evolution_delta 把本地三类经验源（原则耦合/经验库/世界模型）映射成
   XINGZIERAI 兼容的 {"rules":[{id,uses,success,priority}]}；
2. _slug 把任意原则/工具名压成安全基因定律 id 片段；
3. push_to_xingzierai 在 bridge 未启用 / XINGZIERAI 未配置时安全跳过不抛错；
4. pull_and_redeliver 在平台 gene.json 缺失时安全跳过不抛错。
"""

import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# bridge 实现在 YANZHITI04_local/src/yanzhiti/gene/（与 YANZHITI04 同级），
# 直接以文件路径加载，避免 YANZHITI04/src/yanzhiti 包抢先注册导致
# yanzhiti.gene 解析到错误副本。
WORKSPACE = ROOT.parent  # 衍智体/
LOCAL_GENE = WORKSPACE / "YANZHITI04_local" / "src" / "yanzhiti" / "gene"
sys.path.insert(0, str(LOCAL_GENE.parent.parent))
sys.path.insert(0, str(ROOT / "src"))

import importlib.util
import pytest

_BRIDGE_PATH = LOCAL_GENE / "bridge_xingzierai.py"

# 当外部仓库 YANZHITI04_local 不存在时，整个模块标记为 skip
_skip_no_bridge = pytest.mark.skipif(
    not _BRIDGE_PATH.exists(),
    reason="YANZHITI04_local bridge_xingzierai.py not available"
)


def _load_bridge():
    spec = importlib.util.spec_from_file_location(
        "yz_gene_bridge_xingzierai", str(_BRIDGE_PATH)
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


if _BRIDGE_PATH.exists():
    _bridge = _load_bridge()
    build_evolution_delta = _bridge.build_evolution_delta
    push_to_xingzierai = _bridge.push_to_xingzierai
    pull_and_redeliver = _bridge.pull_and_redeliver
    _slug = _bridge._slug
else:
    # 占位，避免 import 错误；所有测试会被 _skip_no_bridge 跳过
    build_evolution_delta = None
    push_to_xingzierai = None
    pull_and_redeliver = None
    _slug = None


def _write_experience(tmp_root: str):
    """在 tmp_root/experience 下写三源假数据。"""
    exp = os.path.join(tmp_root, "experience")
    os.makedirs(exp, exist_ok=True)
    # ① 原则耦合
    coupling = {
        "co": {"PREF:coding": {"growth:verify": 5, "growth:plan": 2}},
        "uses": {"PREF:coding": 10, "growth:verify": 8, "growth:plan": 3},
    }
    with open(os.path.join(exp, "principle_coupling.json"), "w", encoding="utf-8") as f:
        json.dump(coupling, f, ensure_ascii=False)
    # ② 经验库 playbook
    with open(os.path.join(exp, "news.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({
            "task_type": "news", "intent_summary": "x",
            "uses": 12, "successes": 10, "priority": 7.5,
        }) + "\n")
    # ③ 世界模型推演
    rows = [
        {"tool_name": "web.search", "risk_level": 1, "created_at": 2},
        {"tool_name": "web.search", "risk_level": 0, "created_at": 1},
        {"tool_name": "file.write", "risk_level": 3, "created_at": 3},
    ]
    with open(os.path.join(exp, "world_model_log.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return exp


@_skip_no_bridge
def test_build_evolution_delta_maps_three_sources(monkeypatch, tmp_path):
    exp = _write_experience(str(tmp_path))
    # 让 bridge 读临时数据根
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    monkeypatch.setenv("YANZHITI_GENE_BRIDGE_ENABLED", "0")  # 仅构建 delta，不真正 push

    delta = build_evolution_delta()
    rules = {r["id"]: r for r in delta["rules"]}
    assert "rules" in delta

    # 原则耦合 → law_pref_*
    pref_rule = rules.get("law_pref_pref_coding__growth_verify")
    assert pref_rule is not None, rules.keys()
    assert pref_rule["uses"] == 5  # 共现次数
    assert pref_rule["success"] == 5  # min(共现, 簇使用)
    assert pref_rule["priority"] > 0

    # 经验库 → law_exp_*
    exp_rule = rules.get("law_exp_news")
    assert exp_rule is not None
    assert exp_rule["uses"] == 12
    assert exp_rule["success"] == 10

    # 世界模型 → law_wm_*
    wm_rule = rules.get("law_wm_web_search")
    assert wm_rule is not None
    assert wm_rule["uses"] == 2  # 两次推演
    assert wm_rule["success"] == 2  # 均低风险(risk<2)


@_skip_no_bridge
def test_slug_sanitizes_names():
    assert _slug("PREF:coding") == "pref_coding"
    assert _slug("web.search") == "web_search"
    assert _slug("a/b-c d") == "a_b_c_d"
    assert _slug("") == "x"
    # 连续分隔符折叠
    assert _slug("a::b--c") == "a_b_c"


@_skip_no_bridge
def test_push_skips_when_bridge_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("YANZHITI_GENE_BRIDGE_ENABLED", "0")
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    res = push_to_xingzierai()
    assert res["ok"] is False
    assert res["subprocess"] is None


@_skip_no_bridge
def test_push_skips_when_xingzierai_unconfigured(monkeypatch, tmp_path):
    monkeypatch.setenv("YANZHITI_GENE_BRIDGE_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    # XINGZIERAI_REPO 指向不存在目录 → 应安全跳过
    monkeypatch.setenv("XINGZIERAI_REPO", str(tmp_path / "no_such_repo"))
    monkeypatch.setenv("XINGZIERAI_PARENT_GENE", str(tmp_path / "no_gene.json"))
    res = push_to_xingzierai()
    assert res["ok"] is False
    assert res["subprocess"] is None


@_skip_no_bridge
def test_pull_skips_when_gene_missing(monkeypatch, tmp_path):
    monkeypatch.setenv("YANZHITI_GENE_BRIDGE_ENABLED", "1")
    monkeypatch.setenv("YANZHITI_DATA_ROOT", str(tmp_path))
    # 平台回灌 gene.json 不存在 → 安全跳过
    res = pull_and_redeliver(platform_gene_json=str(tmp_path / "missing_gene.json"))
    assert res["ok"] is False
    assert res["delivered_to"] is None
