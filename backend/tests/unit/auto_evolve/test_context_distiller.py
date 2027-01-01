# -*- coding: utf-8 -*-
"""语义上下文精简的单元 + 接线测试（2026-12-13）。

接线判据（不是只测纯函数）：
  - 用**真实存档**驱动 cluster_recent_errors，必须拿到非平凡簇；
  - 用**真实存档**驱动 _build_evolve_prompt，prompt 必须比旧的整段 json 更小；
  - 用真实 prompt 驱动 _truncate_messages，紧预算下红线 section 必须存活。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(_ROOT))

from auto_evolve.engine.context_distiller import (
    compress_proposals,
    cluster_recent_errors,
    distill_message_content,
    format_error_clusters,
    normalize_error,
)
from auto_evolve.engine.llm_rsi import LlmClient, _build_evolve_prompt


ARCHIVE = (
    _ROOT / "auto_evolve" / "engine" / "data" / "evolution_archive.jsonl"
)

_LEDGER_SKIP = pytest.mark.skipif(
    not ARCHIVE.exists(),
    reason="MERGED 未携带 07 生产账本 evolution_archive.jsonl；真实数据护栏保留，见 reports/m4-merge-iteration.md",
)


def _real_proposals(n: int = 12) -> list[dict]:
    rows = []
    with ARCHIVE.open(encoding="utf-8", errors="replace") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    out = [r.get("proposal") for r in rows[-n:] if r.get("proposal")]
    return out


def test_compress_keeps_start_and_recent():
    props = [{"name": f"p{i}", "target": "t", "remedy": "r" * 30,
              "confidence": 0.5} for i in range(12)]
    compact, stats = compress_proposals(props, max_entries=5)
    assert [p["name"] for p in compact] == ["p0", "p8", "p9", "p10", "p11"]
    assert stats.original_chars > stats.distilled_chars
    assert stats.proposal_count == 12


def test_compress_strips_noisy_result_tail():
    props = [{
        "name": "fix", "target": "json_parser", "remedy": "x",
        "evolution_actions": [{
            "action": "improve_own_code",
            "target": "auto_evolve/engine/json_parser.py",
            "result": "源码进化成功: auto_evolve/engine/json_parser.py "
                      "(安全等级=yellow, 耗时=86416ms)",
        }],
    }]
    compact, _ = compress_proposals(props)
    result = compact[0]["actions"][0]["result"]
    assert "耗时" not in result
    assert "86416" not in result


def test_normalize_error_abstracts_file_and_numbers():
    a = "源码进化失败: auto_evolve/engine/json_parser.py → 门[M-RATE-LIMIT]: 今日修改 8 次已达上限 8"
    b = "源码进化失败: auto_evolve/engine/veto_gate.py → 门[M-RATE-LIMIT]: 今日修改 3 次已达上限 3"
    assert normalize_error(a) == normalize_error(b)
    assert "<FILE>" in normalize_error(a)


def test_cluster_threshold_and_cap():
    base = "源码进化失败: auto_evolve/engine/x.py → 门[M-CONSTITUTION]: 宪法文件"
    errors = [base] * 3 + ["偶发错误 A", "偶发错误 B", "偶发错误 C", "偶发错误 D"]
    clusters, total = cluster_recent_errors(errors, threshold=0.3, max_clusters=3)
    assert total == 7
    assert len(clusters) == 1
    assert clusters[0][1] == 3
    assert clusters[0][2] == pytest.approx(0.429, abs=0.002)


def test_format_error_clusters_is_empty_below_threshold():
    assert format_error_clusters([], 10) == ""


def test_distill_keeps_high_priority_sections():
    content = (
        "前言\n"
        "## 系统上下文\nctx\n"
        "## 任务\ndo it\n"
        "## 输出格式（严格 JSON）\n[]\n"
        "## 红线文件（绝对禁止）\nrsi_loop.py\n"
        "## 历史经验（复用成功模式，避免重复犯错）\n" + "旧记录" * 500 + "\n"
        "## 程序数据库灵感\n" + "老 diff" * 500 + "\n"
    )
    out, stats = distill_message_content(content, budget_chars=800)
    assert len(out) <= 800
    assert "红线文件（绝对禁止）" in out
    assert "输出格式（严格 JSON）" in out
    assert "旧记录" * 500 not in out
    assert stats.dropped_sections


@_LEDGER_SKIP
def test_real_archive_errors_produce_nontrivial_cluster():
    """生产数据判据：真实失败记录必须聚出非平凡簇（否则是死代码）。"""
    from auto_evolve.engine.archive import EvolutionArchive

    items: list[str] = []
    for entry in EvolutionArchive().recent(limit=60):
        for act in ((entry.get("proposal") or {}).get("evolution_actions") or []):
            if isinstance(act, dict):
                res = str(act.get("result", "") or "")
                if res and ("失败" in res or "拒绝" in res or "无效" in res):
                    items.append(res)
    clusters, total = cluster_recent_errors(items)
    assert len(items) >= 10
    assert clusters, f"真实失败 {len(items)} 条却零聚类 → 阈值/归一化把机制变成死代码"
    assert all(ratio >= 0.15 for _, _, ratio in clusters)


@_LEDGER_SKIP
def test_prompt_wiring_on_real_archive_data():
    """真实数据驱动生产 prompt 构建，验证精简确已进入调用路径。"""
    props = _real_proposals(12)
    assert props, "真实存档没有可用候选"
    prompt = _build_evolve_prompt(props, "接线测试")
    old_size = len(json.dumps(props, ensure_ascii=False, indent=2))
    assert old_size > 3000
    assert "红线文件（绝对禁止）" in prompt
    assert "小补丁生成协议" in prompt
    # 精简后候选段必须显著小于旧整段 json（旧口径 props 占 prompt 约 41%）。
    compact, stats = compress_proposals(props)
    assert stats.distilled_chars < old_size * 0.35
    assert len(compact) <= 5
    # 错误聚类 section 是条件注入：真实数据达阈值时必须出现。
    # 签名已抽象掉文件名（能抽象出 <FILE> 就抽象），但是否出现 <FILE> 取决于
    # 真实失败里有没有 .py 路径；硬性不变量是「签名里不得漏出裸 .py 路径」。
    if "高频重复错误" in prompt:
        error_block = prompt.split("高频重复错误", 1)[1]
        sig_lines = [ln for ln in error_block.splitlines()
                     if ln.startswith("- ") and "（" in ln]
        assert sig_lines, "section 存在但没有任何簇签名行"
        assert all(".py" not in ln for ln in sig_lines), sig_lines


def test_normalize_error_keeps_gate_line_of_multiline_result():
    """多行 result 里，真正的失败原因是带「失败/拒绝/无效」的那一行。"""
    raw = (
        "观测增强已记录: scan_rule={'name': 'backend_connectivity_health', "
        "'sources': ['search_documents', 'fetch_webpage']} feedback_source=\n"
        "[机器验收门拒绝·失败] no_py_target_files → 已回滚"
    )
    assert normalize_error(raw) == "[机器验收门拒绝·失败] no_py_target_files → 已回滚"


def test_cluster_ignores_action_echo_prefix():
    """前缀回显不同、失败行相同 → 必须聚成同一条簇（否则阈值永远达不到）。"""
    a = ("观测增强已记录: scan_rule={'name': 'a'} feedback_source=\n"
         "[机器验收门拒绝·失败] no_py_target_files → 已回滚")
    b = ("重试规则已记录: target=search_documents, params={'max_attempts': 3}\n"
         "[机器验收门拒绝·失败] no_py_target_files → 已回滚")
    clusters, total = cluster_recent_errors([a, b], threshold=0.5)
    assert total == 2
    assert len(clusters) == 1
    assert clusters[0][1] == 2
    assert clusters[0][2] == 1.0


@_LEDGER_SKIP
def test_truncate_wiring_keeps_redline_under_tight_budget():
    """真实 prompt 在紧预算下仍保留红线——证明语义截断接在生产路径上。"""
    adapter = LlmClient()
    prompt = _build_evolve_prompt(_real_proposals(8), "接线测试")
    messages = [{"role": "system", "content": "sys"},
                {"role": "user", "content": prompt}]
    out = adapter._truncate_messages(messages, budget_tokens=900)
    user_text = out[-1]["content"]
    assert len(user_text) < len(prompt)
    assert "红线文件（绝对禁止）" in user_text
    assert "输出格式（严格 JSON）" in user_text
