#!/bin/bash
# Starts the GCOM stack in Docker and opens a tmux pane attached to each service.
#   sitl:  `docker compose --profile sitl up` (SITL + mavproxy run in containers)
#   drone: mavproxy runs on the host (auto-detects the USB radio), the rest in Docker.
#          Docker Desktop on macOS can't pass USB serial devices into containers.

SESSION_NAME="gcom"
REPO_ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &> /dev/null && pwd)
ARCH=$(uname -m)
OS_NAME=$(uname -s)
RUN_TARGET=""

usage() {
    echo "Usage: $0"
}

parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            -h|--help)
                usage
                exit 0
                ;;
            *)
                echo "Unknown option: $1"
                usage
                exit 1
                ;;
        esac
    done
}

prompt_inputs() {
    local mediamtx_url
    read -r -p "MediaMTX URL (blank for http://localhost:8889): " mediamtx_url
    if [ -n "$mediamtx_url" ]; then
        export VITE_MEDIAMTX_URL="$mediamtx_url"
    fi

    while true; do
        read -r -p "Run via drone or SITL? [drone/sitl]: " RUN_TARGET
        RUN_TARGET=$(echo "$RUN_TARGET" | tr '[:upper:]' '[:lower:]')
        case "$RUN_TARGET" in
            drone|d)
                RUN_TARGET="drone"
                return
                ;;
            sitl|s)
                RUN_TARGET="sitl"
                return
                ;;
            *)
                echo "Please enter 'drone' or 'sitl'."
                ;;
        esac
    done
}

select_sitl_image() {
    if [[ "$ARCH" == "aarch64" || "$ARCH" == "arm64" ]]; then
        export UASITL_IMAGE="ubcuas/uasitl:copter-arm-4.5.5"
        echo "ARM architecture detected. Using ARM image."
    else
        export UASITL_IMAGE="ubcuas/uasitl:copter-4.5.5"
        echo "non-ARM architecture detected. Using standard image."
    fi
}

# Host mavproxy for drone mode. Uses the mission-planner venv if present, else PATH.
host_mavproxy_command() {
    local venv="$REPO_ROOT/projects/mission-planner/.venv"
    local activate="$venv/bin/activate"
    case "$OS_NAME" in
        CYGWIN*|MINGW*|MSYS*) activate="$venv/Scripts/activate" ;;
    esac

    local prefix=""
    [ -f "$activate" ] && prefix="source '$activate' && "

    # No --master: mavproxy searches for the serial radio itself.
    # 14550 is udpin so the mission-planner container can reach it via host.docker.internal.
    local args="--out=udpin:0.0.0.0:14550 --out=udp:127.0.0.1:14551 --baudrate 115200"
    echo "${prefix}if command -v mavproxy.py >/dev/null; then mavproxy.py $args; elif command -v mavproxy >/dev/null; then mavproxy $args; else echo 'ERROR: MAVProxy not found. Install it (e.g. pip install MAVProxy in projects/mission-planner/.venv).'; fi"
}

setup_tmux() {
    if tmux has-session -t "$SESSION_NAME" 2>/dev/null; then
        echo "Session '$SESSION_NAME' already exists. Attaching..."
        tmux attach-session -t "$SESSION_NAME"
        exit 0
    fi

    tmux new-session -d -s "$SESSION_NAME" -c "$REPO_ROOT"
    tmux split-window -t "$SESSION_NAME:0" -v -c "$REPO_ROOT"
    tmux split-window -t "$SESSION_NAME:0" -h -c "$REPO_ROOT"
    tmux select-pane -t "$SESSION_NAME:0.0"
    tmux split-window -t "$SESSION_NAME:0" -h -c "$REPO_ROOT"
    tmux select-layout -t "$SESSION_NAME:0" tiled
}

start_compose() {
    cd "$REPO_ROOT" || exit 1
    local profile_args=()
    if [ "$RUN_TARGET" = "sitl" ]; then
        select_sitl_image
        profile_args=(--profile sitl)
    else
        # mission-planner reaches host mavproxy instead of the (absent) mavproxy container.
        export MAVLINK_CONNECTION_STRING="udpout:host.docker.internal:14550"
    fi

    echo "Starting containers..."
    if ! docker compose "${profile_args[@]}" up -d --build; then
        echo "ERROR: docker compose up failed."
        tmux kill-session -t "$SESSION_NAME" 2>/dev/null
        exit 1
    fi
}

attach_pane() {
    local pane=$1
    local service=$2
    # `docker compose attach` needs Compose >= 2.24, so attach by container ID.
    # Ctrl+C stops the service; `docker compose restart <service>` then re-run this to reattach.
    tmux send-keys -t "$SESSION_NAME:0.$pane" "docker attach \$(docker compose ps -q $service)" C-m
}

start_all() {
    parse_args "$@"
    prompt_inputs
    setup_tmux

    if [ "$RUN_TARGET" = "drone" ]; then
        # Start host mavproxy first so 14550 is listening before mission-planner connects.
        tmux send-keys -t "$SESSION_NAME:0.0" "echo 'Starting host MAVProxy'; $(host_mavproxy_command)" C-m
        sleep 3
    fi

    start_compose

    if [ "$RUN_TARGET" = "sitl" ]; then
        attach_pane 0 mavproxy
    fi
    attach_pane 1 mission-planner
    attach_pane 2 web-backend
    attach_pane 3 web-frontend

    tmux attach-session -t "$SESSION_NAME"
}

start_all "$@"
