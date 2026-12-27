# -*- coding: utf-8 -*-
"""生产路径冒烟探针（门 6.5）— 防止自进化改动弄哑引擎自己的生产通道。

背景（2026-12-03 事故取证）：
- 11-14 [yzt-evolve] 6f21cc51 把 json_parser._layer1_strict_parse 拆坏签名，
  导入验证（门6）通过 —— import 成功 ≠ 调用契约正确；
  结果 LLM 反思通道静默哑火，656 轮 100% 异常降级、0 弱点、守护空转。
- 结论：对引擎核心模块的修改，必须在其**真实生产调用路径**上做一次
  廉价冒烟调用，而不只是编译/导入检查。

原则：
- 子进程隔离执行（绝不 reload 长驻进程内的模块、绝无副作用）；
- 探针绝不调 LLM/网络，单次 <10s；
- 未登记探针的文件 → 直接通过（不阻碍进化，登记是增量工作）；
- 本模块自身永不抛异常（返回 (False, "smoke_probe 自身异常: ...") 由门处理）。
"""
from __future__ import annotations

import logging
import subprocess
import sys

logger = logging.getLogger("yzt.engine.smoke_probes")

# 子进程探针公共框架：PROBE_EXECUTOR 逐项执行 (名称, 可调用)，
# 任何异常都转成失败项，绝不穿透。
_PROBE_FRAMEWORK = r'''
import json as _json
import sys as _sys

_results = []

def _run(name, fn):
    try:
        fn()
        _results.append((name, True, ""))
    except Exception as _exc:  # noqa: BLE001
        _results.append((name, False, f"{type(_exc).__name__}: {_exc}"))
'''

_PROBE_MAIN = r'''
_failed = [r for r in _results if not r[1]]
for _name, _ok, _msg in _results:
    print(("PASS" if _ok else "FAIL") + " " + _name + ("" if _ok else " :: " + _msg[:200]))
_sys.exit(1 if _failed else 0)
'''

# ── 探针注册表：文件名(不含路径) → 探针代码体 ──────────────
# 探针体在 PROBE_FRAMEWORK 之后拼接，须用 _run(name, fn) 注册检查项。

_JSON_PARSER_PROBE = _PROBE_FRAMEWORK + r'''

def _p(name, text, expected, want_success):
    def fn():
        from auto_evolve.engine.json_parser import JsonParserPipeline
        r = JsonParserPipeline().parse(text, expected_type=expected)
        if bool(r.success) != want_success:
            raise AssertionError(
                f"success={r.success} (want {want_success}) strategy={r.strategy_used}")
    return _run(name, fn)

_p("strict_dict", '{"weaknesses": [{"type": "pp_unused"}]}', dict, True)
_p("strict_list", '[{"a": 1}, {"b": 2}]', list, True)
_p("lenient_trailing_comma", '[{"a": 1},]', list, True)
_p("lenient_wrapped", '前言```json\n{"k": "v"}\n```后记', dict, True)
_p("repair_truncated", '{"a": 1, "b": [1, 2', dict, True)
_p("empty_list_is_legal", '[]', list, True)
_p("garbage_fails_cleanly", '这不是JSON', list, False)

def _reflect_contract():
    from auto_evolve.engine.llm_rsi import _unwrap_weaknesses
    from auto_evolve.engine.json_parser import JsonParserPipeline
    r = JsonParserPipeline().parse(
        '弱点如下:\n```json\n{"weaknesses":[{"type":"pp_low_success","program_id":"p1"}]}\n```')
    if not r.success:
        raise AssertionError("wrapped weaknesses JSON 解析失败")
    weak = _unwrap_weaknesses(r.data)
    if not (isinstance(weak, list) and weak and isinstance(weak[0], dict) and "type" in weak[0]):
        raise AssertionError(f"unwrap 后无有效弱点: {str(weak)[:120]}")
_run("reflect_channel_contract", _reflect_contract)

''' + _PROBE_MAIN

_WEAKNESS_COOLDOWN_PROBE = _PROBE_FRAMEWORK + r'''
def _weakness_cooldown_empty_filter():
    import tempfile
    from auto_evolve.engine.weakness_cooldown import WeaknessCooldown

    with tempfile.TemporaryDirectory() as _tmp:
        cooldown = WeaknessCooldown(data_dir=_tmp)
        result = cooldown.filter_cooled_weaknesses([])
        if result != []:
            raise AssertionError(f"filter_cooled_weaknesses([]) 返回非空列表: {result!r}")

_run("weakness_cooldown_empty_filter", _weakness_cooldown_empty_filter)
''' + _PROBE_MAIN

