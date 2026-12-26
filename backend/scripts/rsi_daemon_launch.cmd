@echo off
REM ============================================================
REM  RSI daemon - actual launcher, invoked by rsi_daemon_service.cmd
REM
REM  Split into its own file on purpose (2026-10-08): doing
REM  "start /min cmd /c "cd /d "X" && "Y" -m mod args > "L" 2>&1""
REM  in one line needs four levels of quote nesting and silently
REM  produced NO log file and NO process. A dedicated .cmd gives the
REM  redirect a plain, single-level context, and "start" on THIS
REM  script detaches it from the service script's process tree.
REM
REM  ASCII only - see rsi_daemon_service.cmd for why.
REM ============================================================
setlocal

cd /d "%~dp0.." || exit /b 1

set "PY=C:\Users\LML\AppData\Local\Programs\Python\Python313\python.exe"
set "LOGDIR=D:\tmp"
set "MAX_ROUNDS=500"
set "SLEEP_SEC=30"

REM Log filename timestamp.
REM Why PowerShell instead of %date% slicing: on this zh-CN machine
REM %date% expands to "2026/10/08 ..." - it CONTAINS SLASHES. Slicing it
REM produced "rsi_daemon_80xx6/0/_941403.log", so the redirect target had
REM a "/" in it and the launch died instantly with "system cannot find
REM the path specified" (observed 2026-10-08). Let a tool that formats
REM ISO-style do it.
for /f "usebackq delims=" %%t in (`powershell -NoProfile -Command "Get-Date -Format yyyyMMdd_HHmmss"`) do set "STAMP=%%t"
if not defined STAMP set "STAMP=manual"
set "LOG=%LOGDIR%\rsi_daemon_%STAMP%.log"

set "PYTHONUNBUFFERED=1"
set "no_proxy=127.0.0.1,localhost"
set "NO_PROXY=127.0.0.1,localhost"
set "YZT_LLM_MODE=auto"
set "YZT_LLM_N_GPU_LAYERS=-1"
set "YZT_LLM_N_CTX=8192"
set "YZT_LOCAL_MODEL_PATH=C:/Users/LML/.lmstudio/models/XINGZIERAI/Ruoxianzhi/Ruoxianzhi1.0-mini.gguf"
set "YZT_EVOLVE_FITNESS_JUDGE=1"
set "YZT_RSI_LLM_BASE_URL=http://localhost:1234/v1"
set "YZT_RSI_LLM_MODEL=ruoxianzhi1.0-mini"
set "YZT_RSI_LLM_API_KEY=local"
set "YZT_LLM_TIMEOUT=900"
set "YZT_LLM_FALLBACK_BASE_URL=https://api.kilo.ai/api/gateway"
set "YZT_LLM_FALLBACK_MODEL=kilo-auto/free"
set "YZT_LLM_FALLBACK_API_KEY="
set "YZT_LLM_FALLBACK_REASONING_EFFORT=none"
set "YZT_LLM_REASONING_EFFORT=none"

REM YZT_EVOLVE_RETRY_INEFFECTIVE intentionally NOT set: one-shot switch,
REM keeping it on permanently short-circuits the ineffective hard block.

echo [%date% %time%] launching daemon, log: %LOG%

"%PY%" -m auto_evolve.engine.rsi_daemon --max-rounds %MAX_ROUNDS% --sleep %SLEEP_SEC% > "%LOG%" 2>&1

echo [%date% %time%] daemon exited (rc=%ERRORLEVEL%), log: %LOG%
endlocal
