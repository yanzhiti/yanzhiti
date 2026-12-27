# -*- coding: utf-8 -*-
import json
from auto_evolve.engine import feature_registry

CASES = json.loads('[{"args": [[{"id": "a", "entity": "e1"}, {"id": "b", "entity": "e2"}, {"id": "c", "entity": "e3"}, {"id": "d", "entity": "e4"}], [{"id": "a", "admitted": true}, {"id": "b", "admitted": true}, {"id": "c", "admitted": false}, {"id": "d", "admitted": true}], [{"id": "c", "quarantined": true}], [{"id": "d", "compensable": false}], [{"id": "a", "resume": true, "causality_layer": 0}, {"id": "b", "resume": true, "causality_layer": 1}], 2], "expect": {"immediate_replay": [["a"], ["b"]], "upstream_input_required": ["c"], "manual_review": ["d"], "permanent_termination": []}}, {"args": [[], [], [], [], [], 50], "expect": {"immediate_replay": [], "upstream_input_required": [], "manual_review": [], "permanent_termination": []}}]')

BEHAVIOR_RUBRIC = json.loads('["所有输入记录按 id 恰好进入一个分组，不丢失不重复，四个分组互不重叠。", "immediate_replay 仅含 admitted=true、未隔离、可补偿、checkpoint resume=true 且无重复失败无新证据的记录，按 causality_layer 升序、同层按输入序排列，每批长度不超过 max_batch_size。", "upstream_input_required 按输入序排列，收录 admitted=false 或 quarantined=true 的记录；manual_review 按输入序排列，收录 admitted=true、未隔离但 compensable=false 的记录；permanent_termination 按输入序排列。", "相同输入多次运行输出完全一致；空输入返回四个空列表。"]')

def test_behavior_rubric_declared():
    # 验收测试以 behavior_rubric 为输入：条款必须随测试固化（实现无关）。
    assert BEHAVIOR_RUBRIC and all(isinstance(x, str) and x.strip()
                                   for x in BEHAVIOR_RUBRIC)

def test_contract_cases():
    for c in CASES:
        got = feature_registry.call('processor_replay_recovery_planner', *c['args'])
        assert got == c['expect'], (
            'args=%r expect=%r got=%r' % (c['args'], c['expect'], got))