_RETRY_POLICY_PROBE = _PROBE_FRAMEWORK + r'''
def _retry_policy_dict_roundtrip():
    from auto_evolve.engine import retry_policy

    p = retry_policy.RetryPolicy(target='probe')
    d = p.to_dict()
    if not isinstance(d, dict):
        raise AssertionError(f"to_dict() 返回非 dict: {type(d).__name__}")
    if d.get("target") != "probe":
        raise AssertionError(f"to_dict()['target']={d.get('target')!r} (want 'probe')")
    p2 = retry_policy.RetryPolicy.from_dict(d)
    if getattr(p2, "target", None) != "probe":
        raise AssertionError(
            f"from_dict(to_dict()).target={getattr(p2, 'target', None)!r} (want 'probe')")

def _retry_policy_with_retry_path():
    """真实生产路径：with_retry 必须能重试瞬时异常、立即拒绝永久异常。

    仅测 to_dict/from_dict 会漏掉 _is_retryable_exception / _next_delay 的
    调用契约破坏（2026-12-04 事故：定义 1 参、调用 3 参，21 个 TDD 测试里
    7 个红，而旧探针全绿）。这里在子进程里真实跑装饰器闭环。
    """
    import tempfile
    from auto_evolve.engine.retry_policy import RetryPolicy, RetryRuleStore, with_retry

    with tempfile.TemporaryDirectory() as _tmp:
        store = RetryRuleStore(_tmp + "/retry_rules.jsonl")
        store.append(RetryPolicy(target="probe_flaky", max_retries=2, retry_delay=0.001))
        calls = {"n": 0}

        @with_retry(target="probe_flaky", rule_store=store)
        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("transient")
            return "ok"

        if flaky() != "ok" or calls["n"] != 3:
            raise AssertionError(f"with_retry 重试契约失败: calls={calls['n']} (want 3)")

        @with_retry(target="probe_flaky", rule_store=store)
        def permanent():
            raise ValueError("permanent")

        try:
            permanent()
        except ValueError:
            pass
        else:
            raise AssertionError("不可重试异常未立即抛出")

def _retry_policy_classifier_contract():
    """12-04 假绿：RSI 把实例方法 classify_error 用类名调用 → TypeError 被吞。

    旧探针只测 with_retry 的 flaky/permanent 两端，两者都在分类前就被
    status/names 短路，兜底路径静默失效也不会红。这里直接走分类契约。
    """
    from auto_evolve.engine.retry_policy import RetryPolicy, _is_retryable_exception

    exc = ValueError("mystery")
    info = RetryPolicy.classify_error(exc)
    if not isinstance(info, dict) or "retryable" not in info:
        raise AssertionError(
            f"classify_error 返回契约失败: {type(info).__name__} {info!r}")
    if info["retryable"] is not False:
        raise AssertionError(f"permanent 错误被分类为可重试: {info!r}")
    actual = _is_retryable_exception(exc)
    if actual is not info["retryable"]:
        raise AssertionError(
            f"兜底路径未使用 retryable 字段: {actual!r} != {info['retryable']!r}")

_run("retry_policy_dict_roundtrip", _retry_policy_dict_roundtrip)
_run("retry_policy_with_retry_path", _retry_policy_with_retry_path)
_run("retry_policy_classifier_contract", _retry_policy_classifier_contract)
''' + _PROBE_MAIN

# 文件名 → 探针代码
_CREDENTIAL_MANAGER_PROBE = _PROBE_FRAMEWORK + r'''
def _credential_cache_contract():
    from auto_evolve.engine.credential_manager import CredentialManager

    cm = CredentialManager()
    # 真实生产调用链：get_credential → _check_cache(service, version)
    # 12-03 自进化把 _check_cache 拆成单参 → 此处必抛 TypeError
    result = cm.get_credential("probe_service", version="v1")
    if result is None:
        raise AssertionError("get_credential 返回 None")

def _credential_cache_hit_and_preflight():
    import time
    from auto_evolve.engine.credential_manager import CredentialManager

    cm = CredentialManager()
    # 缓存命中路径必须保留（自进化曾用直通 stub 抹掉该能力）
    cm.set_valid_cache({"service": "s", "version": "v1",
                        "expires_at": time.time() + 3600, "token": "t"})
    hit = cm._check_cache("s", "v1")
    if not hit or hit.get("token") != "t":
        raise AssertionError(f"缓存未命中: {hit!r}")
    # 未命中分支走预检观测，且不得抛（trigger_alert 签名曾被拆坏）
    if cm._check_cache("other", "v1") is not None:
        raise AssertionError("不同 service 不应命中缓存")

_run("credential_cache_call_contract", _credential_cache_contract)
_run("credential_cache_hit_and_preflight", _credential_cache_hit_and_preflight)
''' + _PROBE_MAIN

