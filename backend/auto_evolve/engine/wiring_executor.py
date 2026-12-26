# -*- coding: utf-8 -*-
"""P4-B：自动 wiring 执行器（消费 pending wiring 任务，受控注入生产消费方）。

严格边界：
- 只消费 ``RealTaskQueue.pending_wiring_tasks()`` 中 kind=wiring / consumer=wiring_worker 的行；
  通用 LLM 执行器（eligible_pending/next_pending）绝不消费 wiring。
- 只允许改非测试生产源码（PRODUCT_PREFIXES + engine 目录），tests/ 与 test_*.py 只读；
  不改 llm_rsi 白名单、不改 12 门、不改只读测试策略。
- 先在临时副本上生成改动与消费方单测并跑 pytest；通过后才原子落盘；任何失败回滚并把
  队列任务保持 wiring_pending（复用 RealTaskQueue.mark_resolved / recheck 语义）。
"""
from __future__ import annotations

import ast
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("yzt.engine.wiring_executor")

ROOT = Path(__file__).resolve().parents[2]

_NAME_RE = re.compile(r"^[a-z0-9_]+$")
_ALLOWED_PREFIXES = (
    "core/", "dual_model_gateway/", "console/", "yanzhiti_core/",
    "src/yanzhiti/", "auto_evolve/engine/",
)
# 与 llm_rsi 红线同名，wiring_executor 同样不得触碰裁判/主循环/状态等保护文件。
_REDLINE_BASENAMES = frozenset({
    "rsi_loop.py", "llm_rsi.py", "source_evolution.py", "fitness_judge.py",
    "safety_classifier.py", "compilation_guard.py", "git_checkpoint.py",
    "blue_green_deployer.py", "service_supervisor.py", "invariants.py",
    "config.py", "intent_guard.py", "evo_state.py",
})
_EXEC_LOCK = threading.Lock()


def enabled() -> bool:
    return os.environ.get("YZT_WIRING_EXECUTOR", "1").strip().lower() not in (
        "0", "false", "no", "off")


def max_tasks_per_round() -> int:
    try:
        value = int(os.environ.get("YZT_WIRING_EXECUTOR_MAX_TASKS", "1"))
    except (TypeError, ValueError):
        value = 1
    return max(1, min(5, value))


def _row_is_wiring_worker_task(row: Dict[str, Any]) -> bool:
    """只处理显式标注为 wiring 的任务；通用任务一律跳过。"""
    if str(row.get("status") or "") != "pending":
        return False
    kind = str(row.get("kind") or "")
    consumer = str(row.get("consumer") or "")
    return kind == "wiring" or consumer == "wiring_worker"


