# -*- coding: utf-8 -*-
"""`_resolve_old_text` 分级匹配测试 —— 防止 diff 路径退回「一不中就重写整文件」。

## 为什么必须有这份测试

`EvolutionExecutor._modify_source_diff` 里，old_text 一旦匹配不上就会降级到
`_regenerate_whole_file`（max_tokens=6000，本机 ~20 tok/s ≈ 300 秒）。
而 CRLF/LF 差异这种纯格式噪声就足以造成误判 —— 仓库换行混用，
`open(..., encoding="utf-8")` 又把 content 归一成 `\\n`，LLM 回传却常带 `\\r\\n`。

于是 `_resolve_old_text` 提供三级兜底。本测试锁定这三级各自的行为，
尤其锁死「命中到的片段必须是 content 的真实子串、替换后仍是合法 Python」，
因为把 new_text 打到错位置比直接失败更危险。

## 变异对照

把调用点改回 `(old_text if old_text in content else None)` 后，
`\\r\\n` 相关两条必须变红 —— 已在改动时实测确认，不是假绿。
"""
import ast

import pytest

from auto_evolve.engine.llm_rsi import _resolve_old_text

CONTENT = "def foo():\n    x = 1\n    return x\n\ndef bar():\n    pass\n"
NEW = "    x = 2\n    return x\n"


@pytest.mark.parametrize("label,old,expect_strategy", [
    ("精确一致", "    x = 1\n    return x\n", "exact"),
    ("LLM回传CRLF", "    x = 1\r\n    return x\r\n", "newline-normalized"),
    ("行尾空格", "    x = 1  \n    return x \n", "trailing-ws-tolerant"),
    ("CRLF+行尾空格", "    x = 1  \r\n    return x\r\n", "trailing-ws-tolerant"),
    ("CR 老式换行", "    x = 1\r    return x\r", "newline-normalized"),
])
def test_small_format_noise_still_matches(label, old, expect_strategy):
    """纯格式噪声不该触发昂贵的整文件重写。"""
    frag, how = _resolve_old_text(CONTENT, old)
    assert frag is not None, f"{label}: 应当命中，实际未命中"
    assert how == expect_strategy, f"{label}: 策略应为 {expect_strategy}，实际 {how}"
    # 命中片段必须是原文的真实子串，否则替换会打到错误位置
    assert frag in CONTENT, f"{label}: 命中片段不是原文子串"
    # 替换结果必须仍是合法 Python：打到错位置通常就编译不过
    replaced = CONTENT.replace(frag, NEW, 1)
    ast.parse(replaced)
    assert replaced.count("x = 2") == 1, f"{label}: 替换未精确落到目标处"


def test_leading_newline_variants_do_not_hit_exact_but_do_resolve():
    """改前进化的对照组：这些输入在旧的 `old_text not in content` 下必然为 False。"""
    for old in ["    x = 1\r\n    return x\r\n", "    x = 1  \r\n    return x\r\n"]:
        assert old not in CONTENT, "旧逻辑下应判定为不匹配，否则本测试失去意义"
        assert _resolve_old_text(CONTENT, old)[0] is not None


@pytest.mark.parametrize("old", [
    "    x = 999\n",
    "def nope():\n    return 0\n",
    "这个文本不在文件里",
    "def foo():",  # 存在但本用例期望整体语义，单独看下面
])
def test_unmatched_text_still_returns_none(old):
    """真正不存在的内容必须判 None —— 不能为了少降级而乱配。"""
    frag, how = _resolve_old_text(CONTENT, old)
    if old == "def foo():":
        # 单行且确实存在，应当 exact 命中
        assert how == "exact"
        return
    assert frag is None
    assert how == "no-match"


def test_empty_old_text():
    assert _resolve_old_text(CONTENT, "") == (None, "empty")


def test_resolved_fragment_preserves_original_newlines():
    """第 3 级必须还原**原文**里的换行，而不是用 normalized 文本去替换。"""
    frag, how = _resolve_old_text(CONTENT, "    x = 1  \r\n    return x\r\n")
    assert how == "trailing-ws-tolerant"
    # 原文段落里不应凭空引入 \\r
    assert "\r" not in frag
    assert frag == "    x = 1\n    return x"
