from auto_evolve.engine import feature_registry


def test_experience_route_policy_planner_typical():
    experiences = [
        {"id": "good", "similarity": 0.95, "quality": 0.9, "age_hours": 2, "feedback": 1, "tokens": 200},
        {"id": "stale", "similarity": 0.9, "quality": 0.9, "age_hours": 5000, "feedback": 0, "tokens": 100},
        {"id": "bad_fb", "similarity": 0.8, "quality": 0.8, "feedback": -1, "tokens": 100},
        {"id": "low_q", "similarity": 0.9, "quality": 0.1, "tokens": 100},
        {"id": "mid", "similarity": 0.6, "quality": 0.6, "age_hours": 10, "tokens": 300},
    ]
    ctx = {"half_life_hours": 48}
    budget = {"max_tokens": 350, "max_items": 3}
    r1 = feature_registry.call("experience_route_policy_planner", experiences, ctx, budget)
    r2 = feature_registry.call("experience_route_policy_planner", experiences, ctx, budget)
    assert r1 == r2
    assert [x["id"] for x in r1["selected"]] == ["good"]
    assert r1["used_tokens"] == 200 <= budget["max_tokens"]
    actions = {x["id"]: x["action"] for k in ("selected", "downgraded", "skipped") for x in r1[k]}
    assert actions["low_q"] == "skip"
    assert actions["bad_fb"] == "skip"
    assert actions["stale"] in ("skip", "downgrade")
    assert r1["strategy"] == "inject"


def test_experience_route_policy_planner_boundary():
    empty = feature_registry.call("experience_route_policy_planner", [], {}, None)
    assert empty["strategy"] == "skip" and empty["selected"] == []
    zero = feature_registry.call(
        "experience_route_policy_planner",
        [{"id": "a", "similarity": 1, "quality": 1, "tokens": 10}],
        {},
        {"max_tokens": 0},
    )
    assert zero["selected"] == [] and zero["used_tokens"] == 0
    weird = feature_registry.call("experience_route_policy_planner", [None, {"id": "x", "quality": "bad"}], None, {})
    assert isinstance(weird["explanation"], str)
