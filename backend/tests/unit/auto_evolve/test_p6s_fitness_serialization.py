# -*- coding: utf-8 -*-
"""P6-S: fitness 评估串行化互斥锁 + 契约截断恢复 INFO 日志。"""

import json
import logging
import threading
import time

from auto_evolve.engine import feature_foundry as ff
from auto_evolve.engine import fitness_judge as fj


def test_evaluate_is_serialized_across_judge_instances(tmp_path):
    """两个独立 FitnessJudge 实例共用模块级锁，同一时刻只允许一个进入评估。"""
    entered_first = threading.Event()
    release_first = threading.Event()
    entered_second = threading.Event()
    state = {"active": 0, "max_active": 0, "calls": 0}
    state_lock = threading.Lock()

    def fake_inner(self, **kwargs):
        with state_lock:
            state["calls"] += 1
            idx = state["calls"]
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        if idx == 1:
            entered_first.set()
            release_first.wait(timeout=5)
        else:
            entered_second.set()
        with state_lock:
            state["active"] -= 1
        return fj.FitnessResult(ok=True, verdict="NEUTRAL")

    original = fj.FitnessJudge._evaluate_inner
    fj.FitnessJudge._evaluate_inner = fake_inner
    try:
        j1 = fj.FitnessJudge(project_root=str(tmp_path), data_dir=str(tmp_path / "d1"))
        j2 = fj.FitnessJudge(project_root=str(tmp_path), data_dir=str(tmp_path / "d2"))
        results = []

        def run(judge):
            results.append(judge.evaluate(mode="fast"))

        t1 = threading.Thread(target=run, args=(j1,))
        t2 = threading.Thread(target=run, args=(j2,))
        t1.start()
        assert entered_first.wait(timeout=3), "第一个评估未进入"
        t2.start()
        time.sleep(0.3)
        assert not entered_second.is_set(), "第二个评估未等待锁，发生并发"
        assert state["max_active"] == 1
        release_first.set()
        t1.join(timeout=5)
        t2.join(timeout=5)
        assert entered_second.is_set()
        assert len(results) == 2
        assert state["max_active"] == 1
        assert all(r.verdict == "NEUTRAL" for r in results)
    finally:
        fj.FitnessJudge._evaluate_inner = original


def test_truncation_recovery_logs_info(caplog):
    def case(i):
        return {
            "args": [[{"id": "a%d" % i}, {"id": "b%d" % i}], None],
            "expect": {"waves": [["b%d" % i]], "blocked": {}, "delayed": {}},
        }

    cases = [case(i) for i in range(3)]
    raw = ('{"cases":[' + ",".join(
        json.dumps(c, ensure_ascii=False) for c in cases)
        + ',{"args":[{"id":"z"')
    with caplog.at_level(logging.INFO, logger="yzt.engine.feature_foundry"):
        got, rubric = ff._parse_contract_bundle(raw)
    assert got == cases
    assert rubric == []
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
    assert any("契约截断恢复成功: recovered_cases=3" in m for m in msgs), msgs
