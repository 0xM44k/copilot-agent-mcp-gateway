#!/usr/bin/env bash
# CloudConnector PoC — Start/Stop All Services
# Usage: ./start-all.sh [stop|restart|status]
#
# Startup order:
#   1. Database (joins the shared cc-services-net bridge network)
#   2. Backend services (API, CmdLine, MSG, File, AWS) — parallel
#   3. Gateway Engine + Nginx LB (depends on healthy backends)
#   4. Keycloak (existing container, or compose when certs are present)
#   5. MCP store and host processes (gateway :8090, server :8100, services)
#   6. Dashboard (project virtualenv, Flask on :5090)
#
# Stop order is reversed.

set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")" && pwd)"
COMPOSE_DIR="$APP_DIR/compose"

# Compose files in startup order
DB_COMPOSE="docker-compose-db-service.yml"
SVC_COMPOSE=(
    "docker-compose-rest.yml"
    "docker-compose-cli.yml"
    "docker-compose-msg.yml"
    "docker-compose-file.yml"
    "docker-compose-aws.yml"
)
GW_COMPOSE="docker-compose-gateway.yml"
KC_COMPOSE="docker-compose-keycloak.yml"
MCP_DB_COMPOSE="docker-compose-mcp-store.yml"
RUNTIME_DIR="$APP_DIR/runtime"
LOG_DIR="$RUNTIME_DIR/logs"
PID_DIR="$RUNTIME_DIR/pids"

GREEN='\033[0;32m'
RED='\033[0;31m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
NC='\033[0m'

# ── Helpers ──

compose_cmd() {
    local file="$1"; shift
    if ! groups | grep -q docker; then
        sg docker -c "cd $COMPOSE_DIR && docker compose -f $file $*"
    else
        (cd "$COMPOSE_DIR" && docker compose -f "$file" "$@")
    fi
}

network_name() {
    local name
    name=$(grep -E '^CC_NETWORK_NAME=' "$COMPOSE_DIR/.env" 2>/dev/null | cut -d= -f2- | tr -d '[:space:]')
    echo "${name:-cc-services-net}"
}

ensure_network() {
    local name
    name=$(network_name)
    if docker network inspect "$name" >/dev/null 2>&1; then
        return 0
    fi
    echo "  Creating network ${name}..."
    docker network create "$name" >/dev/null
}

# Remove the shared network only when nothing is still attached.
# Another project (the agentic MCP stack) also joins this network.
release_network() {
    local name holders
    name=$(network_name)
    if ! docker network inspect "$name" >/dev/null 2>&1; then
        return 0
    fi
    holders=$(docker network inspect "$name" --format '{{range $id, $c := .Containers}}{{$c.Name}} {{end}}')
    holders=$(echo "$holders" | tr -s ' ' | sed 's/^ //;s/ $//')
    if [ -z "$holders" ]; then
        docker network rm "$name" >/dev/null
        echo "  Removed network ${name}."
    else
        echo "  Network ${name} kept. Still used by: ${holders}"
    fi
}

wait_healthy() {
    local container="$1"
    local timeout="${2:-60}"
    local elapsed=0
    printf "  Waiting for ${CYAN}%s${NC} to be healthy..." "$container"
    while [ $elapsed -lt $timeout ]; do
        local health
        health=$(docker inspect --format='{{.State.Health.Status}}' "$container" 2>/dev/null || echo "missing")
        if [ "$health" = "healthy" ]; then
            printf " ${GREEN}OK${NC} (%ds)\n" "$elapsed"
            return 0
        fi
        sleep 2
        elapsed=$((elapsed + 2))
        printf "."
    done
    printf " ${RED}TIMEOUT${NC} (%ds)\n" "$timeout"
    return 1
}

container_state() {
    docker inspect --format='{{.State.Status}}' "$1" 2>/dev/null || echo "not found"
}

start_keycloak() {
    local state
    state=$(container_state KeyCloak_IDP)
    if [ "$state" = "running" ]; then
        echo "  KeyCloak_IDP already running"
    elif [ "$state" = "exited" ] || [ "$state" = "created" ]; then
        echo "  Starting existing KeyCloak_IDP container..."
        docker start KeyCloak_IDP >/dev/null
    elif [ ! -f "$APP_DIR/keycloak/certs/server.crt.pem" ] || [ ! -f "$APP_DIR/keycloak/certs/server.key.pem" ]; then
        echo -e "  ${YELLOW}Keycloak not started:${NC} no KeyCloak_IDP container and certs are missing at keycloak/certs/"
        return 0
    else
        echo "  Creating KeyCloak_IDP from compose..."
        compose_cmd "$KC_COMPOSE" up -d
    fi
    load_keycloak_realm
}

