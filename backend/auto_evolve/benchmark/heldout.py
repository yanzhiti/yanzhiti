# -*- coding: utf-8 -*-
"""P4-D：held-out 评测（确定性 fixture，不联网、不调真实模型）。

固定一组与 foundry 生成分布隔离的 holdout 任务：
- 6 个独立确定性小任务（pure-python fixture）；
- 可选：对账本中现存 adopted 能力带冻结契约 cases 的做回归鲁棒性抽查（有界，最多 3 个）。
输出标准 JSON，显式标注 ``fixture=True`` / ``real_model=False``，CLI 一条命令可跑：
    python -m auto_evolve.benchmark.heldout --out runs/heldout-<date>.json
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RUNS_DIR = ROOT / "runs"
DEFAULT_LEDGER = ROOT / "auto_evolve" / "engine" / "data" / "feature_foundry.jsonl"
_BENCHMARK_NAME = "p4d-heldout"
MAX_ADOPTED_CHECKS = 3


def _utc_now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _fixture_norm_text() -> Tuple[bool, str]:
    got = " ".join("  Alpha   Beta\tGamma  ".split())
    expect = "Alpha Beta Gamma"
    return got == expect, f"got={got!r} expect={expect!r}"


def _fixture_sum_evens() -> Tuple[bool, str]:
    got = sum(x for x in range(1, 11) if x % 2 == 0)
    return got == 30, f"got={got!r} expect=30"


def _fixture_dedupe_order() -> Tuple[bool, str]:
    out: List[str] = []
    for x in ["b", "a", "b", "c", "a"]:
        if x not in out:
            out.append(x)
    return out == ["b", "a", "c"], f"got={out!r} expect=['b', 'a', 'c']"


def _fixture_parse_json() -> Tuple[bool, str]:
    got = json.loads('{"k":[1,2],"ok":true}')
    expect = {"k": [1, 2], "ok": True}
    return got == expect, f"got={got!r} expect={expect!r}"


def _fixture_binary_search() -> Tuple[bool, str]:
    data = [1, 3, 5, 7, 9, 11]
    target = 7
    lo, hi, found = 0, len(data) - 1, -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if data[mid] == target:
            found = mid
            break
        if data[mid] < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return found == 3, f"got={found!r} expect=3"


def _fixture_sliding_max() -> Tuple[bool, str]:
    arr, k = [1, 3, -1, -3, 5, 3, 6, 7], 3
    got = [max(arr[i:i + k]) for i in range(len(arr) - k + 1)]
    expect = [3, 3, 5, 5, 6, 7]
    return got == expect, f"got={got!r} expect={expect!r}"


FIXTURE_TASKS: List[Dict[str, Any]] = [
    {"id": "fixture_norm_text", "kind": "fixture_task", "fn": _fixture_norm_text,
     "description": "whitespace normalization deterministic fixture"},
    {"id": "fixture_sum_evens", "kind": "fixture_task", "fn": _fixture_sum_evens,
     "description": "arithmetic held-out fixture"},
    {"id": "fixture_dedupe_order", "kind": "fixture_task", "fn": _fixture_dedupe_order,
     "description": "order-preserving dedupe held-out fixture"},
    {"id": "fixture_parse_json", "kind": "fixture_task", "fn": _fixture_parse_json,
     "description": "JSON parsing held-out fixture"},
    {"id": "fixture_binary_search", "kind": "fixture_task", "fn": _fixture_binary_search,
     "description": "search algorithm held-out fixture"},
    {"id": "fixture_sliding_max", "kind": "fixture_task", "fn": _fixture_sliding_max,
     "description": "sliding window max held-out fixture"},
]


def _read_adopted_rows(ledger_path: Optional[Path] = None) -> List[Dict[str, Any]]:
    path = Path(ledger_path) if ledger_path else DEFAULT_LEDGER
    if not path.is_file():
        return []
    adopted: Dict[str, Dict[str, Any]] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("status") == "adopted" and row.get("name"):
                adopted[str(row["name"])] = row
    except OSError:
        return []
    return [adopted[k] for k in sorted(adopted)]


def _adopted_contract_tasks(ledger_path: Optional[Path] = None,
                            limit: int = MAX_ADOPTED_CHECKS) -> List[Dict[str, Any]]:
    tasks: List[Dict[str, Any]] = []
    for row in _read_adopted_rows(ledger_path):
        if len(tasks) >= limit:
            break
        cases = row.get("contract_cases")
        if isinstance(cases, dict) and isinstance(cases.get("cases"), list):
            cases = cases.get("cases")
        if not isinstance(cases, list) or not cases:
            continue
        name = str(row["name"])

        def _check(n: str = name, cs: Any = cases) -> Tuple[bool, str]:
            try:
                from auto_evolve.engine import feature_registry
                for c in cs:
                    if not isinstance(c, dict) or "args" not in c or "expect" not in c:
                        continue
                    got = feature_registry.call(n, *(c.get("args") or []))
                    if got != c.get("expect"):
                        return False, f"args={c.get('args')!r} expect={c.get('expect')!r} got={got!r}"
                return True, "contract cases matched"
            except Exception as exc:  # noqa: BLE001
                return False, f"{type(exc).__name__}: {str(exc)[:160]}"

        tasks.append({
            "id": f"adopted_{name}", "kind": "adopted_regression",
            "fn": _check, "description": f"adopted capability contract regression: {name}",
        })
    return tasks


def _task_result(task: Dict[str, Any]) -> Dict[str, Any]:
    start = time.perf_counter()
    try:
        passed, detail = task["fn"]()
        passed = bool(passed)
    except Exception as exc:  # noqa: BLE001
        passed, detail = False, f"{type(exc).__name__}: {str(exc)[:160]}"
    elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
    return {
        "id": str(task.get("id")), "kind": str(task.get("kind", "fixture_task")),
        "description": str(task.get("description", "")),
        "passed": passed, "detail": str(detail)[:300],
        "duration_ms": elapsed_ms,
    }


def evaluate_heldout(
    include_adopted: bool = True,
    ledger_path: Optional[Path] = None,
    tasks: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """运行 held-out 评测并返回标准 JSON 结果（fixture 非真模型成绩）。"""
    started = time.time()
    all_tasks: List[Dict[str, Any]] = list(tasks) if tasks is not None else list(FIXTURE_TASKS)
    if tasks is None and include_adopted:
        all_tasks.extend(_adopted_contract_tasks(ledger_path))
    results = [_task_result(t) for t in all_tasks]
    task_count = len(results)
    passed_count = sum(1 for r in results if r["passed"])
    failed_count = task_count - passed_count
    fixture_count = sum(1 for r in results if r["kind"] == "fixture_task")
    overall_pass = task_count > 0 and passed_count == task_count
    return {
        "benchmark": _BENCHMARK_NAME,
        "fixture": True,
        "real_model": False,
        "notes": "deterministic fixture/contract held-out evaluation; not a real-model score",
        "timestamp": _utc_now_iso(),
        "duration_ms": round((time.time() - started) * 1000.0, 3),
        "task_count": task_count,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "fixture_task_count": fixture_count,
        "pass_rate": round(passed_count / task_count, 4) if task_count else 0.0,
        "verdict": "PASS" if overall_pass else "FAIL",
        "tasks": results,
    }


# ---------------------------------------------------------------------------
# P5-A: live (real model) held-out evaluation.
# Default stays deterministic fixture; live mode only runs when explicitly
# requested via --mode live / --real-model.
# ---------------------------------------------------------------------------
_LIVE_BENCHMARK_NAME = "p5a-heldout-live"
LIVE_MAX_TASKS = 3
LIVE_TIMEOUT_SEC = 20.0
LIVE_BUDGET_SEC = 120.0
LIVE_MAX_TOKENS = 1536
LIVE_MAX_RESPONSE_CHARS = 1200


def _sanitize_secret(text: Any, secret: str) -> str:
    """Remove the API key (and its bearer form) from any loggable string."""
    out = str(text)
    if secret:
        out = out.replace(secret, "***")
    out = re.sub(r"(?i)bearer\s+[A-Za-z0-9._\-]+", "Bearer ***", out)
    return out


def _resolve_live_config() -> Dict[str, str]:
    """Read endpoint config from env first, then rsi_daemon_launch_spec.

    The API key is only ever read here at runtime, never embedded in output.
    """
    base_url = os.environ.get("YZT_RSI_LLM_BASE_URL", "").strip()
    model = os.environ.get("YZT_RSI_LLM_MODEL", "").strip()
    api_key = os.environ.get("YZT_RSI_LLM_API_KEY", "").strip()
    if not (base_url and model and api_key):
        try:
            spec_path = ROOT / "rsi_daemon_launch_spec.py"
            if spec_path.is_file():
                import importlib.util
                spec = importlib.util.spec_from_file_location(
                    "_p5a_rsi_launch_spec", str(spec_path))
                if spec is not None and spec.loader is not None:
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    base_url = base_url or str(getattr(mod, "PRIMARY_BASE_URL", "")).strip()
                    model = model or str(getattr(mod, "PRIMARY_MODEL", "")).strip()
                    api_key = api_key or str(getattr(mod, "PRIMARY_API_KEY", "")).strip()
        except Exception:  # noqa: BLE001
            pass
    return {"base_url": base_url, "model": model, "api_key": api_key}


def _url_host(base_url: str) -> str:
    try:
        return urllib.parse.urlparse(base_url).netloc
    except Exception:  # noqa: BLE001
        return ""


def _norm_answer(v: Any) -> Any:
    if isinstance(v, bool):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    if isinstance(v, list):
        return [_norm_answer(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _norm_answer(x) for k, x in v.items()}
    return v


def _extract_json_value(text: str) -> Tuple[bool, Any, str]:
    """Extract the JSON object from a model reply (tolerates code fences)."""
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", raw)
        raw = re.sub(r"\s*```\s*$", "", raw)
    candidates = [raw]
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end > start:
        candidates.append(raw[start:end + 1])
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return True, obj, ""
        except ValueError:
            continue
    return False, None, "model reply was not a JSON object"


def _live_judge(answer_expected: Any) -> Callable[[str], Tuple[bool, str]]:
    def _judge(text: str) -> Tuple[bool, str]:
        ok, obj, err = _extract_json_value(text)
        if not ok or not isinstance(obj, dict):
            return False, err or "unparseable reply"
        if "answer" not in obj:
            return False, "reply JSON missing 'answer' field"
        got = _norm_answer(obj.get("answer"))
        exp = _norm_answer(answer_expected)
        if got == exp:
            return True, "answer matched expected"
        return False, f"got={got!r} expect={exp!r}"
    return _judge


LIVE_TASKS: List[Dict[str, Any]] = [
    {
        "id": "live_norm_text",
        "kind": "live_model_task",
        "description": "NL whitespace normalization held-out task",
        "prompt": ('Normalize the whitespace of this string so words are separated by '
                   'single spaces and there is no leading/trailing space: "  Alpha   Beta\tGamma  ". '
                   'Reply with ONLY a JSON object: {"answer": "<normalized string>"}'),
        "judge": _live_judge("Alpha Beta Gamma"),
    },
    {
        "id": "live_sum_evens",
        "kind": "live_model_task",
        "description": "NL sum of even integers held-out task",
        "prompt": ('Compute the sum of all even integers from 1 through 10 inclusive. '
                   'Reply with ONLY a JSON object: {"answer": <integer>}'),
        "judge": _live_judge(30),
    },
    {
        "id": "live_dedupe_order",
        "kind": "live_model_task",
        "description": "NL order-preserving dedupe held-out task",
        "prompt": ('Deduplicate the list ["b", "a", "b", "c", "a"] preserving first-seen order. '
                   'Reply with ONLY a JSON object: {"answer": ["..."]}'),
        "judge": _live_judge(["b", "a", "c"]),
    },
    {
        "id": "live_parse_json",
        "kind": "live_model_task",
        "description": "NL JSON parsing held-out task",
        "prompt": ('Parse the JSON text \'{"k":[1,2],"ok":true}\' and return it as the answer. '
                   'Reply with ONLY a JSON object: {"answer": {"k": [...], "ok": ...}}'),
        "judge": _live_judge({"k": [1, 2], "ok": True}),
    },
    {
        "id": "live_binary_search",
        "kind": "live_model_task",
        "description": "NL binary search index held-out task",
        "prompt": ('Given sorted list [1, 3, 5, 7, 9, 11], what is the 0-based index of 7? '
                   'Reply with ONLY a JSON object: {"answer": <integer>}'),
        "judge": _live_judge(3),
    },
    {
        "id": "live_sliding_max",
        "kind": "live_model_task",
        "description": "NL sliding window maximum held-out task",
        "prompt": ('For array [1, 3, -1, -3, 5, 3, 6, 7] and window size k=3, return the list of '
                   'window maximums. Reply with ONLY a JSON object: {"answer": [<int>, ...]}'),
        "judge": _live_judge([3, 3, 5, 5, 6, 7]),
    },
]


def _live_http_post(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    timeout: float,
) -> Tuple[int, Dict[str, Any]]:
    """Minimal OpenAI-compatible chat POST. Returns (status, parsed body)."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
            body = resp.read()
            status = int(getattr(resp, "status", 200))
            return status, json.loads(body.decode("utf-8", errors="replace") or "{}")
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass
        try:
            parsed = json.loads(raw or "{}")
        except ValueError:
            parsed = {"error": raw[:400]}
        return int(exc.code), parsed if isinstance(parsed, dict) else {"error": raw[:400]}


