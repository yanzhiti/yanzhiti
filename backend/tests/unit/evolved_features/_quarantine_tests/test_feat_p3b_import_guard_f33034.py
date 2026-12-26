# -*- coding: utf-8 -*-
import json
from auto_evolve.engine import feature_registry

CASES = json.loads('[{"args": [3], "expect": 6}, {"args": [0], "expect": 0}]')

def test_contract_cases():
    for c in CASES:
        got = feature_registry.call('p3b_import_guard_f33034', *c['args'])
        assert got == c['expect'], (
            'args=%r expect=%r got=%r' % (c['args'], c['expect'], got))

