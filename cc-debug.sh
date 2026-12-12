#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════
# CloudConnector PoC — Standalone Debug & Log Collector
# ═══════════════════════════════════════════════════════════════════
# Drop this on any VM to diagnose CC backend container issues.
# No dependencies on the dashboard project — just needs Docker.
#
# Usage:
#   ./cc-debug.sh              Full diagnostic report
#   ./cc-debug.sh status       Quick container status
#   ./cc-debug.sh logs [N]     Last N lines of logs (default: 100)
#   ./cc-debug.sh health       Health check details
#   ./cc-debug.sh network      Network & port tests
#   ./cc-debug.sh inspect NAME Deep inspect one container
#   ./cc-debug.sh save         Save full report to file
# ═══════════════════════════════════════════════════════════════════

set -uo pipefail

# ── Known CC Containers ──
CC_CONTAINERS=(
    "BEnd_DB_Svcs"
    "BEnd_API_Svcs"
    "BEnd_CmdLine_Svcs"
    "BEnd_Msg_Svcs"
    "BEnd_File_Svcs"
    "CC_Gateway_LB"
)

# Expected ports (host-mapped)
declare -A CC_PORTS=(
    ["BEnd_DB_Svcs"]=3308
    ["BEnd_API_Svcs"]=8393
    ["BEnd_CmdLine_Svcs"]=8083
    ["BEnd_Msg_Svcs"]=8085
    ["BEnd_File_Svcs"]=8087
    ["CC_Gateway_LB"]=9090
)

# Expected health endpoint paths (null = TCP-only check)
declare -A CC_HEALTH_PATHS=(
    ["BEnd_DB_Svcs"]=""
    ["BEnd_API_Svcs"]="/health"
    ["BEnd_CmdLine_Svcs"]="/health"
    ["BEnd_Msg_Svcs"]="/health"
    ["BEnd_File_Svcs"]="/health"
    ["CC_Gateway_LB"]="/health"
)

CC_NETWORK="cc-services-net"
DASHBOARD_PORT=5090

