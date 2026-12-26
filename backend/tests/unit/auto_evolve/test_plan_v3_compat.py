"""火山方舟 /api/plan/v3 端点兼容与三处模型配置一致性。"""
from __future__ import annotations


def test_plan_v3_omits_temperature_for_every_effort():
    from auto_evolve.engine.llm_rsi import apply_plan_v3_compat

    for effort in ("none", "", "low"):
        payload = {"model": "kimi-k3.2-flash", "temperature": 0.2, "max_tokens": 1000}
        out = apply_plan_v3_compat(
            payload, "https://ark.cn-beijing.volces.com/api/plan/v3", effort)
        assert "temperature" not in out
        assert out["model"] == "kimi-k3.2-flash"
        assert out["max_tokens"] == 1000


def test_other_endpoints_untouched():
    from auto_evolve.engine.llm_rsi import apply_plan_v3_compat

    for url in ("http://127.0.0.1:1234/v1", "https://api.kilo.ai/api/gateway"):
        payload = {"model": "t1", "temperature": 0.3}
        assert apply_plan_v3_compat(payload, url, "none") == {
            "model": "t1", "temperature": 0.3}


def test_watchdog_model_matches_launch_spec_and_cmd():
    import rsi_watchdog

    ok, detail = rsi_watchdog.start_cmd_model_ok()
    assert ok, detail


def test_plan_v3_availability_probes_chat_not_models(monkeypatch):
    import io
    import json
    import urllib.request
    from auto_evolve.engine.llm_rsi import LlmClient

    seen = []

    class _Resp:
        def read(self):
            return b'{}'

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _fake_urlopen(req, timeout=None):
        seen.append((req.full_url, json.loads(req.data.decode("utf-8"))))
        return _Resp()

    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
    client = LlmClient(
        base_url="https://ark.cn-beijing.volces.com/api/plan/v3",
        model="kimi-k3.2-flash", api_key="fake")
    assert client.is_available() is True
    assert len(seen) == 1
    url, body = seen[0]
    assert url.endswith("/chat/completions")
    assert "temperature" not in body
    assert body["max_tokens"] == 1
