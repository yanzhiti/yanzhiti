# -*- coding: utf-8 -*-
import json
from auto_evolve.engine import feature_registry

CASES = json.loads('[{"args": [{"id": "r1", "payload": {"a": 1, "b": 2}}, {"valid": true}, {"changed_fields": [], "repaired_payload": {"a": 1, "b": 2}}, {"requires_reject": false}, {"decision": "allow"}], "expect": {"decision": "allow", "reasons": []}}, {"args": [{"id": "r2", "payload": {"a": 1, "b": 2}}, {"valid": true}, {"changed_fields": [], "repaired_payload": {"a": 1, "b": 3}}, {"requires_reject": false}, {"decision": "allow"}], "expect": {"decision": "review", "reasons": ["repair_scope_mismatch"]}}]')

BEHAVIOR_RUBRIC = json.loads('["相同输入多次运行返回完全相同的结果，且不修改任何输入对象。", "当修复后载荷未改动声明影响范围外的字段且各裁定一致时，返回放行决策且不一致原因列表为空。", "当修复后载荷改动了声明影响范围外的字段时，返回复核决策，并在不一致原因中包含修复影响范围不一致。", "返回结果仅包含决策与不一致原因两个字段，原因列表顺序确定。"]')

def test_behavior_rubric_declared():
    # 验收测试以 behavior_rubric 为输入：条款必须随测试固化（实现无关）。
    assert BEHAVIOR_RUBRIC and all(isinstance(x, str) and x.strip()
                                   for x in BEHAVIOR_RUBRIC)

def test_contract_cases():
    for c in CASES:
        got = feature_registry.call('processor_replay_determinism_auditor', *c['args'])
        assert got == c['expect'], (
            'args=%r expect=%r got=%r' % (c['args'], c['expect'], got))