# ── Colors ──
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[0;33m'
CYAN='\033[0;36m'
BOLD='\033[1m'
DIM='\033[2m'
NC='\033[0m'

# ── Detect Machine IP ──
detect_ip() {
    # Try to get the primary non-loopback IP
    local ip
    ip=$(hostname -I 2>/dev/null | awk '{print $1}')
    [ -z "$ip" ] && ip="127.0.0.1"
    echo "$ip"
}
MACHINE_IP=$(detect_ip)

# ── Helpers ──

header() {
    echo ""
    echo -e "${CYAN}${BOLD}═══════════════════════════════════════════════════════════════${NC}"
    echo -e "${CYAN}${BOLD}  $1${NC}"
    echo -e "${CYAN}${BOLD}═══════════════════════════════════════════════════════════════${NC}"
}

section() {
    echo ""
    echo -e "${YELLOW}── $1 ──${NC}"
}

# ── Pre-flight: Is Docker available? ──

preflight() {
    if ! command -v docker &>/dev/null; then
        echo -e "${RED}ERROR: docker command not found. Install Docker first.${NC}"
        exit 1
    fi
    if ! docker info &>/dev/null; then
        echo -e "${RED}ERROR: Cannot connect to Docker daemon.${NC}"
        echo "  Check if Docker is running:  systemctl status docker"
        echo "  Check permissions:           groups \$USER | grep docker"
        echo "  Try with sudo:               sudo $0 $*"
        exit 1
    fi
}

# ── Discover gateway replicas ──

discover_gw_replicas() {
    docker ps -a --filter "name=cc-gateway-cc-gateway-engine" --format '{{.Names}}' 2>/dev/null
}

# ═══════════════════════════════════════════════════════════════════
# STATUS — Quick container overview
# ═══════════════════════════════════════════════════════════════════

check_status() {
    header "Container Status"
    echo -e "  ${DIM}Machine IP: ${MACHINE_IP}${NC}"
    echo -e "  ${DIM}Timestamp:  $(date '+%Y-%m-%d %H:%M:%S')${NC}"
    echo ""

    local down_count=0
    local total=0

    printf "  ${BOLD}%-28s %-12s %-12s %-8s %-6s${NC}\n" "CONTAINER" "STATE" "HEALTH" "EXIT" "OOM"
    echo "  ────────────────────────────────────────────────────────────────"

    for c in "${CC_CONTAINERS[@]}"; do
        total=$((total + 1))
        local exists
        exists=$(docker ps -a --filter "name=^${c}$" --format '{{.Names}}' 2>/dev/null)

        if [ -z "$exists" ]; then
            printf "  ${RED}✗${NC} %-27s ${RED}%-12s${NC} %-12s %-8s %-6s\n" "$c" "NOT FOUND" "—" "—" "—"
            down_count=$((down_count + 1))
            continue
        fi

        local state health exit_code oom
        state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null || echo "unknown")
        health=$(docker inspect --format='{{.State.Health.Status}}' "$c" 2>/dev/null || echo "—")
        exit_code=$(docker inspect --format='{{.State.ExitCode}}' "$c" 2>/dev/null || echo "—")
        oom=$(docker inspect --format='{{.State.OOMKilled}}' "$c" 2>/dev/null || echo "—")

        local color="$RED" icon="✗"
        if [ "$state" = "running" ] && [ "$health" = "healthy" ]; then
            color="$GREEN"; icon="●"
        elif [ "$state" = "running" ]; then
            color="$YELLOW"; icon="◐"
        else
            down_count=$((down_count + 1))
        fi

        printf "  ${color}${icon}${NC} %-27s %-12s %-12s %-8s %-6s\n" "$c" "$state" "$health" "$exit_code" "$oom"
    done

    # Gateway replicas
    local replicas
    replicas=$(discover_gw_replicas)
    if [ -n "$replicas" ]; then
        while IFS= read -r c; do
            [ -z "$c" ] && continue
            total=$((total + 1))
            local state health exit_code oom
            state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null || echo "unknown")
            health=$(docker inspect --format='{{.State.Health.Status}}' "$c" 2>/dev/null || echo "—")
            exit_code=$(docker inspect --format='{{.State.ExitCode}}' "$c" 2>/dev/null || echo "—")
            oom=$(docker inspect --format='{{.State.OOMKilled}}' "$c" 2>/dev/null || echo "—")

            local color="$RED" icon="✗"
            if [ "$state" = "running" ] && [ "$health" = "healthy" ]; then
                color="$GREEN"; icon="●"
            elif [ "$state" = "running" ]; then
                color="$YELLOW"; icon="◐"
            else
                down_count=$((down_count + 1))
            fi
            printf "  ${color}${icon}${NC} %-27s %-12s %-12s %-8s %-6s\n" "$c" "$state" "$health" "$exit_code" "$oom"
        done <<< "$replicas"
    fi

    echo ""
    if [ "$down_count" -gt 0 ]; then
        echo -e "  ${RED}${BOLD}⚠  $down_count / $total containers are DOWN or MISSING${NC}"
    else
        echo -e "  ${GREEN}${BOLD}✓  All $total containers running and healthy${NC}"
    fi
}

# ═══════════════════════════════════════════════════════════════════
# LOGS — Collect container logs with failure context
# ═══════════════════════════════════════════════════════════════════