def _proposal(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    prop = row.get("wiring_proposal")
    return prop if isinstance(prop, dict) else None


def _capability_name(row: Dict[str, Any], proposal: Dict[str, Any]) -> str:
    name = str(proposal.get("name") or "")
    if not name:
        ev = row.get("evidence") if isinstance(row.get("evidence"), dict) else {}
        name = str(ev.get("name") or "")
    if not name:
        tid = str(row.get("task_id") or "")
        if tid.startswith("wiring_"):
            name = tid[len("wiring_"):]
    return name


def _normalize_targets(raw: Any) -> List[str]:
    if not isinstance(raw, list):
        return []
    out: List[str] = []
    for item in raw:
        if not isinstance(item, str):
            continue
        rel = item.replace("\\", "/").strip()
        if rel and rel not in out:
            out.append(rel)
    return out


def validate_targets(root: Path, targets: List[str]) -> Tuple[bool, List[str], List[Path]]:
    """接线目标护栏：只允许白名单生产源码，tests/ 与 test_*.py 只读，禁止越界/穿越。"""
    bad: List[str] = []
    paths: List[Path] = []
    if not targets:
        return False, ["<empty target_files>"], []
    root_resolved = root.resolve()
    for rel in targets:
        base = os.path.basename(rel)
        if (base.startswith("test_") or rel.startswith("tests/")
                or "/tests/" in rel or rel.startswith("/") or ":" in rel
                or ".." in Path(rel).parts or base in _REDLINE_BASENAMES):
            bad.append(rel)
            continue
        if not any(rel.startswith(prefix) for prefix in _ALLOWED_PREFIXES):
            bad.append(rel)
            continue
        full = (root / rel).resolve()
        try:
            full.relative_to(root_resolved)
        except ValueError:
            bad.append(rel)
            continue
        if not full.is_file():
            bad.append(rel)
            continue
        paths.append(full)
    return (not bad and len(paths) == len(targets)), bad, paths


def _helper_name(name: str) -> str:
    return f"_call_evolved_{name}"


def _injection_block(name: str) -> str:
    helper = _helper_name(name)
    return (
        f"# evolved-wiring: {name}\n"
        f"def {helper}(*args, **kwargs):\n"
        f"    \"\"\"Auto-wired evolved capability {name} (exception-isolated, fail-open).\"\"\"\n"
        "    try:\n"
        "        from auto_evolve.engine import feature_registry\n"
        f"        return feature_registry.call(\"{name}\", *args, **kwargs)\n"
        "    except Exception:  # noqa: BLE001\n"
        "        return None\n"
    )


def _already_injected(text: str, name: str) -> bool:
    return (f"def {_helper_name(name)}(" in text
            and (f'call("{name}"' in text or f"call('{name}'" in text))


def _semantic_marker(name: str, entry: str) -> str:
    return f"# P5C-SEMANTIC-WIRING: {name} in {entry}"


def _semantic_call_block(name: str, entry: str, indent: str) -> str:
    env_key = "YZT_WIRING_CALL_" + re.sub(r"[^A-Za-z0-9]+", "_", name).upper()
    lines = [
        f"{indent}{_semantic_marker(name, entry)}",
        f'{indent}if __import__("os").environ.get("{env_key}", "1").strip().lower() not in ("0", "false", "no", "off"):',
        f"{indent}    try:",
        f"{indent}        from auto_evolve.engine import feature_registry",
        f'{indent}        feature_registry.call("{name}")',
        f"{indent}    except Exception:  # noqa: BLE001",
        f"{indent}        pass",
    ]
    return "\n".join(lines) + "\n"


def _find_entry_function(tree: ast.Module, target_rel: str,
                         proposal: Optional[Dict[str, Any]]) -> Tuple[Optional[ast.AST], str, str, str]:
    """Deterministic entry selection. Returns (node, entry_label, kind, class_name)."""
    prop = proposal or {}
    explicit = str(prop.get("entry_function") or prop.get("target_function")
                   or prop.get("hook_function") or "").strip()
    consumer_desc = str(prop.get("consumer") or "")

    def _lookup(raw_name: str) -> Tuple[Optional[ast.AST], str, str, str]:
        raw_name = raw_name.strip()
        if not raw_name or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)?$", raw_name):
            return None, "", "", ""
        if "." in raw_name:
            cls_name, meth_name = raw_name.split(".", 1)
            for node in tree.body:
                if isinstance(node, ast.ClassDef) and node.name == cls_name:
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == meth_name:
                            return item, f"{cls_name}.{meth_name}", "method", cls_name
            return None, "", "", ""
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == raw_name:
                return node, raw_name, "function", ""
        return None, "", "", ""

    if explicit:
        node, label, kind, cls_name = _lookup(explicit)
        if node is not None:
            return node, label, kind, cls_name

    # Consumer description: "<file> 的 <Identifier>" -> class/function name.
    if consumer_desc:
        m = re.search(r"的\s*([A-Za-z_][A-Za-z0-9_]*)", consumer_desc)
        cand = m.group(1) if m else ""
        if cand:
            node, label, kind, cls_name = _lookup(cand)
            if node is not None:
                return node, label, kind, cls_name
            for cls in tree.body:
                if isinstance(cls, ast.ClassDef) and cls.name == cand:
                    for item in cls.body:
                        if (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                                and not item.name.startswith("_")):
                            return item, f"{cls.name}.{item.name}", "method", cls.name
                    break

    public_funcs = [n for n in tree.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not n.name.startswith("_")]
    if len(public_funcs) == 1:
        n = public_funcs[0]
        return n, n.name, "function", ""

    public_methods: List[Tuple[str, str, ast.AST]] = []
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or cls.name.startswith("_"):
            continue
        for item in cls.body:
            if (isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not item.name.startswith("_")):
                public_methods.append((cls.name, f"{cls.name}.{item.name}", item))
    if len(public_methods) == 1:
        cls_name, label, item = public_methods[0]
        return item, label, "method", cls_name

    if explicit:
        return None, "", "", "entry_not_found:" + explicit
    if len(public_funcs) + len(public_methods) == 0:
        return None, "", "", "no_public_entry"
    return None, "", "", "ambiguous_entry"


