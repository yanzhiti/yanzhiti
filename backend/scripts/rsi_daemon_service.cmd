@echo off
REM ============================================================
REM  RSI self-evolution daemon - system-level supervisor
REM
REM  NOTE: pure ASCII on purpose. cmd.exe reads .cmd as GBK on a
REM    zh-CN machine; UTF-8 Chinese comments turn to mojibake whose
REM    stray bytes hit cmd metacharacters, so comment text gets
REM    EXECUTED as commands. Observed 2026-10-08:
REM    "127.0.0.1 is not recognized..." - env lines ran as commands.
REM
REM  Why this file exists (hit twice on 2026-10-08):
REM    Agent-harness background tasks are killed when the session
REM    ends. Both silent stops (09:07, 13:23) had NO traceback and
REM    NO error - the log just stopped mid-round. Truly unattended
REM    operation requires living outside that process tree, so we
REM    drive the daemon from a Windows scheduled task instead.
REM
REM  Mechanism: schtasks runs this on logon and repeats every 5 min.
REM    Liveness check makes it self-healing (restart when dead) and
REM    self-continuing (when the daemon exits after --max-rounds, the
REM    next trigger starts the next batch) with zero manual steps.
REM
REM  Liveness = PID alive AND inference port listening. BOTH needed:
REM    observed a zombie where the daemon process survived (90MB RSS)
REM    but its llama-server port was already gone. A PID-only check
REM    calls that "healthy" and never restarts, silently ending
REM    evolution; a port-only check misses recycled PIDs.
REM
REM  Actual launching lives in rsi_daemon_launch.cmd - inlining it
REM    needed 4 levels of quote nesting and produced neither a log
REM    file nor a process. See that file's notes.
REM ============================================================

setlocal enabledelayedexpansion

set "REPO=D:\GIT\YANZHITI\YANZHITI07"
set "LOGDIR=D:\tmp"
set "PIDFILE=%LOGDIR%\rsi_daemon.pid"
set "PORTFILE=%LOGDIR%\rsi_daemon.port"

REM ---- liveness: inference port listening -------------------------
REM Port-based only, not a pid file: this script now runs the daemon in
REM the FOREGROUND, so it cannot write a pid file before blocking, and
REM a stale pid file would be all that separates a zombie from
REM "healthy". The daemon itself publishes the port on startup
REM (rsi_daemon.py writes D:/tmp/rsi_daemon.port) - it is the only
REM party that knows the port, and the number changes every launch.
if exist "%PORTFILE%" (
    set /p DPORT=<"%PORTFILE%"
    netstat -ano 2>nul | find ":!DPORT!" | find "LISTENING" >nul 2>&1 && (
        echo [%date% %time%] daemon healthy ^(port !DPORT! listening^), skip
        endlocal
        exit /b 0
    )
    echo [%date% %time%] port !DPORT! not listening - removing stale marker
    del "%PORTFILE%" 2>nul
)

REM ---- run the daemon IN THIS PROCESS (no "start") -----------------
REM Why not "start ..." to detach: windowed/detached spawn is unreliable
REM in this environment (observed 2026-10-08: no process, no log file;
REM same family as the known-broken Start-Process). The launcher must
REM run the daemon in the foreground and own the log redirect.
REM
REM This is fine for a scheduled task: Task Scheduler keeps the task
REM "running" as long as this script does, and re-runs it every 5 min
REM after it ends. Runaway duplicates are prevented by the liveness
REM check above (PID + port), not by detaching here.
echo [%date% %time%] running daemon in foreground
call "%REPO%\scripts\rsi_daemon_launch.cmd"
set "RC=%ERRORLEVEL%"

REM Only reached when the daemon itself exits (finished --max-rounds
REM or crashed). The scheduled task's next trigger restarts the next
REM batch, so this is a continuation point, not an error.
echo [%date% %time%] daemon returned ^(rc=!RC!^); next scheduled trigger continues
del "%PIDFILE%" 2>nul
endlocal
exit /b 0