collect_logs() {
    local lines="${1:-100}"
    header "Container Logs (last $lines lines each)"

    for c in "${CC_CONTAINERS[@]}"; do
        local exists
        exists=$(docker ps -a --filter "name=^${c}$" --format '{{.Names}}' 2>/dev/null)

        section "$c"

        if [ -z "$exists" ]; then
            echo -e "  ${RED}Container does not exist — never created or was removed${NC}"
            echo -e "  ${DIM}Check: Was the compose file run? Is the image built?${NC}"
            continue
        fi

        local state
        state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null)
        echo -e "  ${DIM}State: $state${NC}"

        # If not running, show failure details
        if [ "$state" != "running" ]; then
            local exit_code error finished_at started_at oom restarts
            exit_code=$(docker inspect --format='{{.State.ExitCode}}' "$c" 2>/dev/null)
            error=$(docker inspect --format='{{.State.Error}}' "$c" 2>/dev/null)
            finished_at=$(docker inspect --format='{{.State.FinishedAt}}' "$c" 2>/dev/null)
            started_at=$(docker inspect --format='{{.State.StartedAt}}' "$c" 2>/dev/null)
            oom=$(docker inspect --format='{{.State.OOMKilled}}' "$c" 2>/dev/null)
            restarts=$(docker inspect --format='{{.RestartCount}}' "$c" 2>/dev/null)

            echo ""
            echo -e "  ${RED}╔══ FAILURE INFO ══════════════════════════════════════${NC}"
            echo -e "  ${RED}║${NC} Exit code:   $exit_code"
            [ "$oom" = "true" ] && echo -e "  ${RED}║ OOM KILLED:  YES — Container ran out of memory${NC}"
            [ -n "$error" ] && echo -e "  ${RED}║${NC} Error:       $error"
            echo -e "  ${RED}║${NC} Started:     $started_at"
            echo -e "  ${RED}║${NC} Stopped:     $finished_at"
            echo -e "  ${RED}║${NC} Restarts:    $restarts"
            echo -e "  ${RED}╚══════════════════════════════════════════════════════${NC}"

            # Common exit code diagnosis
            case "$exit_code" in
                0)   echo -e "  ${DIM}Exit 0 = Clean shutdown (stopped manually or by compose down)${NC}" ;;
                1)   echo -e "  ${YELLOW}Exit 1 = Application error — check logs below${NC}" ;;
                2)   echo -e "  ${YELLOW}Exit 2 = Misuse of shell command or missing dependency${NC}" ;;
                126) echo -e "  ${YELLOW}Exit 126 = Permission denied (check file permissions in image)${NC}" ;;
                127) echo -e "  ${YELLOW}Exit 127 = Command not found (check CMD/ENTRYPOINT in Dockerfile)${NC}" ;;
                137) echo -e "  ${RED}Exit 137 = SIGKILL (OOM kill or docker kill)${NC}" ;;
                139) echo -e "  ${RED}Exit 139 = Segfault (SIGSEGV)${NC}" ;;
                143) echo -e "  ${DIM}Exit 143 = SIGTERM (graceful shutdown requested)${NC}" ;;
                *)   echo -e "  ${YELLOW}Exit $exit_code = Check application-specific error codes${NC}" ;;
            esac
            echo ""
        fi

        echo -e "  ${DIM}--- Logs ---${NC}"
        docker logs --tail "$lines" --timestamps "$c" 2>&1 | sed 's/^/  /'
    done

    # Gateway replicas
    local replicas
    replicas=$(discover_gw_replicas)
    if [ -n "$replicas" ]; then
        while IFS= read -r c; do
            [ -z "$c" ] && continue
            local state
            state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null)
            section "$c  [$state]"
            if [ "$state" != "running" ]; then
                local exit_code error
                exit_code=$(docker inspect --format='{{.State.ExitCode}}' "$c" 2>/dev/null)
                error=$(docker inspect --format='{{.State.Error}}' "$c" 2>/dev/null)
                echo -e "  ${RED}Exit code: $exit_code${NC}"
                [ -n "$error" ] && echo -e "  ${RED}Error: $error${NC}"
            fi
            docker logs --tail "$lines" --timestamps "$c" 2>&1 | sed 's/^/  /'
        done <<< "$replicas"
    fi
}

# ═══════════════════════════════════════════════════════════════════
# HEALTH — Health check details
# ═══════════════════════════════════════════════════════════════════

check_health() {
    header "Health Check Details"

    for c in "${CC_CONTAINERS[@]}"; do
        local exists
        exists=$(docker ps -a --filter "name=^${c}$" --format '{{.Names}}' 2>/dev/null)

        section "$c"

        if [ -z "$exists" ]; then
            echo -e "  ${RED}Container does not exist${NC}"
            continue
        fi

        local state health
        state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null)
        health=$(docker inspect --format='{{.State.Health.Status}}' "$c" 2>/dev/null || echo "no healthcheck")

        echo -e "  State:   $state"
        echo -e "  Health:  $health"

        # Show healthcheck config
        local hc_test
        hc_test=$(docker inspect --format='{{range .Config.Healthcheck.Test}}{{.}} {{end}}' "$c" 2>/dev/null)
        if [ -n "$hc_test" ]; then
            echo -e "  ${DIM}Healthcheck cmd: $hc_test${NC}"
        else
            echo -e "  ${YELLOW}No healthcheck configured${NC}"
        fi

        # Last health check results
        local hc_count
        hc_count=$(docker inspect --format='{{len .State.Health.Log}}' "$c" 2>/dev/null || echo "0")
        if [ "$hc_count" != "0" ] && [ "$hc_count" != "<no value>" ]; then
            echo -e "  ${DIM}Last health check outputs:${NC}"
            # Show last 3 entries
            docker inspect --format='{{range $i, $e := .State.Health.Log}}[{{$e.Start}}] exit={{$e.ExitCode}} {{$e.Output}}
{{end}}' "$c" 2>/dev/null | tail -6 | while IFS= read -r line; do
                [ -z "$line" ] && continue
                if echo "$line" | grep -q "exit=0"; then
                    echo -e "    ${GREEN}$line${NC}"
                else
                    echo -e "    ${RED}$line${NC}"
                fi
            done
        fi

        # Restart count
        local restarts
        restarts=$(docker inspect --format='{{.RestartCount}}' "$c" 2>/dev/null || echo "0")
        [ "$restarts" != "0" ] && echo -e "  ${YELLOW}Restart count: $restarts${NC}"
    done
}