def _inject_semantic_call(text: str, name: str, target_rel: str,
                          proposal: Optional[Dict[str, Any]]) -> Tuple[str, Dict[str, Any]]:
    """Insert a fail-open feature_registry.call into the consumer's entry function body.

    Falls back (with explicit fallback_reason) when no safe insertion point exists.
    """
    tree = ast.parse(text)
    node, label, kind, cls_name = _find_entry_function(tree, target_rel, proposal)
    if node is None:
        return text, {"mode": "helper_append", "fallback_reason": cls_name or label or "no_entry_function"}
    if _semantic_marker(name, label) in text:
        return text, {"mode": "helper_append", "fallback_reason": "already_semantic"}
    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return text, {"mode": "helper_append", "fallback_reason": "no_entry_function"}
    body = list(node.body)
    idx = 0
    if (body and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)):
        idx = 1
    if idx >= len(body):
        return text, {"mode": "helper_append", "fallback_reason": "empty_body"}
    first_stmt = body[idx]
    if first_stmt.lineno == node.lineno or first_stmt.lineno < 1:
        return text, {"mode": "helper_append", "fallback_reason": "single_line_function"}
    indent = " " * int(getattr(first_stmt, "col_offset", 4))
    block = _semantic_call_block(name, label, indent)
    lines = text.splitlines(keepends=True)
    insert_at = first_stmt.lineno - 1
    if insert_at < 0 or insert_at > len(lines):
        return text, {"mode": "helper_append", "fallback_reason": "bad_line_index"}
    new_text = "".join(lines[:insert_at]) + block + "".join(lines[insert_at:])
    try:
        new_tree = ast.parse(new_text)
    except SyntaxError:
        return text, {"mode": "helper_append", "fallback_reason": "semantic_syntax_error"}
    # verify the entry function really contains the injected call
    found = False
    for n in ast.walk(new_tree):
        if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == node.name):
            for sub in ast.walk(n):
                if isinstance(sub, ast.Constant) and sub.value == name:
                    found = True
    if not found:
        return text, {"mode": "helper_append", "fallback_reason": "semantic_verify_failed"}
    return new_text, {"mode": "semantic", "entry": label, "kind": kind,
                      "class_name": cls_name, "target": target_rel}


def _inject_into_text(text: str, name: str, target_rel: str = "",
                      proposal: Optional[Dict[str, Any]] = None) -> Tuple[str, Dict[str, Any]]:
    """Prefer semantic in-function call injection; always keep idempotent helper.

    Returns (new_text, injection_info) where injection_info records mode and
    fallback_reason (never silently falls back).
    """
    marker_present = False
    try:
        tree = ast.parse(text)
        node, label, _kind, _cls = _find_entry_function(tree, target_rel, proposal)
        marker_present = bool(node is not None and _semantic_marker(name, label) in text)
    except SyntaxError:
        node, label = None, ""
    if _already_injected(text, name) and marker_present:
        return text, {"mode": "semantic", "entry": label, "target": target_rel,
                      "fallback_reason": ""}
    new_text = text
    semantic_info: Dict[str, Any] = {"mode": "helper_append", "fallback_reason": ""}
    if not marker_present:
        new_text, semantic_info = _inject_semantic_call(text, name, target_rel, proposal)
    if _already_injected(new_text, name):
        return new_text, semantic_info
    with_helper = new_text.rstrip("\n") + "\n\n\n" + _injection_block(name) + "\n"
    ast.parse(with_helper)
    semantic_info["helper_added"] = True
    return with_helper, semantic_info