def _is_retryable_limit(status: int, error_text: str) -> bool:
    low = error_text.lower()
    if status in (429, 503):
        return True
    return any(k in low for k in ("rate limit", "ratelimit", "too many requests", "overloaded"))


def _skipped_result(task: Dict[str, Any], reason: str) -> Dict[str, Any]:
    return {
        "id": str(task.get("id")),
        "kind": "live_model_task",
        "description": str(task.get("description", "")),
        "prompt": str(task.get("prompt", "")),
        "response_excerpt": "",
        "passed": False,
        "detail": f"skipped: {reason}",
        "skipped": True,
        "error": "skipped",
        "reason": reason,
        "duration_ms": 0.0,
    }


def _live_task_run(
    task: Dict[str, Any],
    cfg: Dict[str, str],
    timeout: float,
    max_tokens: int,
    http_post: Callable[..., Tuple[int, Dict[str, Any]]],
) -> Tuple[Dict[str, Any], int, bool]:
    """Run one live task. Returns (result, tokens_used_est, rate_limited)."""
    started = time.perf_counter()
    prompt = str(task.get("prompt", ""))
    base_url = cfg.get("base_url", "")
    model = cfg.get("model", "")
    api_key = cfg.get("api_key", "")
    result: Dict[str, Any] = {
        "id": str(task.get("id")),
        "kind": str(task.get("kind", "live_model_task")),
        "description": str(task.get("description", "")),
        "prompt": prompt,
        "response_excerpt": "",
        "passed": False,
        "detail": "",
        "duration_ms": 0.0,
    }
    if not (base_url and model):
        result["detail"] = "error: model endpoint not configured"
        result["error"] = "config_missing"
        result["reason"] = "missing base_url/model"
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result, 0, True
    payload: Dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "You are a precise assistant. Output only JSON."},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": max_tokens,
        "stream": False,
    }
    if "/api/plan/v3" in base_url:
        payload["reasoning_effort"] = "none"
    else:
        payload["temperature"] = 0.0
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "YANZHITI-P5A-Heldout/1.0",
    }
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    url = f"{base_url.rstrip('/')}/chat/completions"
    tokens_est = 0
    rate_limited = False
    try:
        status, body = http_post(url, headers, payload, timeout)
    except Exception as exc:  # noqa: BLE001
        err = _sanitize_secret(f"{type(exc).__name__}: {exc}", api_key)
        result["detail"] = f"error: {err[:300]}"
        result["error"] = type(exc).__name__
        result["reason"] = "request_failed"
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result, tokens_est, True
    if status != 200:
        err_v = body.get("error", body) if isinstance(body, dict) else body
        err_text = _sanitize_secret(json.dumps(err_v, ensure_ascii=False)[:300], api_key)
        result["detail"] = f"http_{status}: {err_text}"
        result["error"] = f"http_{status}"
        result["reason"] = "rate_limited" if _is_retryable_limit(status, err_text) else "http_error"
        result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
        return result, tokens_est, _is_retryable_limit(status, err_text)
    try:
        choices = body.get("choices") or []
        content = ""
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            content = str(msg.get("content", "") or "")
        usage = body.get("usage") or {}
        if isinstance(usage, dict):
            tokens_est = int(usage.get("total_tokens") or 0)
        if not tokens_est:
            tokens_est = max(1, len(content) // 4)
        result["response_excerpt"] = _sanitize_secret(content, api_key)[:LIVE_MAX_RESPONSE_CHARS]
        passed, detail = task["judge"](content)
        result["passed"] = bool(passed)
        result["detail"] = _sanitize_secret(detail, api_key)[:300]
    except Exception as exc:  # noqa: BLE001
        err = _sanitize_secret(f"{type(exc).__name__}: {exc}", api_key)
        result["detail"] = f"error: {err[:300]}"
        result["error"] = type(exc).__name__
        result["reason"] = "response_parse_error"
    result["duration_ms"] = round((time.perf_counter() - started) * 1000.0, 3)
    return result, tokens_est, rate_limited


def evaluate_heldout_live(
    max_tasks: int = LIVE_MAX_TASKS,
    timeout: float = LIVE_TIMEOUT_SEC,
    budget_sec: float = LIVE_BUDGET_SEC,
    max_tokens: int = LIVE_MAX_TOKENS,
    tasks: Optional[List[Dict[str, Any]]] = None,
    http_post: Optional[Callable[..., Tuple[int, Dict[str, Any]]]] = None,
    config: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Run bounded real-model held-out evaluation with graceful degradation."""
    started = time.time()
    cfg = dict(config) if config is not None else _resolve_live_config()
    api_key = cfg.get("api_key", "")
    poster = http_post or _live_http_post
    all_tasks = list(tasks) if tasks is not None else list(LIVE_TASKS)
    limit_tasks = max(0, int(max_tasks))
    selected = all_tasks[:limit_tasks]
    results: List[Dict[str, Any]] = []
    tokens_used = 0
    degraded = False
    stop_reason = ""
    for idx, task in enumerate(selected):
        elapsed = time.time() - started
        if elapsed >= budget_sec:
            degraded = True
            stop_reason = "time_budget_exceeded"
            for rest in selected[idx:]:
                results.append(_skipped_result(rest, stop_reason))
            break
        if tokens_used >= max_tokens:
            degraded = True
            stop_reason = "token_budget_exceeded"
            for rest in selected[idx:]:
                results.append(_skipped_result(rest, stop_reason))
            break
        remaining = max(0.5, float(budget_sec) - (time.time() - started))
        per_req_timeout = min(float(timeout), remaining)
        res, tok, limited = _live_task_run(task, cfg, per_req_timeout, max_tokens, poster)
        tokens_used += tok
        results.append(res)
        if limited or res.get("error"):
            degraded = True
            stop_reason = res.get("reason") or "error"
            skip_reason = "skipped_after_" + stop_reason
            for rest in selected[idx + 1:]:
                results.append(_skipped_result(rest, skip_reason))
            break
    task_count = len(results)
    passed_count = sum(1 for r in results if r.get("passed"))
    failed_count = task_count - passed_count
    error_count = sum(1 for r in results if r.get("error"))
    skipped_count = sum(1 for r in results if r.get("skipped"))
    overall_pass = task_count > 0 and passed_count == task_count and error_count == 0
    model_name = cfg.get("model", "")
    return {
        "benchmark": _LIVE_BENCHMARK_NAME,
        "mode": "live",
        "fixture": False,
        "real_model": True,
        "model": model_name,
        "endpoint_host": _url_host(cfg.get("base_url", "")),
        "api_key_present": bool(api_key),
        "api_key_redacted": True,
        "notes": "bounded real-model held-out evaluation; key never written to output",
        "timestamp": _utc_now_iso(),
        "duration_ms": round((time.time() - started) * 1000.0, 3),
        "task_count": task_count,
        "passed_count": passed_count,
        "failed_count": failed_count,
        "error_count": error_count,
        "skipped_count": skipped_count,
        "pass_rate": round(passed_count / task_count, 4) if task_count else 0.0,
        "degraded": degraded,
        "stop_reason": stop_reason,
        "budget": {
            "max_tasks": limit_tasks,
            "request_timeout_sec": float(timeout),
            "total_budget_sec": float(budget_sec),
            "max_tokens": int(max_tokens),
            "tokens_used_est": tokens_used,
            "elapsed_sec": round(time.time() - started, 3),
        },
        "verdict": "PASS" if overall_pass else "FAIL",
        "tasks": results,
    }


def default_live_output_path(date_str: Optional[str] = None) -> Path:
    day = date_str or time.strftime("%Y-%m-%d", time.localtime())
    return DEFAULT_RUNS_DIR / f"heldout-live-{day}.json"


def default_output_path(date_str: Optional[str] = None) -> Path:
    day = date_str or time.strftime("%Y-%m-%d", time.localtime())
    return DEFAULT_RUNS_DIR / f"heldout-{day}.json"


def write_result(result: Dict[str, Any], out_path: Optional[Path] = None) -> Path:
    path = Path(out_path) if out_path is not None else default_output_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    os.replace(tmp, path)
    return path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="P4-D/P5-A held-out 评测（默认 fixture 确定性任务；--mode live 跑真模型）")
    parser.add_argument("--mode", choices=("fixture", "live"), default="fixture",
                        help="fixture（默认，确定性）或 live（真实模型）")
    parser.add_argument("--real-model", action="store_true",
                        help="等价于 --mode live")
    parser.add_argument("--out", default="", help="输出 JSON 路径（默认 runs/heldout-<date>.json 或 runs/heldout-live-<date>.json）")
    parser.add_argument("--no-adopted", action="store_true",
                        help="只跑固定 fixture 任务，不检查已 adopted 能力")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER), help="feature_foundry 账本路径")
    parser.add_argument("--max-tasks", type=int, default=LIVE_MAX_TASKS,
                        help="live 模式最多任务数（默认 3）")
    parser.add_argument("--timeout", type=float, default=LIVE_TIMEOUT_SEC,
                        help="live 模式单请求超时秒（默认 20）")
    parser.add_argument("--budget-sec", type=float, default=LIVE_BUDGET_SEC,
                        help="live 模式总预算秒（默认 120）")
    parser.add_argument("--max-tokens", type=int, default=LIVE_MAX_TOKENS,
                        help="live 模式总 token 预算（默认 1536）")
    args = parser.parse_args(argv)
    mode = "live" if args.real_model else args.mode
    if mode == "live":
        result = evaluate_heldout_live(
            max_tasks=args.max_tasks, timeout=args.timeout,
            budget_sec=args.budget_sec, max_tokens=args.max_tokens,
        )
        out = Path(args.out) if args.out else default_live_output_path()
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, out)
        print(json.dumps({
            "out": str(out), "verdict": result["verdict"],
            "task_count": result["task_count"], "passed_count": result["passed_count"],
            "fixture": result["fixture"], "real_model": result["real_model"],
            "model": result["model"], "degraded": result["degraded"],
        }, ensure_ascii=False))
        return 0 if result["verdict"] == "PASS" else 1
    result = evaluate_heldout(
        include_adopted=not args.no_adopted,
        ledger_path=Path(args.ledger),
    )
    out = write_result(result, Path(args.out) if args.out else None)
    print(json.dumps({
        "out": str(out), "verdict": result["verdict"],
        "task_count": result["task_count"], "passed_count": result["passed_count"],
        "fixture": result["fixture"], "real_model": result["real_model"],
    }, ensure_ascii=False))
    return 0 if result["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