# ═══════════════════════════════════════════════════════════════════
# NETWORK — Network info and port connectivity
# ═══════════════════════════════════════════════════════════════════

check_network() {
    header "Network & Port Bindings"

    section "Docker Network: $CC_NETWORK"
    if docker network inspect "$CC_NETWORK" &>/dev/null; then
        echo -e "  ${GREEN}✓${NC} Network exists"
        docker network inspect "$CC_NETWORK" --format='{{range .Containers}}  {{.Name}}  →  {{.IPv4Address}}
{{end}}' 2>/dev/null
    else
        echo -e "  ${RED}✗ Network '$CC_NETWORK' not found!${NC}"
        echo -e "  ${DIM}The DB compose file creates this network. Run DB compose first.${NC}"
        echo ""
        echo -e "  ${DIM}Available networks:${NC}"
        docker network ls --format '    {{.Name}}  ({{.Driver}})' 2>/dev/null
    fi

    section "All CC Container Port Bindings"
    printf "  ${BOLD}%-28s %-12s %-40s${NC}\n" "CONTAINER" "STATE" "PORTS"
    echo "  ────────────────────────────────────────────────────────────────"

    for c in "${CC_CONTAINERS[@]}"; do
        local exists
        exists=$(docker ps -a --filter "name=^${c}$" --format '{{.Names}}' 2>/dev/null)
        if [ -z "$exists" ]; then
            printf "  ${RED}✗${NC} %-27s ${RED}NOT FOUND${NC}\n" "$c"
            continue
        fi
        local state ports
        state=$(docker inspect --format='{{.State.Status}}' "$c" 2>/dev/null)
        ports=$(docker inspect --format='{{range $p,$b := .NetworkSettings.Ports}}{{$p}}→{{range $b}}{{.HostPort}}{{end}} {{end}}' "$c" 2>/dev/null)
        local color="$GREEN"
        [ "$state" != "running" ] && color="$RED"
        printf "  ${color}%-28s${NC} %-12s %s\n" "$c" "$state" "$ports"
    done

    section "Port Connectivity Test (host → $MACHINE_IP)"
    for c in "${CC_CONTAINERS[@]}"; do
        local port="${CC_PORTS[$c]}"
        local label="$c :$port"
        if timeout 2 bash -c "echo >/dev/tcp/$MACHINE_IP/$port" 2>/dev/null; then
            printf "  ${GREEN}●${NC} %-40s ${GREEN}OPEN${NC}\n" "$label"
        else
            printf "  ${RED}✗${NC} %-40s ${RED}CLOSED${NC}\n" "$label"
        fi
    done

    # Dashboard port
    if timeout 2 bash -c "echo >/dev/tcp/$MACHINE_IP/$DASHBOARD_PORT" 2>/dev/null; then
        printf "  ${GREEN}●${NC} %-40s ${GREEN}OPEN${NC}\n" "Dashboard :$DASHBOARD_PORT"
    else
        printf "  ${RED}✗${NC} %-40s ${RED}CLOSED${NC}\n" "Dashboard :$DASHBOARD_PORT"
    fi

    section "HTTP Health Endpoints"
    for c in "${CC_CONTAINERS[@]}"; do
        local port="${CC_PORTS[$c]}"
        local path="${CC_HEALTH_PATHS[$c]}"
        [ -z "$path" ] && continue
        local url="http://$MACHINE_IP:$port$path"
        local http_code body
        http_code=$(curl -s -o /dev/null -w "%{http_code}" --connect-timeout 3 "$url" 2>/dev/null || echo "000")
        if [ "$http_code" = "200" ]; then
            body=$(curl -s --connect-timeout 3 "$url" 2>/dev/null | head -c 100)
            printf "  ${GREEN}●${NC} %-28s %s → %s  ${DIM}%s${NC}\n" "$c" "$url" "$http_code" "$body"
        elif [ "$http_code" = "000" ]; then
            printf "  ${RED}✗${NC} %-28s %s → ${RED}CONNECTION REFUSED${NC}\n" "$c" "$url"
        else
            printf "  ${YELLOW}!${NC} %-28s %s → ${YELLOW}HTTP $http_code${NC}\n" "$c" "$url"
        fi
    done
}

