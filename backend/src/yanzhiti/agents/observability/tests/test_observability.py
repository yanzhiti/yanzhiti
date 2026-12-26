"""EvoAgent Observability 模块冒烟测试 - 零依赖(第三方懒加载降级)"""
import tempfile

from yanzhiti.agents.observability import (
    EvoTracer,
    SpanType,
    PromptManager,
    ConsoleExporter,
    FileExporter,
    TraceExporter,
    LangFuseIntegration,
    LangSmithIntegration,
    OTelExporter,
)


def test_tracer_span_score_export():
    tracer = EvoTracer()
    trace = tracer.start_trace("req", user_id="u1")
    with tracer.span(trace.id, "llm", SpanType.LLM) as span:
        span.input_data = {"p": "hi"}
        span.output_data = {"r": "hello"}
    tracer.add_score(trace.id, "quality", 0.95)
    scores = tracer.get_scores(trace.id)
    assert any(s.name == "quality" and s.value == 0.95 for s in scores)
    data = tracer.export_trace(trace.id)
    assert data is not None
    assert len(data.get("spans", [])) >= 1


def test_prompt_manager():
    pm = PromptManager()
    pid = pm.create_prompt("greet", "你好", version="v1")
    assert isinstance(pid, str)
    pm.update_prompt("greet", "v1", template="你好呀")
    latest = pm.get_latest_version("greet")
    assert latest == "v1"
    compiled = pm.compile_prompt("greet", "v1", {})
    assert "你好" in compiled


def test_console_exporter_export():
    exp = ConsoleExporter()
    assert isinstance(exp, TraceExporter)
    # export 接收 trace dict
    exp.export({"id": "t1", "spans": []})
    exp.close()


def test_file_exporter():
    import os
    with tempfile.TemporaryDirectory() as d:
        fe = FileExporter(path=f"{d}/trace.jsonl")
        fe.export({"id": "t1"})
        fe.close()
        assert os.path.exists(f"{d}/trace.jsonl")


def test_third_party_integrations_graceful():
    # 未安装第三方包时应优雅降级(构造或调用不抛错)
    lf = LangFuseIntegration()
    assert lf is not None
    ls = LangSmithIntegration()
    assert ls is not None
    ot = OTelExporter()
    assert ot is not None