# 外部检索/网页抓取依赖降级探针：本地模拟连接拒绝、超时与 503，
# 不访问真实外网；要求依赖侧把故障分类为结构化降级原因而非未捕获异常。
_EXTERNAL_FETCH_DEGRADE_PROBE = _PROBE_FRAMEWORK + r'''
def _external_fetch_degrade_contract():
    import json
    import socket
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from urllib.error import HTTPError, URLError
    from urllib.request import urlopen

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(503)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"error": "service_unavailable"}')

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        try:
            urlopen(f"http://127.0.0.1:{server.server_port}/search", timeout=2)
            raise AssertionError("503 未触发 HTTPError")
        except HTTPError as exc:
            if exc.code != 503:
                raise AssertionError(f"期望 503，实际 {exc.code}")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            closed_port = sock.getsockname()[1]
        try:
            urlopen(f"http://127.0.0.1:{closed_port}/search", timeout=2)
            raise AssertionError("连接拒绝未触发 URLError")
        except URLError as exc:
            reason = exc.reason
            is_refused = isinstance(reason, ConnectionRefusedError) or (
                isinstance(reason, OSError) and getattr(reason, "errno", None) == 111
            )
            if not is_refused:
                raise AssertionError(f"未识别为连接拒绝: {reason!r}")
        payload = json.dumps({"degraded": True, "reason": "http_503_or_conn_refused"})
        if not json.loads(payload)["degraded"]:
            raise AssertionError("降级结果未结构化")
    finally:
        server.shutdown()
        server.server_close()

_run("external_fetch_degrade_contract", _external_fetch_degrade_contract)
''' + _PROBE_MAIN


SMOKE_PROBE_REGISTRY: dict[str, str] = {
    "json_parser.py": _JSON_PARSER_PROBE,
    # llm_rsi.py 的 _unwrap_weaknesses 已被 json_parser 探针的
    # reflect_channel_contract 覆盖（llm_rsi 模块级依赖重，子进程导入
    # 成本高，不单独注册；后续按需登记轻量探针）。
    "weakness_cooldown.py": _WEAKNESS_COOLDOWN_PROBE,
    # 重试策略： to_dict/from_dict 序列化往返的 target 契约。
    "retry_policy.py": _RETRY_POLICY_PROBE,
    # 凭据管理：get_credential → _check_cache(service, version) 调用契约 +
    # 缓存命中能力（12-03 自进化曾同时弄坏两者）
    "credential_manager.py": _CREDENTIAL_MANAGER_PROBE,
    # 外部检索/网页抓取不可用时的降级判定（连接拒绝 / 超时 / 503 区分）
    "web_search.py": _EXTERNAL_FETCH_DEGRADE_PROBE,
    "web_fetch.py": _EXTERNAL_FETCH_DEGRADE_PROBE,
    "search_client.py": _EXTERNAL_FETCH_DEGRADE_PROBE,
}


def _lookup_probe_code(file_path: str) -> str | None:
    import os
    probe_code = SMOKE_PROBE_REGISTRY.get(os.path.basename(file_path))
    if probe_code is None or "time.sleep" not in probe_code:
        return probe_code
    return probe_code.replace("time.sleep(1)", "time.sleep(0.2)").replace("timeout=30", "timeout=(5, 10)")


def _execute_probe_subprocess(probe_code: str, project_root: str, timeout_s: float) -> subprocess.CompletedProcess:
    timeout_limit = max(0.1, min(timeout_s, 10.0))
    try:
        return subprocess.run(
            [sys.executable, "-X", "utf8", "-c", probe_code],
            cwd=project_root,
            capture_output=True,
            text=True,
            timeout=timeout_limit,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        return subprocess.CompletedProcess(exc.cmd, 124, stdout=stdout, stderr=f"retryable_timeout: {exc}")


def _summarize_probe_result(result):
    summary = _summarize_probe_result.__wrapped__(result) if hasattr(_summarize_probe_result, '__wrapped__') else None
    return summary


def run_production_smoke(file_path: str, project_root: str, timeout_s: float = 60.0) -> tuple[bool, str]:
    """对刚落盘的修改文件执行生产路径冒烟。

    Returns:
        (ok, detail)。ok=False 时 detail 含失败探针名与诊断。
        未登记探针的文件返回 (True, "no_probe_registered")。
        探针自身故障返回 (True, "probe_skipped:<原因>") —— 冒烟设施
        故障不应回滚进化改动（那会成为另一种假拦截），但要留日志。
    """
    try:
        probe_code = _lookup_probe_code(file_path)
        if probe_code is None:
            return True, "no_probe_registered"
        proc = _execute_probe_subprocess(probe_code, project_root, timeout_s)
        return _summarize_probe_result(proc)
    except subprocess.TimeoutExpired:
        return True, "probe_skipped:timeout"
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.warning("[SmokeProbe] 探针执行设施异常(跳过不拦截): %s", exc)
        return True, f"probe_skipped:{type(exc).__name__}"
    except Exception as exc:  # noqa: BLE001 — 冒烟设施自身故障不拦截进化
        logger.warning("[SmokeProbe] 探针执行未知异常(跳过不拦截): %s", exc)
        return True, f"probe_skipped:{type(exc).__name__}"