# ═══════════════════════════════════════════════════════════════════
# INSPECT — Deep dive into one container
# ═══════════════════════════════════════════════════════════════════

deep_inspect() {
    local container="$1"
    header "Deep Inspect: $container"

    local exists
    exists=$(docker ps -a --filter "name=^${container}$" --format '{{.Names}}' 2>/dev/null)
    # Also try partial match
    [ -z "$exists" ] && exists=$(docker ps -a --filter "name=${container}" --format '{{.Names}}' 2>/dev/null | head -1)

    if [ -z "$exists" ]; then
        echo -e "  ${RED}Container '$container' not found${NC}"
        echo ""
        echo "  Known CC containers:"
        for c in "${CC_CONTAINERS[@]}"; do
            echo "    - $c"
        done
        echo ""
        echo "  All containers on this host:"
        docker ps -a --format '    {{.Names}}  ({{.State}})' 2>/dev/null
        return 1
    fi
    container="$exists"

    section "State & Lifecycle"
    docker inspect --format='  Status:      {{.State.Status}}
  Health:      {{.State.Health.Status}}
  PID:         {{.State.Pid}}
  Exit Code:   {{.State.ExitCode}}
  Error:       {{.State.Error}}
  OOM Killed:  {{.State.OOMKilled}}
  Started:     {{.State.StartedAt}}
  Finished:    {{.State.FinishedAt}}
  Restarts:    {{.RestartCount}}' "$container" 2>/dev/null

    section "Image & Entrypoint"
    docker inspect --format='  Image:       {{.Config.Image}}
  Hostname:    {{.Config.Hostname}}
  Entrypoint:  {{.Config.Entrypoint}}
  Cmd:         {{.Config.Cmd}}
  WorkDir:     {{.Config.WorkingDir}}' "$container" 2>/dev/null

    section "Environment (secrets filtered)"
    docker inspect --format='{{range .Config.Env}}{{println .}}{{end}}' "$container" 2>/dev/null \
        | grep -iv 'password\|secret\|token\|key' \
        | sed 's/^/  /' || echo "  (none)"

    section "Mounts"
    docker inspect --format='{{range .Mounts}}  {{.Type}}: {{.Source}} → {{.Destination}} ({{.Mode}})
{{end}}' "$container" 2>/dev/null || echo "  (none)"

    section "Network"
    docker inspect --format='{{range $k,$v := .NetworkSettings.Networks}}  Network: {{$k}}
    IP:      {{$v.IPAddress}}
    Gateway: {{$v.Gateway}}
{{end}}' "$container" 2>/dev/null

    section "Port Mappings"
    docker inspect --format='{{range $p,$b := .NetworkSettings.Ports}}  {{$p}} → {{range $b}}{{.HostIp}}:{{.HostPort}} {{end}}
{{end}}' "$container" 2>/dev/null || echo "  (none)"

    section "Resource Usage"
    local state
    state=$(docker inspect --format='{{.State.Status}}' "$container" 2>/dev/null)
    if [ "$state" = "running" ]; then
        docker stats --no-stream --format "  CPU: {{.CPUPerc}}   MEM: {{.MemUsage}}   NET I/O: {{.NetIO}}   BLOCK I/O: {{.BlockIO}}" "$container" 2>/dev/null
    else
        echo -e "  ${DIM}(container not running — no stats available)${NC}"
    fi

    section "Logs (last 80 lines)"
    docker logs --tail 80 --timestamps "$container" 2>&1 | sed 's/^/  /'
}

# ═══════════════════════════════════════════════════════════════════
# DOCKER DAEMON — Basic daemon check
# ═══════════════════════════════════════════════════════════════════

check_daemon() {
    section "Docker Daemon"
    local version running stopped paused images
    version=$(docker version --format '{{.Server.Version}}' 2>/dev/null || echo "N/A")
    running=$(docker info --format '{{.ContainersRunning}}' 2>/dev/null || echo "?")
    stopped=$(docker info --format '{{.ContainersStopped}}' 2>/dev/null || echo "?")
    paused=$(docker info --format '{{.ContainersPaused}}' 2>/dev/null || echo "?")
    images=$(docker info --format '{{.Images}}' 2>/dev/null || echo "?")
    echo -e "  Docker version: $version"
    echo -e "  Containers — Running: $running  Stopped: $stopped  Paused: $paused"
    echo -e "  Images: $images"

    section "Docker Images (CC-related)"
    docker images --format '  {{.Repository}}:{{.Tag}}  {{.Size}}  (created {{.CreatedSince}})' 2>/dev/null \
        | grep -i -E 'bend|gateway|cc[-_]|cloud|mariadb|nginx|flask' \
        || echo -e "  ${YELLOW}No CC-related images found — images may need to be built${NC}"

    section "Disk Space"
    echo -e "  ${DIM}Docker disk usage:${NC}"
    docker system df 2>/dev/null | sed 's/^/  /'
}

