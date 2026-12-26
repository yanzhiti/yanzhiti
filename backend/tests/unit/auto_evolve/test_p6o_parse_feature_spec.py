import json

import pytest


def test_parse_feature_spec_pure_and_fenced_json():
    from auto_evolve.engine.feature_proposal import parse_feature_spec

    payload = {"name": "error_cluster", "capability": "错误签名聚类与归一化工具",
               "scope": "错误签名聚类"}
    pure = json.dumps(payload, ensure_ascii=False)
    assert parse_feature_spec(pure)["name"] == "error_cluster"
    assert parse_feature_spec("```json\n" + pure + "\n```")["name"] == "error_cluster"
    assert parse_feature_spec("说明文字\n" + pure + "\n结尾说明")["name"] == "error_cluster"


def test_parse_feature_spec_bad_input_raises_value_error():
    from auto_evolve.engine.feature_proposal import parse_feature_spec

    with pytest.raises(ValueError):
        parse_feature_spec("not json at all")
    with pytest.raises(ValueError):
        parse_feature_spec("[]")
    with pytest.raises(ValueError):
        parse_feature_spec(json.dumps({"name": "error_cluster"}))
    with pytest.raises(ValueError):
        parse_feature_spec(json.dumps({"name": "error_cluster",
                                       "capability": "错误签名聚类与归一化工具",
                                       "scope": "  "}))
    with pytest.raises(ValueError):
        parse_feature_spec("")
