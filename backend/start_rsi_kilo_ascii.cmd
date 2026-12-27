@echo off

cd /d D:\GIT\YANZHITI\YANZHITI_DESK\backend

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "PYEXE=C:\Users\Admin\AppData\Local\Programs\Python\Python312\python.exe"

set "YZT_LLM_MODE=http"

set "YZT_LLM_MAX_CONTEXT=131072"

set "YZT_LLM_THINKING_BUDGET_CAP=32768"

set "YZT_LLM_PROBE_TIMEOUT=60"

set "YZT_LLM_FALLBACK_MAX_TOKENS=16384"

set "YZT_LLM_FALLBACK_THINKING_MAX_TOKENS=8192"

set "YZT_LLM_TIMEOUT=600"

set "YZT_LLM_REASONING_ONLY_TIMEOUT=600"

set "YZT_RSI_LLM_BASE_URL=https://api.kilo.ai/api/gateway"
set "YZT_RSI_LLM_MODEL=nvidia/nemotron-3.5-super-vl:free"
set "YZT_RSI_LLM_API_KEY=anonymous"

set "YZT_LLM_FALLBACK_BASE_URL=http://127.0.0.1:1234/v1"
set "YZT_LLM_FALLBACK_MODEL=t1"
set "YZT_LLM_FALLBACK_API_KEY="

set "YZT_THINKING_MODEL_EXTRA=t1"

set "YZT_LLM_REASONING_EFFORT=none"

set "NO_PROXY=127.0.0.1,localhost"
set "no_proxy=127.0.0.1,localhost"

set "YZT_EVOLVE_FITNESS_JUDGE=1"

"%PYEXE%" -m auto_evolve.engine.rsi_daemon ^
    --no-model-pool ^
    --base-url https://api.kilo.ai/api/gateway ^
    --model nvidia/nemotron-3.5-super-vl:free ^
    --api-key anonymous ^
    --max-rounds 999999 ^
    --sleep 30 ^
    > rsi_kilo_run.log 2> rsi_kilo_run.err
