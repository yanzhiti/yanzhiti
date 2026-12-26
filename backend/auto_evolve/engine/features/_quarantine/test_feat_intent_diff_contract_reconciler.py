import copy
from auto_evolve.engine import feature_registry


SOURCE = '''
def dedup_helper(items):
    return list(items)

def validate_payload(data):
    return bool(data)

def placeholder_handler(data):
    pass
'''


def test_reconcile_typical_contract_alignment():
    intents = [
        {"target": "pkg/__init__.py", "intent": "修改初始化", "expected_diff": "新增校验分支"},
        {"target": "mod.py::主处理函数", "intent": "实现主处理函数", "expected_diff": "新增校验分支"},
        {"target": "mod.py::dedup_helper", "intent": "去重输入元素", "expected_diff": "新增校验分支", "avoid_signatures": ["ledger_count", "sig_1"]},
        {"target": "mod.py::validate_payload", "intent": "改进输入处理", "expected_diff": "增加缓存命中"},
    ]
    contexts = {"pkg/__init__.py": "", "mod.py": SOURCE}
    snapshot = copy.deepcopy(intents)
    result = feature_registry.call("intent_diff_contract_reconciler", intents, contexts)
    kept = result["executable_intents"]
    assert len(kept) == 3
    assert all(not item["target_file"].endswith("__init__.py") for item in kept)
    assert all(item["target_symbol"] != "主处理函数" and item["target_symbol"] != "placeholder_handler" for item in kept)
    dedup_items = [i for i in kept if i["target_symbol"] == "dedup_helper"]
    assert len(dedup_items) == 1
    assert dedup_items[0]["change_type"] == "dedup"
    assert "去重" not in dedup_items[0]["expected_diff"] or "重复" in dedup_items[0]["expected_diff"]
    assert "校验" not in dedup_items[0]["expected_diff"]
    assert "ledger_count" not in dedup_items[0]["avoid_signatures"]
    for item in kept:
        assert item["target_symbol"] in SOURCE
        assert item["observable_contract"]["observable_behavior"]
        assert "注释" in item["expected_diff"]
    assert intents == snapshot
    assert result == feature_registry.call("intent_diff_contract_reconciler", intents, contexts)


def test_reconcile_boundary_inputs():
    assert feature_registry.call("intent_diff_contract_reconciler", [], {})["executable_intents"] == []
    blocked = {"dedup_helper"}
    res = feature_registry.call("intent_diff_contract_reconciler", [{"target": "mod.py::dedup_helper", "intent": "去重", "expected_diff": "新增校验分支"}], {"mod.py": SOURCE}, blocked)
    assert all(i["target_symbol"] != "dedup_helper" for i in res["executable_intents"])
    only_init = feature_registry.call("intent_diff_contract_reconciler", [{"target": "a/__init__.py", "intent": "x"}], {"a/__init__.py": "x = 1"})
    assert only_init["executable_intents"] == []
    assert only_init["decisions"][0]["decision"] == "switch_target"