def _test_source(name: str, rel_targets: List[str],
                 semantics: Optional[List[Dict[str, Any]]] = None) -> str:
    helper = _helper_name(name)
    payload = json.dumps(rel_targets, ensure_ascii=False)
    extra_tests = ""
    for sem in (semantics or []):
        if sem.get("mode") != "semantic":
            continue
        idx = sem.get("target_index")
        if not isinstance(idx, int):
            continue
        entry = str(sem.get("entry") or "")
        cls_name = str(sem.get("class_name") or "")
        if not entry or idx < 0 or idx >= len(rel_targets):
            continue
        entry_attr = entry.split(".", 1)[1] if "." in entry else entry
        cls_attr = cls_name
        extra_tests += f'''


def test_wiring_semantic_entry_invokes_registry(monkeypatch):
    calls = []

    def fake_call(cap_name, *args, **kwargs):
        calls.append((cap_name, args, kwargs))
        return {{"wired": True}}

    monkeypatch.setattr(feature_registry, "call", fake_call)
    mod = _load_target(TARGETS[{idx}], "semantic_{idx}")
    owner = mod
    if "{cls_attr}":
        owner = getattr(mod, "{cls_attr}")()
    fn = getattr(owner, "{entry_attr}")
    import inspect
    params = list(inspect.signature(fn).parameters.values())
    pos = [p for p in params if p.kind in (
        inspect.Parameter.POSITIONAL_ONLY,
        inspect.Parameter.POSITIONAL_OR_KEYWORD,
    ) and p.default is inspect.Parameter.empty]
    kw = {{p.name: None for p in params if p.kind == inspect.Parameter.KEYWORD_ONLY
           and p.default is inspect.Parameter.empty}}
    try:
        fn(*([None] * len(pos)), **kw)
    except Exception:
        pass
    assert calls, "entry {entry} in %s did not call feature_registry.call" % TARGETS[{idx}]
    assert calls[0][0] == "{name}"
'''
    return f'''# -*- coding: utf-8 -*-
"""P4-B auto-generated consumer wiring test for {name}."""

import importlib.util
import json
import os
import uuid
from pathlib import Path

from auto_evolve.engine import feature_registry

ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_TARGETS = {payload}
_OVERRIDE = os.environ.get("YZT_WIRING_TARGET_PATHS", "").strip()
TARGETS = ([Path(p) for p in json.loads(_OVERRIDE)] if _OVERRIDE
           else [ROOT / rel for rel in _DEFAULT_TARGETS])


def _load_target(path: Path, tag: str):
    modname = "_wired_consumer_%s_%s" % (tag, uuid.uuid4().hex[:8])
    spec = importlib.util.spec_from_file_location(modname, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_wiring_calls_feature_registry(monkeypatch):
    calls = []

    def fake_call(cap_name, *args, **kwargs):
        calls.append((cap_name, args, kwargs))
        return {{"wired": True}}

    monkeypatch.setattr(feature_registry, "call", fake_call)
    for idx, target in enumerate(TARGETS):
        calls.clear()
        mod = _load_target(target, "call_%d" % idx)
        fn = getattr(mod, "{helper}")
        out = fn({{"probe": True}})
        assert calls, "wiring helper in %s did not call feature_registry.call" % target
        assert calls[0][0] == "{name}"
        assert calls[0][1] == ({{"probe": True}},)
        assert out == {{"wired": True}}


def test_wiring_fail_open(monkeypatch):
    def boom(cap_name, *args, **kwargs):
        raise RuntimeError("wired capability failed")

    monkeypatch.setattr(feature_registry, "call", boom)
    mod = _load_target(TARGETS[0], "fail_open")
    fn = getattr(mod, "{helper}")
    assert fn({{"probe": True}}) is None
''' + extra_tests


def _pytest_exe() -> str:
    try:
        from auto_evolve.benchmark.pyexe import python_with_pytest
        return python_with_pytest()
    except Exception:  # noqa: BLE001
        return "python"


