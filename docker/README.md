# MediaMTX (Video Streaming)

[MediaMTX](https://github.com/bluenviron/mediamtx) pulls the RealSense camera stream from the Jetson and serves it to the GCOM frontend. It runs in Docker on your laptop as the `mediamtx` service, configured by [`mediamtx.yml`](mediamtx.yml).

```
Jetson (uasjc-desktop) --RTSP over Tailscale--> MediaMTX (Docker, your laptop) --WebRTC--> GCOM in your browser
```

## Setup

1. Join the team's Tailscale network and check that the Jetson is online:

   ```bash
   tailscale status | grep uasjc-desktop
   ```

2. Create the frontend's `.env` file:

   ```bash
   cp projects/web-frontend/.env.example projects/web-frontend/.env
   ```

   It should look like this (`projects/web-frontend/.env`):

   ```bash
   VITE_MAPTILER_KEY=<your_maptiler_api_key_here>
   # Where the frontend reaches MediaMTX
   VITE_MEDIAMTX_URL=http://localhost:8889
   # Name of the stream in mediamtx.yml: realsense for the Jetson camera, test for the test video
   VITE_MEDIAMTX_STREAM=realsense
   ```

   If you already have a `.env`, make sure it has the two `VITE_MEDIAMTX_*` lines, or the frontend falls back to the `test` stream.

## Running

1. Make sure the camera stream is running on the Jetson.
2. Start MediaMTX from the repo root:

   ```bash
   docker compose up -d mediamtx
   ```

3. Open `http://localhost:8889/realsense` to check that video is reaching MediaMTX.
4. Start the frontend (`npm run dev` in `projects/web-frontend`), open `http://localhost:1324/webrtc-test`, and click **Connect**.

If there's no video, run `docker compose logs -f mediamtx` to check which stream the frontend asked for/errors pulling from the Jetson.

Vite only reads `projects/web-frontend/.env` when it starts, so restart the frontend after changing it.

**Without the Jetson:** set `VITE_MEDIAMTX_STREAM=test` and publish the looping test video from the repo root (needs [FFmpeg](https://ffmpeg.org/)):

```bash
ffmpeg -re -stream_loop -1 -i docker/test-video.mp4 \
  -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p -g 30 \
  -rtsp_transport tcp -f rtsp rtsp://localhost:8556/test
```

## Checking a stream's frame rate

With MediaMTX running, from the repo root:

```bash
docker/stream-fps.sh            # the realsense stream
docker/stream-fps.sh test       # or any other stream name in mediamtx.yml
```

It prints the timestamp of every video frame in seconds, one per line, until you press `Ctrl+C`. The frame rate is 1 ÷ (the gap between two timestamps), or the number of timestamps within one second. The timestamps are the ones the Jetson puts on the frames, so they show the rate the Jetson actually sends, not how fast your machine reads it. That's the rate coming out of the Jetson's streaming pipeline, which can be lower than the camera's own rate if frames are dropped before encoding; compare with `ros2 topic hz` on the Jetson to find out.

It only needs Docker and a bash shell (Linux, macOS, WSL or Git Bash), not a local FFmpeg. While it runs it counts as a viewer, so the Jetson stream keeps being pulled until you stop it.
