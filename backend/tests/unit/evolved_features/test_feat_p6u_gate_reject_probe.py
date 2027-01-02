# -*- coding: utf-8 -*-
import json
from auto_evolve.engine import feature_registry

CASES = json.loads('[{"args": [3], "expect": 6}, {"args": [0], "expect": 0}]')

BEHAVIOR_RUBRIC = json.loads('["确定性的纯函数", "输入 0 返回 0"]')

def test_behavior_rubric_declared():
    # 验收测试以 behavior_rubric 为输入：条款必须随测试固化（实现无关）。
    assert BEHAVIOR_RUBRIC and all(isinstance(x, str) and x.strip()
                                   for x in BEHAVIOR_RUBRIC)

def test_contract_cases():
    for c in CASES:
        got = feature_registry.call('p6u_gate_reject_probe', *c['args'])
        assert got == c['expect'], (
            'args=%r expect=%r got=%r' % (c['args'], c['expect'], got))

