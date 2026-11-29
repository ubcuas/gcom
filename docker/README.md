# MediaMTX (Video Streaming)

[MediaMTX](https://github.com/bluenviron/mediamtx) pulls the RealSense stream from the Jetson and serves it to the GCOM frontend over WebRTC. Configured by [`mediamtx.yml`](mediamtx.yml).

```
Jetson (uasjc-desktop) --RTSP over Tailscale--> MediaMTX (Docker, laptop) --WebRTC--> GCOM in browser
```

## Setup

1. Join the team's Tailscale network and check the Jetson is online: `tailscale status | grep uasjc-desktop`
2. `cp projects/web-frontend/.env.example projects/web-frontend/.env`. `VITE_MEDIAMTX_STREAM` picks the stream: `realsense` (Jetson) or `test`.

## Running

1. Start the camera stream on the Jetson.
2. `docker compose up -d mediamtx`
3. Check `http://localhost:8889/realsense` shows video.
4. Start the frontend, open `http://localhost:1324/webrtc-test`, click **Connect**.

- No video: `docker compose logs -f mediamtx`
- Vite only reads `.env` on startup; restart the frontend after changing it.

**Without the Jetson:** set `VITE_MEDIAMTX_STREAM=test` and publish the test video (needs FFmpeg):

```bash
ffmpeg -re -stream_loop -1 -i docker/test-video.mp4 \
  -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p -g 30 \
  -rtsp_transport tcp -f rtsp rtsp://localhost:8556/test
```

## Checking frame rate

`docker/stream-fps.sh [stream]` (default `realsense`) prints each frame's timestamp until `Ctrl+C`. FPS = timestamps per second. Timestamps come from the Jetson, so this is the rate its pipeline sends; compare with `ros2 topic hz` on the Jetson to spot dropped frames. Needs only Docker.
