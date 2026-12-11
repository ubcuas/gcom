# GCOM

## Overview

Welcome to the monorepo for the UAS Ground Communications project.
It houses the channel of communication between the drone and the web-app for waypoints, drone-actions and status updates.

It contains 4 main sub-projects:

1. **web-frontend** provides the user interface for operators
2. **web-backend** acts as the central server coordinating data flow and business logic
3. **mission-planner** handles low-level drone communication and flight operations
4. **integration-testing** provides integration testing for the connection between `mission-planner` and `web-backend`

Data flows from the drone through mission-planner → web-backend → web-frontend, with real-time updates pushed via WebSockets for live telemetry and status information.

The connection works like this:

- `mission-planner` interacts directly with the drone, and exposes a mavlink connection for interactions with the `web-backend`.
- The `web-backend` exposes a REST API for the `web-frontend` to communicate with.

## Getting Started

**Prerequisites:** [Docker Desktop](https://docs.docker.com/desktop/), `tmux`, and, for the real drone only, [MAVProxy](https://ardupilot.org/mavproxy/docs/getting_started/download_and_installation.html) on your machine (in `projects/mission-planner/.venv` or on your `PATH`).

### `start-all.sh` (recommended)

```bash
./start-all.sh
```

The script asks for a MediaMTX URL (leave blank to use the default) and whether you're running the drone or SITL. It then starts the stack with Docker Compose and opens a tmux session with one pane per service, each attached to that service's container with `docker attach`:

- **Ctrl+C** in a pane stops that container. Run `docker compose restart <service>`, then `docker attach $(docker compose ps -q <service>)` to reattach.
- **Earlier output:** attach only shows new lines, so use `docker compose logs <service>`.
- **Code changes:** `web-frontend` reloads automatically. For `web-backend` and `mission-planner`, run `docker compose restart <service>`. Dependency changes need `docker compose up -d --build`.

### SITL vs drone

| | SITL | Real drone |
| --- | --- | --- |
| Compose command | `docker compose --profile sitl up` | `docker compose up` |
| SITL | `sitl` container | – |
| MAVProxy | `mavproxy` container, connected to `tcp:sitl:5760` | Runs on your machine in the first tmux pane. It finds the USB radio itself (no `--master`). |
| mission-planner connects to | `udpout:mavproxy:14550` | `udpout:host.docker.internal:14550` (`start-all.sh` sets `MAVLINK_CONNECTION_STRING` for you) |

- **Why MAVProxy runs outside Docker for the drone:** Docker Desktop on macOS can't pass USB serial devices into containers.
- **mission-planner shows "unhealthy" in drone mode** until the radio links to the drone, because it waits for a heartbeat before it starts serving.

To connect desktop Mission Planner for visualization, use UDP port `14551`. Connection details for the drone and SITL are in the [mission-planner README](projects/mission-planner/README.md#mavproxy).

### Running services individually

To run a project outside Docker, see its setup section:

- [web-frontend: Development Setup](projects/web-frontend/README.md#development-setup)
- [web-backend: Getting Started](projects/web-backend/README.md#getting-started)
- [mission-planner: Getting Started](projects/mission-planner/README.md#getting-started), which covers [SITL](projects/mission-planner/README.md#sitl) and [MAVProxy](projects/mission-planner/README.md#mavproxy)
- [integration-tests](projects/integration-tests/README.md), which CI runs against `docker compose --profile sitl up`
- [MediaMTX / video streaming](docker/README.md)

## Projects Overview

Learn more about each project from their individual readmes:

- **[web-frontend](projects/web-frontend/README.md)** - User interface for operators
- **[web-backend](projects/web-backend/README.md)** - Central server coordinating data flow and business logic
- **[mission-planner](projects/mission-planner/README.md)** - Low-level drone communication and flight operations

## WebRTC Video Streaming in browser

The `mediamtx` service in `docker-compose.yml` takes in the camera streams and serves them to the web frontend over WebRTC. See the [MediaMTX README](docker/README.md) for starting it, test streams, and the settings the camera streams need.
