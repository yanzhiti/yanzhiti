# -*- coding: utf-8 -*-
"""证明统计埋点在**真实调用路径**上被触发，不是死代码。

前一组测试（test_diff_stats.py）只验证了统计 API 本身的算术正确性 ——
那不能证明埋点在生产里有消费者。这里直接驱动 EvolutionExecutor
真实的 _modify_source_diff：用仓库里真实存在的文件，走真实的分支判定，
再回头读计数。

安全前提：llm=None 时 _regenerate_whole_file 会立即返回而未调用任何 LLM，
因此本测试不会发起模型请求。
"""
import os

import pytest

from auto_evolve.engine.llm_rsi import (
    EvolutionAction,
    EvolutionExecutor,
    _resolve_old_text,
)

# project_root 由 llm_rsi.py 的 __file__ 向上推导，落在仓库根；
# 这里用仓库里真实存在的源文件，保证 `文件不存在` 分支不会被触发。
REAL_FILE = os.path.join("auto_evolve", "engine", "vulkan_server.py")


@pytest.fixture(autouse=True)
def isolated_stats():
    EvolutionExecutor.reset_diff_stats()
    yield
    EvolutionExecutor.reset_diff_stats()


def _action(old_text="", new_text="", **params):
    p = {"file_path": REAL_FILE, "new_text": new_text}
    if old_text is not None:
        p["old_text"] = old_text
    p.update(params)
    return EvolutionAction(action="modify_source_diff", target="t", params=p)


def _file_content():
    import os as _os
    from auto_evolve.engine import llm_rsi
    root = _os.path.dirname(_os.path.dirname(_os.path.abspath(llm_rsi.__file__)))
    parent = _os.path.dirname(root)
    if _os.path.exists(_os.path.join(parent, "src")) or \
       _os.path.exists(_os.path.join(parent, "auto_evolve")):
        root = parent
    with open(_os.path.join(root, REAL_FILE), "r", encoding="utf-8") as f:
        return f.read()


def test_real_file_fragment_resolves_exact():
    """真实文件中的真实片段应命中 exact —— 说明容差不会常态生效、只在失真时才介入。

    诚实标注：本用例验证的是 _resolve_old_text 在真实数据上的行为，
    **不是**「_modify_source_diff 命中时会计数」的那条生产路径
    （走那条会真的触发 SourceCodeEvolutionExecutor 写盘，不适合放进单测）。
    后者由 _modify_source_diff 内的 self.record_diff_match(how) 源码位置保证。
    """
    content = _file_content()
    frag = content.split("\n")[0] + "\n"
    matched, how = _resolve_old_text(content, frag)
    assert matched is not None
    assert how == "exact"

    # 同一片段换成 CRLF 形态（LLM 回传常见）后应改走容差而非失败
    crlf = frag.replace("\n", "\r\n")
    assert _resolve_old_text(content, crlf)[0] is not None


def test_real_fallback_path_is_counted():
    """真实文件 + 绝不存在的 old_text -> 走真实降级路径，必须被计数。

    这是「埋点是否活着」的关键证据：整条链路不 mock 任何协作者，
    只是 llm=None 让最终重写被安全拒绝。
    """
    ex = EvolutionExecutor(data_dir="unused")
    res = ex._modify_source_diff(
        _action(old_text="__绝不存在的片段_MARKER__", new_text="REPLACED")
    )
    # 确实降级到了整文件重写（被 llm 缺失挡下），而不是别的分支
    assert "行号替换被拒绝" in res, res
    stats = EvolutionExecutor.diff_match_stats()
    assert stats.get("fallback-to-rewrite") == 1, stats


def test_real_missing_file_is_not_counted_as_fallback():
    """文件不存在时不得被误记为降级 —— 否则降级率会虚高。

    2026-12-23 P0-2 起：白名单校验在「文件不存在」之前就先拒了
    （no/such/file.py 不在允许自身修改清单）—— 同样是早退、不计数；
    断言只认意图（拒绝 + 不记降级），不再绑定具体文案。
    """
    ex = EvolutionExecutor(data_dir="unused")
    res = ex._modify_source_diff(
        EvolutionAction(
            action="modify_source_diff", target="t",
            params={"file_path": "no/such/file.py", "old_text": "x", "new_text": "y"},
        )
    )
    assert ("文件不存在" in res) or ("被拒绝" in res), res
    assert EvolutionExecutor.diff_match_stats() == {}


def test_missing_params_short_circuits_without_count():
    """缺少必要参数时应早退且不计数。"""
    ex = EvolutionExecutor(data_dir="unused")
    assert "需要 file_path" in ex._modify_source_diff(
        EvolutionAction(action="modify_source_diff", target="t", params={})
    )
    assert EvolutionExecutor.diff_match_stats() == {}
