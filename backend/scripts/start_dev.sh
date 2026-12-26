#!/bin/bash
# Launch YANZHITI04 dev stack (backend :8665 + frontend :8655) in a way that
# survives the agent's background-task reaping between turns.
#
# Uses `setsid nohup ... &` so each service is placed in its OWN session and is
# NOT part of the agent's process group -> it keeps running after the agent
# Bash tool call returns or the session is summarized.
#
# Idempotent: if a port is already listening, that service is skipped.
#
# Usage:
#   bash scripts/start_dev.sh          # start what's missing
#   bash scripts/start_dev.sh restart  # kill whatever is on 8665/8655 then start fresh

set -u

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CONSOLE="$ROOT/console"
LOG_DIR="$ROOT/logs"
mkdir -p "$LOG_DIR"

BACKEND_PORT=8665
FRONTEND_PORT=8655
NODE_BIN="/Users/mima0000/.workbuddy/binaries/node/versions/22.22.2/bin/node"

port_listening() {
  python3 - "$1" <<'PY'
import socket, sys
p = int(sys.argv[1])
s = socket.socket(); s.settimeout(1.0)
try:
    s.connect(("127.0.0.1", p)); print("yes")
except Exception:
    print("no")
finally:
    s.close()
PY
}

kill_port() {
  # Kill whichever pid is holding the TCP port (best-effort, ignores errors).
  python3 - "$1" <<'PY' 2>/dev/null
import socket, subprocess, sys, os
p = int(sys.argv[1])
# lsof may be unavailable; fall back to fuser
for cmd in (["lsof", "-ti", f"tcp:{p}"], ["fuser", f"{p}/tcp"]):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True).stdout.strip()
        if out:
            for pid in out.split():
                try: os.kill(int(pid), 9)
                except Exception: pass
            break
    except Exception:
        pass
PY
}

# Choose an explicit Python interpreter so the backend launch never depends on
# a bare `python3` resolving to the right venv. Prefer the project venv, fall
# back to whatever `python3` is on PATH.
if [ -x "$HOME/.yanzhiti/venv/bin/python" ]; then
  PYTHON="$HOME/.yanzhiti/venv/bin/python"
else
  PYTHON="$(command -v python3 || echo python3)"
fi

# Detach helper: prefer setsid (own session, immune to agent reaping); fall
# back to nohup (ignore SIGHUP) when setsid is unavailable. Both keep the child
# alive after the launching Bash call returns.
DETACH="setsid nohup"
if ! command -v setsid >/dev/null 2>&1; then
  DETACH="nohup"
fi

start_backend() {
  echo "[backend] starting on :$BACKEND_PORT ..."
  # Launch DIRECTLY in the background (no wrapping subshell + exec, which proved
  # racy in some shells and left the log empty). $DETACH detaches it from this
  # session so it survives after this script returns.
  $DETACH "$PYTHON" "$ROOT/scripts/run_in_venv.py" -m yanzhiti app --port "$BACKEND_PORT" \
    > "$LOG_DIR/backend_${BACKEND_PORT}.log" 2>&1 &
  echo "[backend] launched (log: $LOG_DIR/backend_${BACKEND_PORT}.log)"
}

start_frontend() {
  echo "[frontend] starting on :$FRONTEND_PORT ..."
  # IMPORTANT: vite resolves its project root from the current working directory,
  # so we must cd into $CONSOLE — otherwise it serves the project ROOT (which has
  # no index.html) and EVERY route returns 404 (including the root path).
  ( cd "$CONSOLE"; PATH="$(dirname "$NODE_BIN"):$PATH" \
    $DETACH "$NODE_BIN" ./node_modules/.bin/vite --host --port "$FRONTEND_PORT" \
    > "$LOG_DIR/frontend_${FRONTEND_PORT}.log" 2>&1 ) &
  echo "[frontend] launched (log: $LOG_DIR/frontend_${FRONTEND_PORT}.log)"
}

if [ "${1:-}" = "restart" ]; then
  echo "[restart] killing existing services on :$BACKEND_PORT / :$FRONTEND_PORT"
  kill_port "$BACKEND_PORT"
  kill_port "$FRONTEND_PORT"
  sleep 2
fi

if [ "$(port_listening "$BACKEND_PORT")" = "yes" ]; then
  echo "[backend] :$BACKEND_PORT already listening -> skip"
else
  start_backend
fi

if [ "$(port_listening "$FRONTEND_PORT")" = "yes" ]; then
  echo "[frontend] :$FRONTEND_PORT already listening -> skip"
else
  start_frontend
fi

# Poll for readiness (services need a few seconds to boot) and report status.
echo "---- waiting for services to come up ----"
for i in $(seq 1 15); do
  b="$(port_listening "$BACKEND_PORT")"
  f="$(port_listening "$FRONTEND_PORT")"
  if [ "$b" = "yes" ] && [ "$f" = "yes" ]; then
    break
  fi
  sleep 1
done
echo "---- status ----"
echo "backend  :$BACKEND_PORT -> $(port_listening "$BACKEND_PORT")"
echo "frontend :$FRONTEND_PORT -> $(port_listening "$FRONTEND_PORT")"
echo "Frontend: http://127.0.0.1:$FRONTEND_PORT"
echo "Done. Frontend: http://127.0.0.1:$FRONTEND_PORT"
