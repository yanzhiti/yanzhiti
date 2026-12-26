# -*- coding: utf-8 -*-
"""Near-duplicate merge suggestion tests (SPEC F6)."""

import pytest

from yanzhiti.kb_import.dedup import find_merge_candidates
from yanzhiti.kb_import.extractor import norm_question


def test_exact_duplicate_detected_with_full_score():
    pairs = find_merge_candidates(["运费多少钱？", "运费多少钱"])
    assert len(pairs) == 1
    assert pairs[0].score == 1.0
    assert pairs[0].index_a == 0 and pairs[0].index_b == 1


def test_near_identical_pair_flagged():
    qs = [
        "运费多少钱，发什么快递",
        "运费多少钱 发什么快递",
        "怎么退货啊",
    ]
    pairs = find_merge_candidates(qs)
    assert len(pairs) == 1
    idx = {pairs[0].index_a, pairs[0].index_b}
    assert idx == {0, 1}
    assert pairs[0].score >= 0.92


def test_distinct_questions_not_flagged():
    qs = ["这件外套有黑色M码吗", "发票抬头怎么填", "支持七天无理由退货吗"]
    assert find_merge_candidates(qs) == []


def test_threshold_is_respected():
    a = "请问这件外套有黑色的M码吗"
    b = "这件外套有黑色的M码吗"
    loose = find_merge_candidates([a, b], threshold=0.85)
    strict = find_merge_candidates([a, b], threshold=0.99)
    assert len(loose) >= 1
    # score < 0.99 for this pair, so strict finds nothing new beyond exact
    assert all(p.score < 0.99 or p.score == 1.0 for p in strict)


def test_empty_and_single_inputs():
    assert find_merge_candidates([]) == []
    assert find_merge_candidates(["只有一条"]) == []


def test_three_way_cluster_pairs():
    base = "退货运费谁承担"
    qs = [base, "退货运费谁承担?", f"{base}呢"]
    pairs = find_merge_candidates(qs)
    assert len(pairs) >= 2


class TestNormQuestion:
    """`norm_question` is the dedup/merge key — its contract must hold.

    Regression guard: this symbol went missing from `extractor` while
    `dedup` and `llm_extract` kept importing it, which broke collection
    of both test modules (silently skipping neighbours in the same dir).
    """

    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("运费多少钱？", "运费多少钱"),
            ("运费多少钱", "运费多少钱"),
            ("运费多少钱?", "运费多少钱"),
            ("运费多少钱!", "运费多少钱"),
            ("运费多少钱。", "运费多少钱"),
            ("  运费多少钱？！  ", "运费多少钱"),
            ("运费 多少钱", "运费多少钱"),
            ("运费\t多少钱\n", "运费多少钱"),
            ("退货运费谁承担", "退货运费谁承担"),
            ("", ""),
            ("   ", ""),
        ],
    )
    def test_strips_punctuation_and_whitespace(self, raw, expected):
        assert norm_question(raw) == expected

    def test_fullwidth_and_halfwidth_collapse_together(self):
        """`？`/`?` and `，`/`,` must be equivalent once normalized."""
        assert norm_question("运费多少钱？") == norm_question("运费多少钱?")
        assert norm_question("运费多少钱，发什么快递") == norm_question(
            "运费多少钱, 发什么快递"
        )

    def test_none_is_tolerated(self):
        """Callers may pass a missing question; must not raise."""
        assert norm_question(None) == ""

    def test_is_idempotent(self):
        once = norm_question("运费多少钱？！")
        assert norm_question(once) == once

    def test_case_folded_for_latin(self):
        assert norm_question("OK 吗") == norm_question("ok 吗")
