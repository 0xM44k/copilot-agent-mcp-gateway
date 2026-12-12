#!/usr/bin/env bash
# SupplierChangeCoPilot — start/restart script
# Usage: ./start-dashboard.sh [stop|restart|status]

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
APP_PY="$APP_DIR/app.py"
RUNTIME_DIR="$APP_DIR/runtime"
PID_DIR="$RUNTIME_DIR/pids"
LOG_DIR="$RUNTIME_DIR/logs"
PID_FILE="$PID_DIR/dashboard.pid"
LOG_FILE="$LOG_DIR/dashboard.log"
PORT=5090

# ── Helpers ──

# Pick a Python that exists on this machine. Order:
#   1. VENV_PYTHON, if the caller set it
#   2. This project's .venv or venv (Linux/macOS bin/, Windows Scripts/)
#   3. An already-activated virtualenv ($VIRTUAL_ENV)
#   4. python3, then python, on PATH
resolve_python() {
    local candidate candidates=()

    if [ -n "${VENV_PYTHON:-}" ]; then
        candidates+=("$VENV_PYTHON")
    fi

    candidates+=(
        "$APP_DIR/.venv/bin/python"
        "$APP_DIR/.venv/bin/python3"
        "$APP_DIR/venv/bin/python"
        "$APP_DIR/venv/bin/python3"
        "$APP_DIR/.venv/Scripts/python.exe"
        "$APP_DIR/.venv/Scripts/python"
        "$APP_DIR/venv/Scripts/python.exe"
        "$APP_DIR/venv/Scripts/python"
    )

    if [ -n "${VIRTUAL_ENV:-}" ]; then
        candidates+=(
            "$VIRTUAL_ENV/bin/python"
            "$VIRTUAL_ENV/bin/python3"
            "$VIRTUAL_ENV/Scripts/python.exe"
            "$VIRTUAL_ENV/Scripts/python"
        )
    fi

    for candidate in "${candidates[@]}"; do
        if [ -x "$candidate" ]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done

    if command -v python3 >/dev/null 2>&1; then
        command -v python3
        return 0
    fi
    if command -v python >/dev/null 2>&1; then
        command -v python
        return 0
    fi
    return 1
}

is_running() {
    if [ -f "$PID_FILE" ]; then
        local pid
        pid=$(cat "$PID_FILE" 2>/dev/null)
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            echo "$pid"
            return 0
        fi
    fi
    # Fallback: check port
    local pid
    pid=$(lsof -ti:"$PORT" 2>/dev/null | head -1)
    if [ -n "$pid" ]; then
        echo "$pid"
        return 0
    fi
    return 1
}

stop_dashboard() {
    local pid
    if pid=$(is_running); then
        echo "Stopping dashboard (PID $pid)..."
        kill "$pid" 2>/dev/null
        sleep 1
        # Force kill if still alive
        if kill -0 "$pid" 2>/dev/null; then
            kill -9 "$pid" 2>/dev/null
        fi
        # Clean up any remaining processes on the port
        lsof -ti:"$PORT" 2>/dev/null | xargs -r kill -9 2>/dev/null
        rm -f "$PID_FILE"
        echo "Stopped."
    else
        echo "Dashboard is not running."
    fi
}

start_dashboard() {
    if pid=$(is_running); then
        echo "Dashboard already running (PID $pid) on port $PORT."
        echo "Use '$0 restart' to restart."
        return 0
    fi

    if ! VENV_PYTHON="$(resolve_python)"; then
        echo "ERROR: Python not found."
        echo "  Looked in $APP_DIR/.venv, \$VIRTUAL_ENV, and python3/python on PATH."
        echo "  Set VENV_PYTHON to the interpreter you want, or create $APP_DIR/.venv."
        exit 1
    fi
    echo "Using Python: $VENV_PYTHON"
    mkdir -p "$LOG_DIR" "$PID_DIR"
    if [ -f "$APP_DIR/dashboard.log" ] && [ ! -f "$LOG_FILE" ]; then
        mv "$APP_DIR/dashboard.log" "$LOG_FILE"
    fi
    if [ -f "$APP_DIR/logs/dashboard.log" ] && [ ! -f "$LOG_FILE" ]; then
        mv "$APP_DIR/logs/dashboard.log" "$LOG_FILE"
    fi

    # Check if user is in docker group
    if ! groups | grep -q docker; then
        echo "Starting with 'sg docker' (docker group not active in current session)..."
        sg docker -c "nohup $VENV_PYTHON $APP_PY >> $LOG_FILE 2>&1 &"
    else
        nohup "$VENV_PYTHON" "$APP_PY" >> "$LOG_FILE" 2>&1 &
    fi

    sleep 2

    if pid=$(is_running); then
        echo "Dashboard started (PID $pid)"
        echo "  URL: https://localhost:$PORT"
        echo "  Log: $LOG_FILE"
    else
        echo "ERROR: Dashboard failed to start. Check $LOG_FILE"
        tail -5 "$LOG_FILE" 2>/dev/null
        exit 1
    fi
}

show_status() {
    if pid=$(is_running); then
        echo "Dashboard is RUNNING (PID $pid) on port $PORT"
        echo "  URL: https://localhost:$PORT"
    else
        echo "Dashboard is STOPPED"
    fi
}

# ── Main ──

case "${1:-start}" in
    stop)
        stop_dashboard
        ;;
    restart)
        stop_dashboard
        start_dashboard
        ;;
    status)
        show_status
        ;;
    python-path)
        resolve_python || exit 1
        ;;
    start)
        start_dashboard
        ;;
    *)
        echo "Usage: $0 [start|stop|restart|status|python-path]"
        exit 1
        ;;
esac
