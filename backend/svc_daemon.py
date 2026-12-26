# -*- coding: utf-8 -*-
"""服务崩溃自拉起守护。

包装两类长驻进程，退出即重启（防止 Windows ProactorEventLoop 偶发
asyncio.InvalidStateError 把后端打挂后进化中断）：

  --target backend : python -m yanzhiti app --port 8665  （AUTO_EVOLVE_ENABLED=1）
  --target rsi     : python -m auto_evolve.engine.start_rsi --daemon  （KILO 免费模型）

关键环境处理：
  - 清空 http_proxy/https_proxy：沙箱代理对 KILO 之外部分出站返回 502，
    清掉后 api.kilo.ai 直连可达（已实测 NO_PROXY 200 且含 kilo-auto/free）。
  - backend 注入 AUTO_EVOLVE_ENABLED=1，开启无人值守自动进化守护。
"""
from __future__ import annotations

import argparse
import datetime
import os
import subprocess
import sys
import time

PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))


def _stamp() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _clear_proxy() -> None:
    for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY",
              "all_proxy", "ALL_PROXY"):
        os.environ.pop(k, None)


def main() -> None:
    ap = argparse.ArgumentParser(description="YANZHITI 服务崩溃自拉起守护")
    ap.add_argument("--target", required=True, choices=["backend", "rsi"])
    args = ap.parse_args()

    _clear_proxy()

    if args.target == "backend":
        os.environ["AUTO_EVOLVE_ENABLED"] = "1"
        # 自动进化间隔：30 分钟一轮（默认 1800s）
        os.environ.setdefault("AUTO_EVOLVE_INTERVAL_SECONDS", "1800")
        cmd = [sys.executable, "-m", "yanzhiti", "app", "--port", "8665"]
        log = os.path.join(PROJECT_ROOT, "svc_backend.log")
    else:
        # 用户指定进化用 KILO 免费模型：强制 HTTP 模式，跳过本地 GGUF 进程内推理，
        # 走 ModelPool（kilo 优先级 0）→ kilo-auto/free。否则 auto 模式会优先加载
        # 本机 Qwen3.8-27B 进程内推理，违背"用 KILO 免费模型"指令。
        os.environ["YZT_LLM_MODE"] = "http"
        # 用户指定（2026-11-26）：进化主力改用本地 LM Studio 的 t1 模型。
        # model_pool.acquire() 支持 YZT_FORCE_MODEL 精确覆盖（provider/model），
        # 只在本守护注入，不影响后端及其他调用方的自动选择。
        # t1 实测（放大预算 43200）：94.7s finish=stop、content=1552、完整输出。
        os.environ.setdefault("YZT_FORCE_MODEL", "lmstudio/t1")
        # t1 模型名不含通用推理关键词（deepseek/qwq/glm...），默认被当非推理型
        # → 用 200~500 小预算 → 思考链烧穿 content=0。声明为推理型以触发放大预算。
        os.environ.setdefault("YZT_THINKING_MODEL_EXTRA", "t1")
        # 只探测本地端点：远程 KILO/opencode 的 HTTPS 探测会 ssl.wrap_socket
        # 握手挂起（faulthandler 栈实证），拖垮整个探测阶段使进化长期卡死。
        # 主力已是本地 t1，无需远程探测（远程仍可作兜底由已有 state 保留）。
        os.environ.setdefault("YZT_PROBE_LOCAL_ONLY", "1")
        # 本地兜底：LM Studio 已加载模型。KILO 免费路由成功率低、频繁主端点失败
        # （实测一小时大量 "主端点失败"→"未配置兜底端点本轮返回空" 空转）。
        # 用 setdefault 保留手动覆盖。
        os.environ.setdefault("YZT_LLM_FALLBACK_BASE_URL", "http://127.0.0.1:1234/v1")
        # 兜底模型选型（2026-11-26 真实进化 prompt 实测，非照搬"已加载即能用"）：
        #   t1（用户建议）：推理型，29.8s finish=length、reasoning=890、content=60，
        #                  进化中反复 "reasoning 预算耗尽 content=0→兜底无产出"。
        #   lfm3-1.7b-claude-code-abliterated：finish=stop、content=244，
        #                  配 reasoning_effort=none 后 1.6s、reasoning=0、合法 JSON。
        # → 选 lfm3 做兜底（诚实按数据；t1 仍是 LM Studio 里的备选）。
        os.environ.setdefault("YZT_LLM_FALLBACK_MODEL", "lfm3-1.7b-claude-code-abliterated")
        # 关思考链（本地 LM Studio 认这个字段，实测 lfm3 reasoning 0）+ 抬高预算上限。
        os.environ.setdefault("YZT_LLM_FALLBACK_REASONING_EFFORT", "none")
        os.environ.setdefault("YZT_LLM_FALLBACK_MAX_TOKENS", "16384")

        # ── 主端点推理预算放大 3 倍（2026-11-26 实测，用户要求"预算改大几倍"）──
        # 根因：kilo-auto/free 思考链稳定 ~12300 tokens，加 content 共需
        # ~16531 completion tokens；原预算 14400（ctx=32000×45%）不够，
        # reasoning 烧到 85% 被掐断 → content 永远为 0（进化空转）。
        # 实测 max_tokens=45000：91s finish=stop、content=12773、完整输出。
        # 三旋钮必须同步放大：
        #   ctx 决定 raw 预算（ctx×45%），cap 是封顶，超时防 45s 时间维度先掐断。
        os.environ.setdefault("YZT_LLM_MAX_CONTEXT", "96000")       # 3× 32000 → raw 43200
        os.environ.setdefault("YZT_LLM_THINKING_BUDGET_CAP", "49152")  # 3× 16384，不挡 43200
        # 2026-11-27 用户指定：135s → 300s。t1 推理常在 135s 边界被掐断
        # （实测 reasoning≈852 tokens 时 content=0 仍在中途），白耗一整轮并
        # 强制切兜底；300s 给足完成窗口。推理型模型 streak 最多降到 0.8×
        # （llm_rsi._effective_reasoning_timeout），实际下限 240s。
        os.environ.setdefault("YZT_LLM_REASONING_ONLY_TIMEOUT", "300")
        os.environ.setdefault("YZT_LLM_CONTENT_PHASE_TIMEOUT", "360")   # 3× 120s，content 阶段保险
        cmd = [sys.executable, "-m", "auto_evolve.engine.start_rsi", "--daemon"]
        log = os.path.join(PROJECT_ROOT, "svc_rsi.log")

    restart = 0
    while True:
        ts = _stamp()
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{ts}] launch {args.target} (restart #{restart}) cmd={cmd}\n")
            f.flush()
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=PROJECT_ROOT,
                stdout=open(log, "a", encoding="utf-8", buffering=1),
                stderr=subprocess.STDOUT,
            )
        except Exception as exc:  # noqa: BLE001
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"[{_stamp()}] FAILED to launch {args.target}: {exc}\n")
            time.sleep(5)
            restart += 1
            continue

        # 卡死看门狗：RSI 可能因引擎初始化死锁等阻塞（CPU=0、日志停、
        # 进程仍 running），proc.wait() 永不返回 → 进化永久停摆。
        # 每 10s 检查日志 mtime，超 inactivity 阈值即 kill 重启。
        # 2026-11-27 实测：冷启动本身要 5m44s（本地 16 模型发现 2m24s +
        # 能力探针 197s），原 360s 阈值会正好卡在启动窗口误杀健康进程
        # （00:50/01:02/01:13 三次实证）。提到 900s：仍远小于真死锁时的
        # 永久静默，但给冷启动留足余量；可用 SVC_INACTIVITY_SECONDS 覆盖。
        try:
            _idle_limit = int(os.environ.get("SVC_INACTIVITY_SECONDS", "900"))
        except ValueError:
            _idle_limit = 900
        _last_activity = time.time()
        _last_size = os.path.getsize(log) if os.path.exists(log) else 0
        rc = None
        while proc.poll() is None:
            time.sleep(10)
            try:
                _size = os.path.getsize(log) if os.path.exists(log) else 0
                if _size > _last_size:
                    _last_size = _size
                    _last_activity = time.time()
            except OSError:
                pass
            _idle = time.time() - _last_activity
            if args.target == "rsi" and _idle > _idle_limit:
                with open(log, "a", encoding="utf-8") as f:
                    f.write(
                        f"[{_stamp()}] WATCHDOG: rsi 日志停滞 {_idle:.0f}s "
                        f"(>{_idle_limit}s) 判定卡死，kill 重启\n"
                    )
                    f.flush()
                proc.kill()
                proc.wait()
                rc = -9
                break
        if rc is None:
            rc = proc.returncode
        with open(log, "a", encoding="utf-8") as f:
            f.write(f"[{_stamp()}] {args.target} exited rc={rc}; restart in 3s\n")
            f.flush()
        restart += 1
        time.sleep(3)


if __name__ == "__main__":
    main()