# ═══════════════════════════════════════════════════════════════════
# FULL REPORT
# ═══════════════════════════════════════════════════════════════════

full_report() {
    header "CloudConnector PoC — Debug Report"
    echo -e "  ${DIM}Timestamp:  $(date '+%Y-%m-%d %H:%M:%S %Z')${NC}"
    echo -e "  ${DIM}Hostname:   $(hostname)${NC}"
    echo -e "  ${DIM}Machine IP: $MACHINE_IP${NC}"
    echo -e "  ${DIM}User:       $(whoami)${NC}"
    echo -e "  ${DIM}Docker grp: $(groups 2>/dev/null | grep -o docker || echo 'NOT in docker group')${NC}"

    check_daemon
    check_status
    check_health
    check_network
    collect_logs 30
}

# ═══════════════════════════════════════════════════════════════════
# SAVE — Write report to file (ANSI stripped)
# ═══════════════════════════════════════════════════════════════════

save_report() {
    local outdir="./cc-debug-reports"
    mkdir -p "$outdir"
    local outfile="$outdir/cc-debug-$(hostname)-$(date '+%Y%m%d_%H%M%S').log"

    # Run full report, strip ANSI codes for file
    full_report 2>&1 | sed 's/\x1b\[[0-9;]*m//g' > "$outfile"

    echo ""
    echo -e "${GREEN}${BOLD}Report saved to: $outfile${NC}"
    echo -e "${DIM}$(wc -l < "$outfile") lines, $(du -h "$outfile" | cut -f1)${NC}"
    echo ""
    echo -e "${DIM}You can share this file for remote debugging.${NC}"
}

# ═══════════════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════════════

preflight

case "${1:-}" in
    ""|full)
        full_report
        ;;
    status|-s)
        check_status
        ;;
    logs|-l)
        collect_logs "${2:-100}"
        ;;
    health|-h)
        check_health
        ;;
    network|net|-n)
        check_network
        ;;
    inspect|-i)
        if [ -z "${2:-}" ]; then
            echo -e "${RED}Usage: $0 inspect <container_name>${NC}"
            echo ""
            echo "Known CC containers:"
            for c in "${CC_CONTAINERS[@]}"; do
                echo "  - $c"
            done
            echo ""
            echo "All containers on this host:"
            docker ps -a --format '  {{.Names}}  ({{.State}})' 2>/dev/null
            exit 1
        fi
        deep_inspect "$2"
        ;;
    save)
        save_report
        ;;
    help|--help|-?)
        echo -e "${BOLD}CloudConnector PoC — Standalone Debug & Log Collector${NC}"
        echo ""
        echo "Usage: $0 [command]"
        echo ""
        echo "Commands:"
        echo "  (no args)        Full diagnostic report (status + health + network + logs)"
        echo "  status   | -s    Quick container status table"
        echo "  logs [N] | -l    Last N lines of logs per container (default: 100)"
        echo "  health   | -h    Health check details and failure outputs"
        echo "  network  | -n    Network topology, port bindings, and connectivity test"
        echo "  inspect  | -i    Deep inspect of one container (state, env, mounts, logs)"
        echo "  save             Full report → cc-debug-reports/<hostname>_<timestamp>.log"
        echo ""
        echo "Examples:"
        echo "  $0                           # Full diagnostic to terminal"
        echo "  $0 status                    # Quick 'is it up?' check"
        echo "  $0 logs 200                  # More log history"
        echo "  $0 inspect BEnd_DB_Svcs      # Deep dive on one container"
        echo "  $0 save                      # Save for sharing / ticket attachment"
        echo ""
        echo "Known CC Containers:"
        for c in "${CC_CONTAINERS[@]}"; do
            echo "  - $c  (:${CC_PORTS[$c]})"
        done
        exit 0
        ;;
    *)
        echo -e "${RED}Unknown command: $1${NC}"
        echo "Run '$0 help' for usage."
        exit 1
        ;;
esac