def _run_pytest(test_path: Path, timeout: int = 90,
                target_paths: Optional[List[Path]] = None) -> Tuple[bool, str]:
    env = dict(os.environ)
    for key in list(env):
        if key.startswith("YZT_"):
            del env[key]
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    if target_paths:
        env["YZT_WIRING_TARGET_PATHS"] = json.dumps([str(p) for p in target_paths])
    try:
        cmd = [_pytest_exe(), "-m", "pytest", str(test_path), "-q",
               "--no-header", "--tb=short"]
        cwd = str(ROOT)
        try:
            inside_repo = test_path.resolve().is_relative_to(ROOT.resolve())
        except ValueError:
            inside_repo = False
        if not inside_repo:
            # 临时副本/隔离目录测试：隔离 pytest 配置，避免扫描仓库根目录或外部盘符
            iso_dir = test_path.parent
            ini = iso_dir / "pytest_wiring.ini"
            if not ini.exists():
                ini.write_text("[pytest]\n", encoding="utf-8")
            cmd += ["--rootdir", str(iso_dir), "-c", str(ini),
                    "-p", "no:cacheprovider"]
            cwd = str(iso_dir)
        proc = subprocess.run(
            cmd, cwd=cwd, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout,
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        return proc.returncode == 0, out[-3000:]
    except Exception as exc:  # noqa: BLE001
        return False, f"pytest 执行异常: {exc}"


def _test_path_for(root: Path, row: Dict[str, Any], proposal: Dict[str, Any],
                   name: str) -> Tuple[Path, bool]:
    """返回 (测试路径, 是否允许新建)。建议路径已存在时改用专用 wiring 测试名，避免覆盖既有只读测试。"""
    suggested = str(proposal.get("suggested_test") or "").strip().replace("\\", "/")
    if (suggested and suggested.startswith("tests/unit/evolved_features/")
            and os.path.basename(suggested).startswith("test_")
            and ".." not in Path(suggested).parts):
        p = root / suggested
        if not p.exists():
            return p, True
        return p, False
    p = root / "tests" / "unit" / "evolved_features" / f"test_wiring_{name}.py"
    return p, (not p.exists())


def _write_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".wiring_tmp")
    tmp.write_text(content, encoding="utf-8")
    os.replace(tmp, path)


def _queue_row(task_id: str) -> Dict[str, Any]:
    from .real_task_queue import RealTaskQueue
    return next((r for r in RealTaskQueue.load_all()
                 if str(r.get("task_id")) == str(task_id)), {})


def _keep_pending(task_id: str, reason: str) -> None:
    """失败时复用既有 mark_resolved/recheck 语义保持 wiring_pending。"""
    try:
        from .real_task_queue import RealTaskQueue
        RealTaskQueue.mark_resolved(task_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WiringExecutor] 失败回写 pending 异常 task=%s: %s",
                       task_id, exc)


