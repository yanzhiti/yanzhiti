# -*- coding: utf-8 -*-
"""YANZHITI 本地推理后端管理 CLI。

完全替代 LM Studio：查看可用后端、测速、诊断、生成启动命令。

用法：
    python -m auto_evolve.engine.local_backend_cli list
    python -m auto_evolve.engine.local_backend_cli bench --model <name-or-path> --backend vulkan
    python -m auto_evolve.engine.local_backend_cli doctor --model <name-or-path>
    python -m auto_evolve.engine.local_backend_cli cmd --model <path> --backend cuda --n-ctx 16384
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time
import urllib.request
from typing import Any, Optional

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from auto_evolve.engine.llama_backends import (  # noqa: E402
    BACKEND_PRIORITY,
    LlamaServerRunner,
    backend_matrix,
)
from auto_evolve.engine.local_llm import find_gguf_model  # noqa: E402

_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _start_with_retry(runner: Any, timeout: int) -> bool:
    state = getattr(_start_with_retry, "_state", None)
    if state is None:
        state = {"failures": 0, "open_until": 0.0, "last_error": ""}
        _start_with_retry._state = state
    now = time.monotonic()
    if now < state["open_until"]:
        print(f"后端熔断中，{state['open_until'] - now:.0f}s 后允许重试", file=sys.stderr)
        return False
    deadline = now + max(30.0, float(timeout) * 1.5)
    last_error = ""
    for attempt in range(3):
        remaining = deadline - time.monotonic()
        if remaining <= 1:
            last_error = last_error or "总耗时超过上限"
            break
        start_timeout = max(1, min(int(timeout), int(remaining)))
        try:
            if runner.start(timeout=start_timeout):
                state["failures"] = 0
                state["open_until"] = 0.0
                state["last_error"] = ""
                return True
            last_error = runner._tail_log()[-200:] or "start() returned False"
        except Exception as exc:
            last_error = repr(exc)
        if attempt < 2 and time.monotonic() < deadline:
            time.sleep(min(2.0, 0.5 * (2 ** attempt)))
    state["failures"] = int(state["failures"]) + 1
    state["last_error"] = last_error
    if state["failures"] >= 2:
        state["open_until"] = time.monotonic() + 30.0
    print(f"后端启动失败（{state['failures']} 次）：{last_error}", file=sys.stderr)
    return False


def _resolve_model(spec: str) -> Optional[str]:
    """名字或路径都接受。"""
    if os.path.exists(spec):
        return spec
    return find_gguf_model(spec)


def cmd_list(args: argparse.Namespace) -> int:
    print("可用推理后端（优先级从上到下）：")
    print()
    for info in backend_matrix():
        mark = "✓" if info.available else "×"
        print(f" {mark} {info.backend:8s} {info.reason if not info.available else info.source}")
        if info.server_path:
            print(f"           exe  {info.server_path}")
        if info.lib_path:
            print(f"           lib  {os.path.basename(info.lib_path)}")
    print()
    print("说明：Vulkan 优先于 CUDA —— Intel Arc 在 Windows 上只能走 Vulkan，")
    print("      且 llama.cpp 的 Vulkan 后端对新架构（spark2_5 等）支持最快。")
    print("强制指定：--backend cpu|vulkan|cuda|sycl|metal")
    print("           指定不可用时会**明确告知已改用 CPU**，不会静默降级。")
    print("二进制来源优先级：YZT_LLAMACPP_BIN > 项目 bin/ > PATH > LM Studio 后端目录")
    return 0


def cmd_cmd(args: argparse.Namespace) -> int:
    path = _resolve_model(args.model)
    if not path:
        print(f"找不到模型: {args.model}", file=sys.stderr)
        return 2
    runner = LlamaServerRunner(
        model_path=path,
        backend=args.backend,
        n_ctx=args.n_ctx,
        n_threads=args.threads,
        n_ubatch=args.ubatch,
        flash_attn=args.flash_attn or None,
    )
    print(" ".join(runner.build_cmd()))
    print()
    print(f"# backend={runner.backend} source={runner.info.source}", file=sys.stderr)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    path = _resolve_model(args.model)
    if not path:
        print(f"找不到模型: {args.model}", file=sys.stderr)
        return 2
    print(f"模型: {path}")
    print(f"大小: {os.path.getsize(path) / 1073741824:.2f} GiB")
    print()

    runner = LlamaServerRunner(model_path=path, backend=args.backend, n_ctx=args.n_ctx)
    print(f"后端: {runner.backend}  来源={runner.info.source}")
    print(f"日志: {runner._log_path}")
    print("启动中 ...", flush=True)
    t0 = time.time()
    if not _start_with_retry(runner, args.timeout):
        print("启动失败。日志尾部：")
        print(runner._tail_log()[-2000:])
        return 1
    print(f"就绪，耗时 {time.time() - t0:.1f}s  {runner.base_url}")
    try:
        out = runner.chat(
            [{"role": "user", "content": "写一个 Python 函数 add(a, b) 返回两数之和，只输出代码。"}],
            max_tokens=64,
        )
        print()
        print(f"推理{'成功' if out.strip() else '返回空'}  输出 {len(out.strip())} 字符")
        if not out.strip():
            print("空输出诊断：若是推理型模型，确认 disable_reasoning 生效；")
            print("若非推理型，确认模型名/架构被当前 llama-server 版本支持。")
            print("日志：", runner._tail_log()[-600:])
            return 1
        print("---- 输出 ----")
        print(out[:400])
        return 0
    finally:
        runner.stop()


def cmd_bench(args: argparse.Namespace) -> int:
    path = _resolve_model(args.model)
    if not path:
        print(f"找不到模型: {args.model}", file=sys.stderr)
        return 2

    prompt = args.prompt or (
        "为下面这份源码新增一个函数 summarize_entries(entries: list[dict]) -> str，"
        "统计条目数与按 type 分组计数，返回形如 'total=3 a=2 b=1' 的字符串。\n\n"
        "```python\n"
        + open(
            Path(__file__).resolve().with_name("llm_rsi.py"),
            encoding="utf-8",
        ).read()[: int(args.src_chars)]
        + "\n```"
    )

    runner = LlamaServerRunner(
        model_path=path,
        backend=args.backend,
        n_ctx=args.n_ctx,
        n_threads=args.threads,
        n_ubatch=args.ubatch,
        flash_attn=args.flash_attn or None,
    )
    print(f"模型: {os.path.basename(path)}")
    print(f"后端: {runner.backend}  来源={runner.info.source}  n_ctx={args.n_ctx}")
    t0 = time.time()
    if not _start_with_retry(runner, args.timeout):
        print("启动失败：", runner._tail_log()[-1200:])
        return 1
    print(f"启动+加载: {time.time() - t0:.1f}s")
    try:
        # warmup：Vulkan 首次调用要建 pipeline，不算入稳态
        runner.chat([{"role": "user", "content": "hi"}], max_tokens=8)
        tps = []
        for r in range(args.rounds):
            t = time.time()
            out = runner.chat([{"role": "user", "content": prompt}], max_tokens=args.gen)
            dt = time.time() - t
            n = max(1, len(out) // 4)  # 粗估 token（无 usage 时）
            tps.append(n / dt)
            print(f"  round{r + 1}: {dt:6.2f}s  ~{n} tok  ≈{n / dt:5.2f} tok/s")
        warm = tps[1:] or tps
        print()
        print(f"稳态中位: {statistics.median(warm):.2f} tok/s  (max {max(warm):.2f})")
        print("注：此为客户端估算（含 HTTP 往返）。精确值看 server 日志的")
        print("    'prompt eval time' / 'eval time' 行。")
        return 0
    finally:
        runner.stop()


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="local_backend",
        description="YANZHITI 本地推理后端管理（替代 LM Studio）",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    pl = sub.add_parser("list", help="列出可用后端")
    pl.set_defaults(func=cmd_list)

    for name, fn, helptext in (
        ("cmd", cmd_cmd, "打印启动命令"),
        ("doctor", cmd_doctor, "启动并做一次真实推理"),
        ("bench", cmd_bench, "多轮测速"),
    ):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--model", required=True, help="模型名或 .gguf 路径")
        sp.add_argument("--backend", default=None, choices=list(BACKEND_PRIORITY) + [None],
                        help="不填=自动探测")
        sp.add_argument("--n-ctx", type=int, default=8192)
        sp.add_argument("--threads", type=int, default=None)
        sp.add_argument("--ubatch", type=int, default=None)
        sp.add_argument("--flash-attn", action="store_true")
        if name == "doctor":
            sp.add_argument("--timeout", type=int, default=300)
        if name == "bench":
            sp.add_argument("--rounds", type=int, default=4)
            sp.add_argument("--gen", type=int, default=256)
            sp.add_argument("--src-chars", type=int, default=6000)
            sp.add_argument("--prompt", default=None)
            sp.add_argument("--timeout", type=int, default=300)
        sp.set_defaults(func=fn)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
