#!/usr/bin/env bash
# Prints the timestamp (in seconds) of every video frame in a MediaMTX stream, one per line.
#
# Usage (from anywhere in the repo, with MediaMTX running):
#   docker/stream-fps.sh              # the realsense stream
#   docker/stream-fps.sh <stream>     # any path in docker/mediamtx.yml, e.g. test
# Press Ctrl+C to stop.
#
# The frame rate is 1 / (gap between two timestamps), or the number of timestamps
# within one second.
#
# Only needs Docker: ffprobe runs in a container that shares MediaMTX's network.
# The timestamps are the ones the source puts on the frames, so they show the rate the
# source sends, not how fast this machine reads it. For a Jetson stream that is the
# rate coming out of its streaming pipeline, which can be lower than the camera's own
# rate if frames are dropped before encoding (compare with `ros2 topic hz` on the Jetson).

STREAM="${1:-realsense}"
cd "$(dirname "$0")/.." || exit 1

MEDIAMTX=$(docker compose ps -q mediamtx 2>/dev/null)
if [ -z "$MEDIAMTX" ]; then
    echo "MediaMTX isn't running. Start it with: docker compose up -d mediamtx"
    exit 1
fi

# Always remove the container when this script ends, however it ends; a leftover one
# would keep pulling the stream from the Jetson
CONTAINER="stream-fps-$$"
trap 'docker rm -f "$CONTAINER" >/dev/null 2>&1' EXIT
trap 'exit 130' INT TERM HUP

echo "Frame timestamps for '$STREAM' in seconds (Ctrl+C to stop):"
docker run --rm --init --name "$CONTAINER" --network "container:$MEDIAMTX" --entrypoint ffprobe \
    bluenviron/mediamtx:1-ffmpeg \
    -v error -rtsp_transport tcp -select_streams v -show_frames \
    -show_entries frame=best_effort_timestamp_time -of csv=p=0 \
    "rtsp://localhost:8554/$STREAM"