def _process_task(row: Dict[str, Any], root: Path) -> Dict[str, Any]:
    from .real_task_queue import RealTaskQueue

    task_id = str(row.get("task_id") or "")
    proposal = _proposal(row)
    if proposal is None:
        _keep_pending(task_id, "missing_wiring_proposal")
        return {"task_id": task_id, "outcome": "failed",
                "reason": "missing_wiring_proposal"}
    name = _capability_name(row, proposal)
    if not name or not _NAME_RE.match(name):
        _keep_pending(task_id, "invalid_capability_name")
        return {"task_id": task_id, "outcome": "failed",
                "reason": "invalid_capability_name", "name": name}

    targets = _normalize_targets(proposal.get("target_files") or row.get("target_files"))
    ok_targets, bad, target_paths = validate_targets(root, targets)
    if not ok_targets:
        _keep_pending(task_id, "bad_targets")
        return {"task_id": task_id, "name": name, "outcome": "failed",
                "reason": "bad_targets", "bad_targets": bad}

    originals: Dict[Path, str] = {}
    created_test = False
    test_path, can_create_test = _test_path_for(root, row, proposal, name)
    staged_dir = tempfile.mkdtemp(prefix="wiring_executor_")
    try:
        staged_targets: List[Path] = []
        staged_texts: Dict[Path, str] = {}
        semantics: List[Dict[str, Any]] = []
        fallback_reasons: List[str] = []
        for idx, target in enumerate(target_paths):
            raw = target.read_text(encoding="utf-8")
            originals[target] = raw
            rel_target = targets[idx] if idx < len(targets) else target.name
            staged_text, inj_info = _inject_into_text(raw, name, rel_target, proposal)
            if inj_info.get("fallback_reason"):
                fallback_reasons.append(str(inj_info["fallback_reason"]))
            inj_info["target_index"] = idx
            semantics.append(inj_info)
            staged_path = Path(staged_dir) / f"staged_{idx}_{target.name}"
            staged_path.write_text(staged_text, encoding="utf-8")
            staged_targets.append(staged_path)
            staged_texts[target] = staged_text

        # 既有测试若已存在则复用；新测试写入临时目录用于预跑。
        if test_path.exists():
            if not can_create_test and test_path.read_text(encoding="utf-8").find(
                    _helper_name(name)) < 0 and test_path.read_text(
                    encoding="utf-8").find(name) < 0:
                # 既有建议测试不含该接线断言：不覆盖只读测试，改走专用 wiring 测试名
                test_path = (root / "tests" / "unit" / "evolved_features"
                             / f"test_wiring_{name}.py")
                can_create_test = not test_path.exists()
            staged_test = test_path if test_path.exists() else (
                Path(staged_dir) / test_path.name)
        else:
            staged_test = Path(staged_dir) / test_path.name
        test_source = _test_source(name, targets, semantics)
        if not test_path.exists():
            staged_test.write_text(test_source, encoding="utf-8")

        ok_stage, out_stage = _run_pytest(
            staged_test, target_paths=staged_targets)
        if not ok_stage:
            _keep_pending(task_id, "staged_test_failed")
            return {"task_id": task_id, "name": name, "outcome": "failed",
                    "reason": "staged_test_failed", "output": out_stage[-500:]}

        # 通过后原子落盘；任何写入/真实测试/复检失败即回滚。
        resolution_attempted = False
        try:
            for target, staged_text in staged_texts.items():
                if staged_text != originals[target]:
                    _write_atomic(target, staged_text)
            if can_create_test and not test_path.exists():
                _write_atomic(test_path, test_source)
                created_test = True
            ok_real, out_real = _run_pytest(test_path)
            if not ok_real:
                raise RuntimeError("real_test_failed: " + out_real[-300:])
            resolution_attempted = True
            resolved = RealTaskQueue.mark_resolved(task_id)
            qrow = _queue_row(task_id)
            if not (resolved and str(qrow.get("status")) == "resolved"
                    and qrow.get("wired") is True):
                raise RuntimeError("mark_resolved_not_wired: status=%s wired=%s"
                                   % (qrow.get("status"), qrow.get("wired")))
            semantic_modes = [str(x.get("mode")) for x in semantics]
            injection_mode = ("semantic" if semantic_modes
                              and all(m == "semantic" for m in semantic_modes)
                              else "helper_append")
            return {
                "task_id": task_id, "name": name, "outcome": "wired",
                "targets": targets, "test": str(test_path.relative_to(root)),
                "wired": True,
                "injection_mode": injection_mode,
                "entries": [str(x.get("entry") or "") for x in semantics],
                "fallback_reason": "; ".join(fallback_reasons),
            }
        except Exception as exc:  # noqa: BLE001
            for target, original in originals.items():
                try:
                    if target.exists() and target.read_text(encoding="utf-8") != original:
                        _write_atomic(target, original)
                except OSError:
                    pass
            if created_test and test_path.exists():
                try:
                    test_path.unlink()
                except OSError:
                    pass
            if not resolution_attempted:
                _keep_pending(task_id, str(exc)[:200])
            logger.warning("[WiringExecutor] 接线失败已回滚 %s: %s", name, exc)
            return {"task_id": task_id, "name": name, "outcome": "failed",
                    "reason": str(exc)[:300], "wired": False}
    finally:
        shutil.rmtree(staged_dir, ignore_errors=True)


def run_pending(max_tasks: Optional[int] = None,
                root: Optional[Path] = None) -> Dict[str, Any]:
    """每轮入口：最多处理 N 条 pending wiring 任务；异常隔离、幂等。"""
    if not enabled():
        return {"enabled": False, "processed": [], "count": 0}
    if not _EXEC_LOCK.acquire(blocking=False):
        return {"enabled": True, "skipped": "busy", "processed": [], "count": 0}
    try:
        from .real_task_queue import RealTaskQueue
        cap = max_tasks_per_round() if max_tasks is None else max(1, int(max_tasks))
        base = Path(root) if root is not None else ROOT
        rows = [r for r in RealTaskQueue.pending_wiring_tasks()
                if _row_is_wiring_worker_task(r)]
        rows.sort(key=lambda r: (int(r.get("priority", 99) or 99),
                                 str(r.get("created_at", ""))))
        processed: List[Dict[str, Any]] = []
        for row in rows[:cap]:
            try:
                processed.append(_process_task(row, base))
            except Exception as exc:  # noqa: BLE001
                task_id = str(row.get("task_id") or "")
                _keep_pending(task_id, f"executor_exception: {str(exc)[:160]}")
                processed.append({"task_id": task_id, "outcome": "failed",
                                  "reason": f"executor_exception: {str(exc)[:200]}"})
        return {"enabled": True, "processed": processed,
                "count": len(processed), "ts": time.time()}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[WiringExecutor] run_pending 异常: %s", exc)
        return {"enabled": True, "processed": [], "count": 0,
                "error": str(exc)[:200]}
    finally:
        _EXEC_LOCK.release()