load_keycloak_realm() {
    local py
    py=$("$APP_DIR/start-dashboard.sh" python-path)
    if [ ! -f "$APP_DIR/keycloak/realm-state/realm-state.json" ]; then
        echo -e "  ${YELLOW}No realm file:${NC} keycloak/realm-state/realm-state.json"
        return 0
    fi
    echo "  Loading keycloak/realm-state/realm-state.json into Keycloak..."
    local i code
    code=000
    for i in $(seq 1 45); do
        code=$(curl -sk -o /dev/null -w '%{http_code}' https://127.0.0.1:8543/realms/master || echo 000)
        if [ "$code" = "200" ]; then
            break
        fi
        sleep 2
    done
    if [ "$code" != "200" ]; then
        echo -e "  ${YELLOW}Keycloak realm not loaded:${NC} https://127.0.0.1:8543 did not answer"
        return 0
    fi
    if KC_BOOTSTRAP_BASE_URL="https://127.0.0.1:8543" \
        "$py" "$APP_DIR/scripts/keycloak_realm_state.py" import; then
        echo "  Keycloak realm loaded from realm-state.json"
    else
        echo -e "  ${YELLOW}Keycloak realm file was not loaded.${NC}"
    fi
}

host_pid_running() {
    local pidfile="$1"
    local pid
    [ -f "$pidfile" ] || return 1
    pid=$(cat "$pidfile" 2>/dev/null || true)
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

stop_host_pid() {
    local name="$1"
    local pidfile="$2"
    if host_pid_running "$pidfile"; then
        local pid
        pid=$(cat "$pidfile")
        echo "  Stopping ${name} (PID $pid)..."
        kill "$pid" 2>/dev/null || true
        sleep 1
        kill -9 "$pid" 2>/dev/null || true
    fi
    rm -f "$pidfile"
}

start_host_proc() {
    local name="$1"
    local pidfile="$2"
    local logfile="$3"
    shift 3
    if host_pid_running "$pidfile"; then
        echo "  ${name} already running (PID $(cat "$pidfile"))"
        return 0
    fi
    mkdir -p "$(dirname "$pidfile")" "$(dirname "$logfile")"
    nohup "$@" >>"$logfile" 2>&1 &
    echo $! >"$pidfile"
    sleep 1
    if host_pid_running "$pidfile"; then
        echo "  ${name} started (PID $(cat "$pidfile"))"
    else
        echo -e "  ${RED}${name} failed to start.${NC} See $logfile"
        tail -5 "$logfile" 2>/dev/null || true
    fi
}

CONTAINER_LOGS=(
    BEnd_DB_Svcs BEnd_API_Svcs BEnd_CmdLine_Svcs BEnd_Msg_Svcs
    BEnd_File_Svcs BEnd_AWS_Svcs CC_Gateway_LB KeyCloak_IDP cc_mcp_store_db
)

follow_container_logs() {
    mkdir -p "$LOG_DIR" "$PID_DIR"
    local c pidfile logfile
    for c in "${CONTAINER_LOGS[@]}"; do
        [ "$(container_state "$c")" = "running" ] || continue
        pidfile="$PID_DIR/follow-${c}.pid"
        logfile="$LOG_DIR/${c}.log"
        if host_pid_running "$pidfile"; then
            continue
        fi
        if [ ! -s "$logfile" ]; then
            docker logs --tail 200 "$c" >"$logfile" 2>&1 || true
        fi
        nohup docker logs -f --tail 0 "$c" >>"$logfile" 2>&1 &
        echo $! >"$pidfile"
    done
    echo "  Container logs are appending under runtime/logs/"
}

stop_container_log_follows() {
    local pidfile
    for pidfile in "$PID_DIR"/follow-*.pid; do
        [ -e "$pidfile" ] || continue
        stop_host_pid "log follow" "$pidfile"
    done
}

start_mcp() {
    local py
    py=$("$APP_DIR/start-dashboard.sh" python-path)
    echo "  MCP Python: $py"
    compose_cmd "$MCP_DB_COMPOSE" up -d
    wait_healthy "cc_mcp_store_db" 60 || true

    # Prefer isolated verify DB (init.json cloud_connector_db.database); override with CC_MCP_DB_NAME.
    MCP_BUSINESS_DB="${CC_MCP_DB_NAME:-cloud_connector_verify}"
    DB_HOST=127.0.0.1 DB_PORT=3309 DB_USER=clouduser DB_PASS=cloudpass DB_NAME="$MCP_BUSINESS_DB" PORT=8202 \
        start_host_proc "MCP DB service" \
        "$PID_DIR/mcp-db.pid" "$LOG_DIR/mcp-db.log" \
        "$py" "$APP_DIR/mcp_services/mcp_db_service.py"

    DB_HOST=127.0.0.1 DB_PORT=3309 DB_USER=clouduser DB_PASS=cloudpass DB_NAME="$MCP_BUSINESS_DB" PORT=8201 \
        start_host_proc "MCP API service" \
        "$PID_DIR/mcp-api.pid" "$LOG_DIR/mcp-api.log" \
        "$py" "$APP_DIR/mcp_services/mcp_api_service.py"

    PORT=8100 MCP_DB_URL=http://127.0.0.1:8202 MCP_API_URL=http://127.0.0.1:8201 \
        start_host_proc "MCP server" \
        "$PID_DIR/mcp-server.pid" "$LOG_DIR/mcp-server.log" \
        "$py" "$APP_DIR/mcp_server/mcp_server.py"

    start_host_proc "MCP gateway" \
        "$PID_DIR/mcp-gateway.pid" "$LOG_DIR/mcp-gateway.log" \
        "$py" "$APP_DIR/mcp_gateway/cc_mcp_gateway.py"
}

stop_mcp() {
    stop_host_pid "MCP gateway" "$PID_DIR/mcp-gateway.pid"
    stop_host_pid "MCP server" "$PID_DIR/mcp-server.pid"
    stop_host_pid "MCP API service" "$PID_DIR/mcp-api.pid"
    stop_host_pid "MCP DB service" "$PID_DIR/mcp-db.pid"
    if [ "$(container_state cc_mcp_store_db)" != "not found" ]; then
        compose_cmd "$MCP_DB_COMPOSE" down
    fi
}

# ── Start ──

start_all() {
    echo -e "${CYAN}═══════════════════════════════════════════════════${NC}"
    echo -e "${CYAN}  CloudConnector PoC — Starting All Services${NC}"
    echo -e "${CYAN}═══════════════════════════════════════════════════${NC}"
    echo ""

    # Step 0: Auto-bootstrap .env, compose/.env, init.json, and local certificates if missing
    if [[ -f "$APP_DIR/scripts/setup_env.py" ]]; then
        python3 "$APP_DIR/scripts/setup_env.py"
    fi
    if [[ -f "$APP_DIR/scripts/setup_certs.py" ]] && ! python3 "$APP_DIR/scripts/setup_certs.py" --check >/dev/null 2>&1; then
        echo -e "  ${YELLOW}Generating missing local TLS, Keycloak, STS & agent certificates...${NC}"
        python3 "$APP_DIR/scripts/setup_certs.py"
    fi

    # Step 1: Database (shared network must exist first; it is external)
    echo -e "${YELLOW}[1/6]${NC} Starting Database (MariaDB)..."
    ensure_network
    compose_cmd "$DB_COMPOSE" up -d
    wait_healthy "BEnd_DB_Svcs" 60
    echo ""

    # Step 2: Backend services (parallel)
    echo -e "${YELLOW}[2/6]${NC} Starting Backend Services..."
    for f in "${SVC_COMPOSE[@]}"; do
        local name="${f#docker-compose-}"
        name="${name%.yml}"
        echo -e "  Starting ${CYAN}$name${NC}..."
        compose_cmd "$f" up -d
    done
    echo "  Waiting for services to become healthy..."
    sleep 3
    for container in BEnd_API_Svcs BEnd_CmdLine_Svcs BEnd_Msg_Svcs BEnd_File_Svcs BEnd_AWS_Svcs; do
        wait_healthy "$container" 45
    done
    echo ""

    # Step 3: Gateway Engine + LB
    echo -e "${YELLOW}[3/6]${NC} Starting Gateway Engine (replicas + Nginx LB)..."
    compose_cmd "$GW_COMPOSE" up -d
    wait_healthy "CC_Gateway_LB" 45
    echo ""

    echo -e "${YELLOW}[4/6]${NC} Starting Keycloak..."
    start_keycloak
    echo ""

    echo -e "${YELLOW}[5/6]${NC} Starting MCP stack..."
    start_mcp
    echo ""

    echo -e "${YELLOW}[6/6]${NC} Starting Dashboard..."
    "$APP_DIR/start-dashboard.sh" start
    follow_container_logs
    echo ""

    # Summary
    echo -e "${GREEN}═══════════════════════════════════════════════════${NC}"
    echo -e "${GREEN}  All services started!${NC}"
    echo -e "${GREEN}═══════════════════════════════════════════════════${NC}"
    show_status
}

# ── Stop ──

stop_all() {
    echo -e "${CYAN}═══════════════════════════════════════════════════${NC}"
    echo -e "${CYAN}  CloudConnector PoC — Stopping All Services${NC}"
    echo -e "${CYAN}═══════════════════════════════════════════════════${NC}"
    echo ""

    # Reverse order: Dashboard → Gateway → Services → DB
    echo "  Stopping container log followers..."
    stop_container_log_follows
    echo -e "${YELLOW}[1/6]${NC} Stopping Dashboard..."
    "$APP_DIR/start-dashboard.sh" stop
    echo ""

    echo -e "${YELLOW}[2/6]${NC} Stopping MCP stack..."
    stop_mcp
    echo ""

    echo -e "${YELLOW}[3/6]${NC} Stopping Keycloak..."
    if [ "$(container_state KeyCloak_IDP)" = "running" ]; then
        docker stop KeyCloak_IDP >/dev/null
        echo "  KeyCloak_IDP stopped."
    else
        echo "  KeyCloak_IDP is not running."
    fi
    echo ""

    echo -e "${YELLOW}[4/6]${NC} Stopping Gateway Engine..."
    compose_cmd "$GW_COMPOSE" down
    echo ""

    echo -e "${YELLOW}[5/6]${NC} Stopping Backend Services..."
    for f in "${SVC_COMPOSE[@]}"; do
        compose_cmd "$f" down
    done
    echo ""

    echo -e "${YELLOW}[6/6]${NC} Stopping Database..."
    compose_cmd "$DB_COMPOSE" down
    release_network
    echo ""

    echo -e "${GREEN}All services stopped.${NC}"
}

# ── Status ──

show_status() {
    echo ""
    echo -e "${CYAN}Container Status:${NC}"
    echo "─────────────────────────────────────────────────"

    local containers=("BEnd_DB_Svcs" "BEnd_API_Svcs" "BEnd_CmdLine_Svcs" "BEnd_Msg_Svcs" "BEnd_File_Svcs" "BEnd_AWS_Svcs" "CC_Gateway_LB" "KeyCloak_IDP" "cc_mcp_store_db")
    local all_up=true

    for c in "${containers[@]}"; do
        local state health
        state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null || echo "not found")
        health=$(docker inspect --format='{{if .State.Health}}{{.State.Health.Status}}{{end}}' "$c" 2>/dev/null || true)
        if [ "$state" = "running" ] && { [ "$health" = "healthy" ] || [ -z "$health" ]; }; then
            printf "  ${GREEN}●${NC} %-25s %s (%s)\n" "$c" "$state" "${health:-no healthcheck}"
        elif [ "$state" = "running" ]; then
            printf "  ${YELLOW}●${NC} %-25s %s (%s)\n" "$c" "$state" "$health"
        else
            printf "  ${RED}●${NC} %-25s %s\n" "$c" "$state"
            all_up=false
        fi
    done

    # Gateway replicas
    local replicas
    replicas=$(docker ps --filter "name=cc-gateway-cc-gateway-engine" --format '{{.Names}}' 2>/dev/null | wc -l)
    echo -e "  ${CYAN}↳${NC} Gateway Engine replicas: $replicas"

    echo "─────────────────────────────────────────────────"

    # Dashboard
    "$APP_DIR/start-dashboard.sh" status
    echo ""
}

# ── Main ──

case "${1:-start}" in
    start)
        start_all
        ;;
    stop)
        stop_all
        ;;
    restart)
        stop_all
        echo ""
        start_all
        ;;
    status)
        show_status
        ;;
    *)
        echo "Usage: $0 [start|stop|restart|status]"
        echo ""
        echo "  start    Start all services (DB → backends → gateway → dashboard)"
        echo "  stop     Stop all services (dashboard → gateway → backends → DB)"
        echo "  restart  Stop then start all services"
        echo "  status   Show status of all containers and dashboard"
        exit 1
        ;;
esac
