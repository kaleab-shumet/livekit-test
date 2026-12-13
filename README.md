# Avatar platform

A React, FastAPI and LiveKit application with modular CPU mock and SoulX-FlashHead avatar engines. Avatar Studio streams a portrait and prerecorded WAV through LiveKit; the separate connectivity test preserves video, microphone echo and identity-port diagnostics.

React/TypeScript/Vite uses `livekit-client`. FastAPI serves the production frontend and issues five-minute, room-scoped tokens. An official LiveKit Python SDK participant creates a 640×360 moving video at 25 FPS, receives browser microphone PCM, and publishes that PCM back as an Opus echo track. Each test gets an isolated room. A maximum of four sessions is allowed; disconnected pages are cleaned up after 90 seconds without a heartbeat.

## Repository checkout

The main repository owns the application, tests, configuration and deployment
files. `audio.cpp/` is a Git submodule pointing to our separate
[audio.cpp fork](https://github.com/kaleab-shumet/audio.cpp), pinned to **v0.9.8**
(`423d43fc58b0ba993bbf23348b1bf2176c6f9c26`). Its source is not copied into the
application history. Phase 1 currently lives on `feature/avatar-integration`;
push that branch before cloning it on another machine.

```bash
git clone --branch feature/avatar-integration --recurse-submodules https://github.com/kaleab-shumet/livekit-test.git avatar-platform
cd avatar-platform
git submodule update --init --recursive
```

For an existing checkout, run `git submodule update --init --recursive` after
switching branches or pulling changes. Do not use `git submodule update --remote`
for normal setup: it advances beyond the tested engine pin. CPU mock development
can skip initializing the engine submodule.

The existing local workspace still stores this main checkout in `app/`; run
application commands there. The former sibling `../audio.cpp/` checkout is kept
intact but is no longer needed by this repository. New clones contain everything
under one main checkout, including the engine's own nested submodules.

For engine development in a fresh clone, add the upstream remote once:

```bash
git -C audio.cpp remote add upstream https://github.com/0xShug0/audio.cpp.git
```

To update the engine later, fetch upstream tags inside `audio.cpp/`, check out a
reviewed commit, test integration, then commit the updated submodule pointer in
the main repository. Engine changes must be committed and pushed to the fork
before the main repository references them. There are no engine source changes
in Phase 1. The application Docker build excludes the engine source directory;
a precompiled engine can still be included by inheriting its deployment image.

## Quick start

Inside a Linux container with Python 3.10+ and Node.js 18+ (22 recommended):

```bash
# Ubuntu 24.04 prerequisites; run as root or prefix with sudo.
apt-get update
apt-get install -y python3 python3-venv python3-pip nodejs npm curl ca-certificates util-linux

# In the uploaded or cloned project directory:
cp .env.example .env
./install.sh
# Leave RTC ports blank for Vast identity allocations; see deployment steps below.
./start.sh
```

`install.sh` installs Python dependencies, downloads the official LiveKit **v1.14.0** Linux binary (amd64/arm64), verifies the release SHA-256 checksum, and builds the frontend. Override `LIVEKIT_VERSION` to select another compatible release. No compiler or GPU is required.

Startup prints the web URL, signaling URL, public/listener ports, warnings, and the generated **test access credential**. Open the web URL, paste that credential, select **Receive video**, and connect. This mode never calls a browser capture API and never requests microphone permission.

Services run in the foreground with a supervisor that stops both if either exits. Ctrl-C stops both. Logs are written to `.runtime/livekit.log` and `.runtime/backend.log`. Keep `start.sh` running in `tmux` for SSH deployments, or use it as the container's main command.

## Vast.ai deployment, step by step

1. Choose a Linux Docker instance with inbound TCP and UDP. GPU capacity is unused. Continue using the official precompiled LiveKit server; no source changes are needed.
2. In your Vast template request ordinary TCP ports for web/signaling and identity allocations for media:

   ```text
   -p 10200:10200 -p 7880:7880 -p 70000:70000 -p 70001:70001/udp
   ```

   **TCP identity allocation is documented by Vast. The UDP request is experimental and needs verification on your instance.** `70000` and `70001` are allocation identifiers, not socket listener ports. Vast supplies valid allocated port values. See [Identity Ports in the official documentation](https://github.com/vast-ai/docs/blob/main/guides/instances/docker-environment.mdx#identity-ports).
3. SSH into the container and upload this directory, or clone your copy of the repository. Install prerequisites and run `./install.sh` using the quick-start commands.
4. Check only the relevant environment variables:

   ```bash
   printenv PUBLIC_IPADDR VAST_TCP_PORT_10200 VAST_TCP_PORT_7880 VAST_TCP_PORT_70000 VAST_UDP_PORT_70001
   ```

   Some SSH environments do not inherit Vast's variables. Preserve the allocated values from the entrypoint/onstart environment or inspect the actual dashboard mappings, then set the explicit overrides below. Do not copy allocations from another instance.
5. Leave `RTC_TCP_PORT` and `RTC_UDP_PORT` **blank** in `.env` to select automatic identity allocation. The app sets `rtc.tcp_port` to the **value** of `VAST_TCP_PORT_70000` and `rtc.udp_port` to the **value** of `VAST_UDP_PORT_70001`. For example, values 31022 and 31023 make LiveKit listen and advertise on TCP 31022 and UDP 31023. `PUBLIC_IPADDR` supplies the advertised IP; `PUBLIC_IP` overrides it.
6. If either allocation is unavailable, startup fails with the missing variable and required manual override. Ordinary media mappings such as `VAST_UDP_PORT_7882` are never selected automatically. An explicitly set `RTC_TCP_PORT` or `RTC_UDP_PORT` can replace that protocol's allocation for a verified manual setup. If UDP identity allocation is not supplied, confirm another reachable UDP mapping and set `RTC_UDP_PORT` yourself; otherwise the UDP experiment cannot run. A public-port diagnostic override alone cannot replace a missing allocation.
7. Run `./start.sh`. Inspect the logged port values and their sources. The UDP identity allocation is explicitly marked experimental. Open the printed `http://PUBLIC_IP:PUBLIC_APP_PORT`, enter the printed test access credential, and connect receive-only. Signaling uses `ws://PUBLIC_IP:PUBLIC_SIGNAL_PORT` unless overridden.
8. Confirm the animated video moves. The **Video reception** result reports **Direct UDP verified** only when a live, connected selected candidate pair uses direct UDP, the remote IP/port matches the configured advertised public endpoint, and the same peer connection has increasing inbound video bytes and decoded frames. Inspect the raw candidates and download diagnostics. A matching allocation or “connected” badge alone is insufficient.
9. Use localhost forwarding or trusted HTTPS below for microphone testing. Select **Video + microphone echo**, use headphones, grant permission, and speak. Check the separate **Microphone uplink** and **Echo reception** verification results, the Python audio frame count/RMS, and audible echo. Each direction is checked against its own active peer connection. TCP media flow is labeled **TCP fallback verified** and never counted as a UDP pass.

**Updating an existing setup:** clear the previous example's `RTC_TCP_PORT=7881` and `RTC_UDP_PORT=7882` lines to enable automatic identity allocation. Nonempty manual ports intentionally take priority and are logged as manual overrides.

## Port configuration and precedence

| Setting | Meaning / default |
| --- | --- |
| `PUBLIC_IP` | Explicit advertised IP, otherwise `PUBLIC_IPADDR`; empty uses local interface candidates |
| `APP_PORT` | FastAPI + production frontend listener, 10200 |
| `PUBLIC_APP_PORT` | Browser web port; otherwise `VAST_TCP_PORT_<APP_PORT>` |
| `SIGNAL_PORT` | LiveKit HTTP/WebSocket listener, 7880 |
| `PUBLIC_SIGNAL_PORT` | Public signaling port; otherwise `VAST_TCP_PORT_<SIGNAL_PORT>` |
| `PUBLIC_SIGNAL_URL` | Full browser `ws://` or `wss://` URL; the browser input overrides this |
| `RTC_TCP_PORT` | Manual listener/advertised port; blank selects `VAST_TCP_PORT_70000` |
| `RTC_UDP_PORT` | Manual listener/advertised port; blank selects experimental `VAST_UDP_PORT_70001` |
| `PUBLIC_RTC_TCP_PORT` | Expected public TCP port, for mismatch detection only |
| `PUBLIC_RTC_UDP_PORT` | Expected public UDP port, for mismatch detection only |

Media selection order is **explicit manual listener → identity allocation → startup error**. Every selected value must be a socket port in 1–65535. Allocation IDs never enter the generated listener configuration. No default 7881/7882 media listeners or ordinary mapping substitutions are used. Ordinary web/signaling mappings remain supported because HTTP/WebSocket signaling can use different public and internal ports.

For identity allocations the internal and expected public media ports are the same allocated value. For explicit manual media ports, `VAST_{TCP,UDP}_PORT_<manual port>`, when supplied, is inspected as evidence of the public mapping. `PUBLIC_RTC_*_PORT` can override the expected public port for diagnostics, but cannot change a listener, rewrite ICE candidates, or silence an observed mismatch.

For example, public UDP 31023 → container UDP 7882 with `RTC_UDP_PORT=7882` still advertises 7882 and emits **UDP MISMATCH**. The official LiveKit server has no separate public media-port rewrite configured here. An identity allocation whose value is 31023 instead makes LiveKit listen/advertise on 31023, matching the allocation. If manual configuration overrides an identity allocation, the log warns about the difference; you must expose the manual port yourself.

The generated `.runtime/livekit.yaml` uses JSON syntax, a valid YAML subset. Every startup regenerates it from the current allocation values while preserving credentials. It sets the chosen TCP listener, a single UDP mux port, `node_ip` from the public IP, internal candidates, and `turn.enabled=false`. No UDP port range or automatic STUN IP discovery competes with the explicit configuration. Internal/loopback candidates let the Python participant reach the SFU within the same container. See the [official configuration sample](https://github.com/livekit/livekit/blob/v1.14.0/config-sample.yaml).

## Microphone access: localhost or trusted HTTPS

Public plain HTTP is sufficient for receive-only playback. Browsers require a secure context for `getUserMedia`. Do not bypass browser security flags.

The easiest microphone test is an SSH tunnel, started **on your own computer**, using the SSH host/user/port shown by Vast:

```bash
ssh -N -p SSH_PORT \
  -L 10200:127.0.0.1:10200 \
  -L 7880:127.0.0.1:7880 \
  USER@SSH_HOST
```

Open `http://localhost:10200`, set the UI's signaling override to **`ws://localhost:7880`**, and connect in microphone mode. Localhost is a trustworthy browser origin. Only web/API and signaling travel through SSH: WebRTC media still goes directly to the advertised public ICE candidates. This therefore still tests Vast UDP. The tunnel will not repair broken ICE mappings.

For remote HTTPS, use trusted TLS certificates and a reverse proxy in front of both the app and signaling. Example Caddy configuration (an optional deployment aid, Caddy is not required by the app):

```caddyfile
app.example.com {
    reverse_proxy 127.0.0.1:10200
}
rtc.example.com {
    reverse_proxy 127.0.0.1:7880
}
```

Point DNS and public TCP 80/443 at the proxy, satisfy certificate issuance requirements, and set `PUBLIC_SIGNAL_URL=wss://rtc.example.com`. Open `https://app.example.com`. Caddy handles WebSocket upgrades. If your proxy uses other public ports, include them in the URLs and configure trusted certificates accordingly. HTTPS pages cannot use insecure `ws://` signaling. A generic HTTP tunnel/proxy does **not** carry RTC UDP or ICE TCP; those ports must remain directly reachable. Self-signed certificates without trust are insufficient. Standard LiveKit ICE TCP is raw WebRTC traffic, not HTTP/TLS; do not route it through this reverse proxy.

## Reading diagnostics

The **Allocated media endpoints** panel shows the listener/advertised ports and whether each came from a manual override or an identity allocation. Experimental UDP allocation remains labeled experimental even if a particular run passes. Per-direction verification combines actual selected ICE candidates with RTP counter increases and the expected public endpoint. A same-container/internal candidate does not verify public connectivity. Results are also included in the downloaded JSON. Missing fields, stale/disconnected samples, wrong endpoints, absent media, and relayed candidates cannot pass direct UDP verification.

- **Selected ICE candidates:** both local and remote address, port, protocol and candidate type, per browser publisher/subscriber transport. Some SDK modes use one connection; only available connections are shown.
- **Direct UDP selected:** a selected, succeeded candidate pair, a connected/completed ICE state, UDP on both candidates, and neither candidate is `relay`. Verify actual nonzero media rates alongside this label. TCP is explicitly labeled **TCP fallback selected**. Unknown or absent fields remain unknown, including on browsers that hide stats.
- **RTT:** current selected candidate-pair RTT and, when exposed, RTCP remote-inbound RTT. This is browser ↔ SFU network RTT, not browser → Python → browser echo delay.
- **Packet loss:** interval loss percentage from received/lost counter deltas, plus cumulative lost packet counts. Remote-inbound rows expose the SFU's report of browser transmissions where available. Packet-loss correction can make cumulative counters decrease; negative interval changes are clamped to zero.
- **Jitter:** RTP interarrival jitter, converted from seconds to milliseconds. Unsupported fields are shown as unavailable.
- **Video FPS:** decoded-frame deltas per second for inbound tracks. The source targets 25 FPS; CPU pressure, congestion and browser background throttling can lower delivered FPS.
- **Bitrates:** RTP payload byte counter deltas over actual report timestamps, in decimal kb/s. Audio in/out and video rows are separate; transport overhead is excluded. The first interval has no rate.
- **Incoming audio levels:** browser inbound `audioLevel` if available, plus Python RMS of the actual received microphone PCM (0–1) and frame count. These meters are distinct from microphone permission or signaling status.

The SDK transport adapter is isolated in `frontend/src/livekitStats.ts` because full peer-connection statistics require SDK internals. `livekit-client` is pinned; review this adapter when upgrading. It calls the underlying `RTCPeerConnection.getStats()`. It never derives media protocol from signaling, configured ports, or a “connected” badge. Downloaded diagnostics contain candidate IPs and ports, but no access credential or participant token.

## Security and lifecycle

LiveKit API credentials and the separate test access credential are random and stored in `.runtime/credentials.json`, with directory mode 0700 and file mode 0600. The API secret stays on the server. Enter only the test access credential in the UI. Every session API call requires it as a Bearer credential; it is held in page memory, not local storage or a URL. The public health endpoint only reports app liveness. Room tokens expire after five minutes, are unique to a random room/browser identity, and allow either subscription only or microphone publication. Camera/data publication is denied for browser tokens. Expiration controls joining/rejoining; it does not terminate an already connected test.

Each browser session has one Python participant; browser heartbeat polling renews its 90-second idle timeout. Disconnect cleans it up immediately. This is a private connectivity test, not a multiuser production service. HTTP exposes the credential/token to network observers; prefer the SSH or trusted HTTPS paths even though HTTP receive-only testing is supported. `.runtime`, `.env`, dependencies and downloaded binaries are excluded from Git and Docker build context. Startup logs print the test access credential, so keep terminal/container logs private.

To rotate generated credentials, stop services and delete `.runtime/credentials.json`, then restart. Optional `TEST_ACCESS_CREDENTIAL`, `LIVEKIT_API_KEY`, and `LIVEKIT_API_SECRET` overrides are supported. A `.env` file is sourced as shell code: use only your own trusted configuration. Use one backend worker; session state and SDK participants are process-local.

## Reusable Docker image

Build on a machine with Docker, then publish the resulting image to your registry for use as a Vast template. Docker is not needed inside the rented instance.

```bash
docker build -t livekit-connectivity-test .
# Local smoke test (ports mapped identically):
docker run --rm -it \
  -p 10200:10200 -p 7880:7880 -p 7881:7881 -p 7882:7882/udp \
  -e RTC_TCP_PORT=7881 -e RTC_UDP_PORT=7882 \
  livekit-connectivity-test
```

For Vast deployments use the identity allocation template options above, and leave manual RTC ports blank. The Dockerfile exposes only web/signaling ports; dynamic media allocations must be requested through the template. For a local checkout, explicitly set `RTC_TCP_PORT=7881` and `RTC_UDP_PORT=7882` in `.env` before starting. Set `PUBLIC_IP` for remote Docker hosts when `PUBLIC_IPADDR` is absent. Credentials are generated at runtime, never during the image build. The image runs services as an unprivileged user. Mount a writable volume at `/app/.runtime` to persist credentials/logs if desired; ensure UID 10001 can write it. If overriding ports, expose those actual listeners too. On a suitable Linux host, host networking can remove Docker NAT, but it does not remove any upstream NAT/firewall.

## Development and verification

```bash
python3 -m unittest discover -s tests -v
cd frontend
npm install
npm test
npm run build
# Optional development UI; FastAPI must already be running.
npm run dev
```

For an automated local media round trip, start the services and then run:

```bash
.venv/bin/python scripts/smoke_test.py
```

This joins through the protected token endpoint, receives multiple distinct video frames, publishes a synthetic 440 Hz tone through an official Python SDK test client, and requires echoed PCM before succeeding. It tests SDK/API/media plumbing within the container; **it does not establish public UDP reachability**. The browser test from outside Vast is the deployment acceptance test. Browser microphone permissions and playback must also be checked manually.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Startup says missing identity allocation | Check the entrypoint environment, request TCP 70000 / experimental UDP 70001 allocation, or explicitly configure the corresponding verified manual RTC port; no automatic ordinary mapping fallback occurs |
| Web UI inaccessible | Correct public mapping for TCP 10200, app log, `curl http://127.0.0.1:10200/api/health` |
| Token request 401 | Use the test access credential, not the LiveKit API secret; check the current startup log |
| Token request 503 | Python participant failed: see both logs; check SDK installation, SFU readiness, internal/loopback candidates and local UDP |
| Signaling connects, media fails | Wrong advertised IP or public media ports, missing UDP exposure, host firewall/NAT, lack of hairpin path for internal participants |
| TCP fallback selected | UDP was not established on that peer connection; inspect candidate IP/port and actual Vast UDP mapping |
| No microphone prompt | Public HTTP is not a secure context; use localhost or trusted HTTPS; reconnect in microphone mode |
| Silent echo but rising Python audio frame count | Click Enable playback/audio play; check browser output device, mute state and inbound audio bitrate |
| No received microphone frames | Permission, selected input device, publication state and publisher ICE transport; speaking should raise Python RMS |
| Unexpected remote IP/port | An internal candidate may be selected for same-host tests; external browser tests should use a reachable address; compare raw stats and Vast dashboard |
| Initial bitrate unavailable | Wait for at least two samples; unavailable fields are never fabricated |
| Low FPS | CPU load, software video encoding, background tab throttling, network bandwidth/loss |
| Install fails | DNS/outbound HTTPS to PyPI, npm and GitHub; Python venv package; Node version; correct architecture |

Useful commands inside the container:

```bash
ss -lntup
curl -v http://127.0.0.1:7880/
tail -n 100 .runtime/livekit.log
tail -n 100 .runtime/backend.log
```

Optional packet capture, if your container has the required capabilities: `tcpdump -ni any udp port ALLOCATED_UDP_PORT` (substitute the actual value logged at startup). HTTP `curl` cannot validate UDP. Browser `chrome://webrtc-internals` or Firefox `about:webrtc` can independently verify the selected pair. To test TCP fallback deliberately, block UDP in a controlled client/network environment and reconnect, then restore UDP; do not mistake the successful fallback for a UDP pass.

## Phase 1: Avatar Studio

The existing connectivity test remains the default page. Select **Avatar Studio**
or open `/#avatar` for portrait + prerecorded WAV playback. The architecture and
verified audio.cpp source contracts are in [docs/architecture.md](docs/architecture.md).
Development constraints are in [AGENTS.md](AGENTS.md).

### CPU-only local development

From `app/`, install the pinned Python/frontend dependencies and official LiveKit
binary using the existing installer. CUDA and audio.cpp are not needed for Mock:

```bash
./install.sh
cp .env.example .env
```

For local testing, set these values in `.env` (leave `PUBLIC_IP` empty):

```dotenv
RTC_TCP_PORT=7881
RTC_UDP_PORT=7882
```

Then run `./start.sh`, open `http://localhost:10200/#avatar`, and enter the access
credential printed by startup. Choose **Mock**, a PNG/JPEG/BMP portrait (32–4096
pixels per axis, up to 8 MiB), and an uncompressed **16-bit PCM WAV** (mono or
stereo, 8–192 kHz, up to 60 seconds / 24 MiB). Audio is downmixed and anti-aliased
resampled to mono 16 kHz. Mock reuses the connectivity pattern; it does not animate
the portrait. Its per-frame generation delay can simulate slow inference.

Click Start. The browser joins its room before generation starts, then receives
video and audio through LiveKit. Click **Enable playback** if browser autoplay is
blocked. Stop releases the session, inference connection, tracks and private
uploads. Page changes also stop the current session; abandoned sessions expire
after 90 seconds without status polling. Completed sessions keep final diagnostics
until Stop or expiration. Only one FlashHead session can be reserved at once.

Local CLI validation, with `./start.sh` running for the two smoke tests:

```bash
.venv/bin/python -m unittest discover -s tests -v
(cd frontend && npm test && npm run build)
.venv/bin/python scripts/smoke_test.py
.venv/bin/python scripts/avatar_smoke_test.py
```

The avatar smoke test uploads only synthetic in-memory media and checks that
video is received before generation finishes, non-silent audio arrives, and all
75 frames for a three-second clip are submitted. It is not a browser latency,
frame-delivery guarantee or public UDP reachability test. CPU saturation can
produce stalls; use a larger mock generation delay to test this deliberately.

### FlashHead on Vast.ai

Keep the working Vast identity allocations and networking environment unchanged.
Do not set the local manual RTC overrides above on Vast. The official LiveKit
server is unchanged. The current Dockerfile remains the CPU application image;
the precompiled CUDA base/final inherited deployment image is a later phase.
For this integration phase, run the prebuilt `audiocpp_server` and app in the same
GPU container/filesystem. Do not compile CUDA on your local computer.

1. Provision the pinned audio.cpp **v0.9.8** binary with CUDA and optional Lite
   cuDNN Conv3D support on the GPU host, and place the Lite GGUF at a private
   model path. Consult `audio.cpp/docs/models/soulx_flashhead.md` for
   model provisioning/build requirements. Weights and private media are ignored.
2. Copy `infrastructure/audio.cpp/server.example.json` to a private runtime config,
   edit the model path, and start the prebuilt engine:

   ```bash
   /path/to/audiocpp_server --config /path/to/private-server.json
   ```

   The example binds **127.0.0.1:8081**, separate from LiveKit signaling and the
   app, and enables cuDNN for Lite. If your binary lacks cuDNN support, use
   `{"soulx_flashhead.exec_plan":"{\"vae\":{\"impl\":\"ggml\"}}"}` as
   `session_options`. No fallback is silently selected. Change both the config
   port and `AUDIOCPP_URL` if 8081 is occupied. No public engine port is needed.
3. Set in the app environment / `.env`:

   ```dotenv
   AUDIOCPP_URL=http://127.0.0.1:8081
   AUDIOCPP_MODEL_ID=flashhead
   AUDIOCPP_MANAGE_MODEL=1
   ```

   `AUDIOCPP_MANAGE_MODEL=1` measures the HTTP wall time of an explicit cold
   model load and needs `ui_management:true` (as in the example). The adapter
   discovers existing model metadata and skips loading an already-resident
   model. With this disabled, the stream may lazy-load and isolated load duration
   is unavailable. Models are never unloaded when an avatar session ends.
4. Start the app using the existing `./start.sh` and select FlashHead in Studio.
   Run **one Uvicorn worker** and use a dedicated audio.cpp server without other
   inference clients. The application allows one pending/running FlashHead
   session; external callers are outside that admission policy.

Both processes must read the same absolute private session paths. Default:
`app/.runtime/avatar/session-*/`; override `AVATAR_MEDIA_DIR` with an absolute
shared directory if needed. If the engine is a remote HTTP service, mount that
directory at the **same absolute path** on both machines. Changing AUDIOCPP_URL
alone does not upload files remotely. The adapter uses the verified task API with
local paths; it does not use the WebUI upload API, which lacks per-file deletion.

### Streaming behavior, diagnostics and known limits

`POST /v1/tasks/stream` is requested with `stream_format:"sse"` and
`include_artifacts:true`. FlashHead's RGB24 chunks are decoded as they arrive;
there is no intermediate MP4 or wait for complete video generation. The final
partial audio block is silence-padded by the engine; playback trims excess video
to the original audio duration.

The worker holds at most 25 queued frames (one second at 25 FPS), one decoded
artifact (bounded at 32 MiB), and an 80 ms LiveKit audio queue. The HTTP parser
bounds SSE messages at 48 MiB. It validates chunk order, stable dimensions,
frame rate, exact Base64 byte counts, error envelopes and completion. Backpressure
stops reading additional events. If generation stalls, the picture freezes and
audio pauses until corresponding video becomes available. This preserves media
ordering rather than promising uninterrupted playback below real-time inference.

Studio reports measured adapter/model-load wall times, first-frame receipt,
first displayed frame when requestVideoFrameCallback exists, receive/delivery
rates, queue durations, estimated publisher A/V drift, and the original measured
WebRTC ICE/RTP stats. Unsupported/unknown measurements remain **Unavailable**.
Generation receive FPS includes HTTP backpressure; publisher drift is not browser
lip synchronization. Full metric definitions are in the architecture document.

Cancelling closes the HTTP stream and local media resources. The engine can
continue its current GPU block until the next event write; a prompt subsequent
request may receive a busy error. There is no invented remote cancellation
endpoint. Native FlashHead supports incremental mono 16 kHz audio, but this phase
uses complete WAV paths over HTTP. STT, LLM, external TTS and live PCM integration
are deliberately outside Phase 1.

### Validation boundary

Locally verified: CPU mock generation, exact audio slicing and resampling,
ordering, scheduling underflow, bounded queue backpressure, API lifecycle and
GPU admission, session expiration, cancellation and cleanup, source-contract SSE
fixtures, frontend compilation, existing frontend/network configuration tests,
local LiveKit connectivity video + microphone echo, and progressive mock avatar
video/audio delivery. The standalone avatar smoke CLI explicitly disposes the
pinned SDK native runtime before Python finalization; production session cleanup
closes only session-owned sources and rooms.

The fixtures are tiny synthetic RGB values based on the actual pinned serializer,
not captured GPU output. Real CUDA FlashHead generation has **not** been run here.
On Vast, verify a cold and warm portrait/WAV run, incremental chunk arrival before
`task.stream.done`, audible speech and lip alignment, final tail handling,
slow-generation stalls, cancellation mid-block followed by a retry, and cleanup
of `.runtime/avatar`. Recheck direct UDP and RTP flow from an external browser
using the preserved connectivity test. Do not infer public reachability from the
local smoke tests.
