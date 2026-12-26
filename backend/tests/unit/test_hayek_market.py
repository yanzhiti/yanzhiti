# -*- coding: utf-8 -*-
"""Tests for the Hayek market adapter (auction + rookie boost + emergence)."""

from __future__ import annotations

from yanzhiti.agents.decision_bus.core import Bid, BidderType
from yanzhiti.market.hayek_adapter import HayekMarket, MarketDecision


def _bid(bidder_id, amount, confidence, quality):
    return Bid(bidder_id=bidder_id, bidder_type=BidderType.OPTIMIZER,
               amount=amount, confidence=confidence, estimated_quality=quality)


def test_specialist_beats_generalist_on_price_efficiency():
    # Generalist: broad but expensive + low confidence.
    # Specialist: narrow but cheap + high confidence -> should win.
    mkt = HayekMarket(rookie_grants=0)
    res = mkt.clear("t1", [
        _bid("generalist", amount=50.0, confidence=0.4, quality=0.9),
        _bid("specialist", amount=10.0, confidence=0.9, quality=0.2),
    ])
    assert isinstance(res, MarketDecision)
    assert res.winner == "specialist"
    assert res.clearing_price == 10.0


def test_rookie_boost_grants_first_win():
    mkt = HayekMarket(rookie_grants=1)
    res = mkt.clear("t1", [
        _bid("incumbent", amount=1.0, confidence=0.99, quality=0.5),
        _bid("newbie", amount=999.0, confidence=0.6, quality=0.5),
    ], rookie_ids={"newbie"})
    # newbie should win its boost despite a terrible amount
    assert res.winner == "newbie"
    assert res.rookie_won is True
    # after the boost is consumed, the incumbent wins again
    res2 = mkt.clear("t2", [
        _bid("incumbent", amount=1.0, confidence=0.99, quality=0.5),
        _bid("newbie", amount=999.0, confidence=0.6, quality=0.5),
    ], rookie_ids={"newbie"})  # still flagged, but grants exhausted
    assert res2.winner == "incumbent"
    assert res2.rookie_won is False


def test_rookie_status_counts_down():
    mkt = HayekMarket(rookie_grants=2)
    assert mkt.rookie_status("a") == 2
    mkt.clear("t", [_bid("a", 5.0, 0.7, 0.3)], rookie_ids={"a"})
    assert mkt.rookie_status("a") == 1
    mkt.clear("t", [_bid("a", 5.0, 0.7, 0.3)], rookie_ids={"a"})
    assert mkt.rookie_status("a") == 0


def test_no_boost_without_rookie_ids():
    mkt = HayekMarket(rookie_grants=3)
    # incumbent is cheaper and credible -> wins even though newbie is flagged nowhere
    res = mkt.clear("t", [
        _bid("incumbent", amount=1.0, confidence=0.99, quality=0.5),
        _bid("newbie", amount=999.0, confidence=0.6, quality=0.5),
    ])
    assert res.winner == "incumbent"
    assert res.rookie_won is False


def test_emergence_score_reflects_bidder_diversity():
    mkt = HayekMarket(rookie_grants=0)
    # two very different quality estimates => high emergence
    high = mkt.clear("t", [
        _bid("a", 5.0, 0.8, quality=0.1),
        _bid("b", 6.0, 0.8, quality=0.9),
    ])
    # two near-identical quality estimates => low emergence
    low = mkt.clear("t", [
        _bid("a", 5.0, 0.8, quality=0.5),
        _bid("b", 6.0, 0.8, quality=0.52),
    ])
    assert high.emergence_score > low.emergence_score
    assert 0.0 <= high.emergence_score <= 1.0


def test_empty_bidder_pool_yields_no_winner():
    mkt = HayekMarket()
    res = mkt.clear("t", [])
    assert res.winner == ""
    assert res.clearing_price == 0.0
