@echo off
REM ============================================================
REM RSI continuous evolution launcher - LOCAL FIRST (ASCII only)
REM
REM Primary LLM: Volcengine Ark Plan endpoint (kimi-k3.2-flash)
REM Fallback: local self-managed llama-server (127.0.0.1:1234, alias t1)
REM
REM NOTE: keep this file pure ASCII. The Chinese-comment variant
REM   (start_rsi_kilo.cmd) gets its REM lines split by the GBK code page
REM   and the fragments are executed as commands.
REM NOTE: context window MUST match the local server ctx (16384),
REM   otherwise the client computes a budget from a 131072 window and
REM   the server rejects the request as context overflow.
REM ============================================================

cd /d D:\GIT\YANZHITI\YANZHITI_DESK\backend

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"

set "PYEXE=C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"

REM --- HTTP mode, talking to the local server ---
set "YZT_LLM_MODE=http"
set "YZT_RSI_LLM_BASE_URL=https://ark.cn-beijing.volces.com/api/plan/v3"
set "YZT_RSI_LLM_MODEL=kimi-k3.2-flash"
REM API key from env: YZT_RSI_LLM_API_KEY (never commit plaintext)

REM --- context / budget ---
set "YZT_LLM_MAX_CONTEXT=16384"
set "YZT_LLM_THINKING_BUDGET_CAP=8192"

REM --- timeouts: local model runs at ~12 tok/s, so a 2500-token
REM     Phase 2 rewrite needs ~200s; headers may take >90s on a
REM     long prefill, so raise the header timeout as well ---
set "YZT_LLM_TIMEOUT=900"
set "YZT_LLM_RESPONSE_HEADER_TIMEOUT=300"
set "YZT_LLM_STREAM_READ_TIMEOUT=300"
set "YZT_LLM_REASONING_ONLY_TIMEOUT=180"
set "YZT_LLM_CONTENT_PHASE_TIMEOUT=600"
set "YZT_LLM_PROBE_TIMEOUT=30"

REM --- register t1 as a reasoning model (extra thinking headroom) ---
set "YZT_THINKING_MODEL_EXTRA=t1"

REM --- suppress reasoning on Kilo primary endpoint (real RSI prompt:
REM     without this, reasoning bloats >5000 tokens and content=0;
REM     with "none", evolve/reflect/validate all 2.2~4.0s, JSON OK).
REM     Scoped to primary only; local t1 fallback unaffected. ---
set "YZT_LLM_REASONING_EFFORT=none"

REM --- never route the local endpoint through the http proxy ---
set "NO_PROXY=127.0.0.1,localhost"
set "no_proxy=127.0.0.1,localhost"

REM --- real fitness judge: run the actual pytest suite for verdicts ---
set "YZT_EVOLVE_FITNESS_JUDGE=1"
set "YZT_META_CC_TOLERANCE=4"
set "YZT_META_CC_RATIO=2.0"
set "YZT_META_MAX_DIFF_LINES=300"
set "YZT_ARCH_MAX_CYCLOMATIC=12"
set "YZT_META_MIN_INTERVAL_SEC=300"
set "YZT_META_MAX_PER_DAY=24"
set "YZT_PROGRESSIVE_ADOPT_MAX_PER_DAY=2"
set "YZT_GATE_ADAPTIVE=1"
set "YZT_FEATURE_FOUNDRY=1"
set "YZT_FEATURE_FOUNDRY_EVERY=12"
set "YZT_FRONTEND_FOUNDRY=1"
set "YZT_FRONTEND_FOUNDRY_EVERY=4"

REM --- primary endpoint: Kilo free gateway (2026-12-23 verified anonymous) ---
REM --- fallback endpoint: local llama-server (Intel Arc 130V Vulkan, ~12.6 tok/s) ---
set "YZT_LLM_FALLBACK_BASE_URL=http://127.0.0.1:1234/v1"
set "YZT_LLM_FALLBACK_MODEL=t1"
set "YZT_LLM_FALLBACK_API_KEY="

"%PYEXE%" -u -m auto_evolve.engine.rsi_daemon ^
    --no-model-pool ^
    --base-url https://ark.cn-beijing.volces.com/api/plan/v3 ^
    --model kimi-k3.2-flash ^
    --api-key %YZT_RSI_LLM_API_KEY% ^
    --max-rounds 999999 ^
    --sleep 30 ^
    > rsi_local_run.log 2> rsi_local_run.err
