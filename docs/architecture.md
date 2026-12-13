# Phase 1 architecture and source inspection

Inspected audio.cpp tag v0.9.8, commit
423d43fc58b0ba993bbf23348b1bf2176c6f9c26. No engine source changes.
Paths below are relative to the application repository root (currently app/ in
the local workspace). audio.cpp/ is a submodule of the separate fork, pinned by
the main repository; initialize it with git submodule update --init --recursive.

## Existing application

`backend/main.py` issues short-lived room tokens using the private runtime
credential, owns connectivity participants, and reaps sessions after 90 seconds.
`backend/bot.py` generates 640x360 RGBA video at 25 FPS, subscribes to microphone
tracks, and echoes 48 kHz mono audio. `backend/config.py` selects identity TCP
and UDP ports; it never substitutes ordinary mappings for missing allocations.
`start.sh` runs the official LiveKit binary and one Uvicorn worker. These
networking and authentication semantics remain in place. The connectivity page
retains its ICE/RTP diagnostics (`frontend/src/livekitStats.ts`, `stats.ts`).

## Verified audio.cpp contracts

- `audio.cpp/src/models/soulx_flashhead/session.cpp`: spec-backed loader shares
  immutable assets; each session owns the execution context and Pipeline. Task
  `sfx` (config alias `gen`) and modes offline/streaming are supported. Model
  construction caches weights/graphs; start_stream resets motion/audio state and
  prepares the portrait. Request option `reference_image_file` is required;
  width/height default to 512, seed 42, Lite steps 4. cuDNN is Lite + CUDA only.
- Native `start_stream`, `process_audio_chunk`, `finalize`, `reset` already exist.
  Input is float mono 16000 Hz; other rates/channel counts are rejected. This is
  a C++ interface, not an indefinitely arriving PCM HTTP interface for this task.
- `pipeline.cpp`: eight-second sliding audio context, initial zeros, block size
  `(32 - temporal_stride) * 16000 / 25`. Lite stride 8 produces 24 video frames
  per 15360 samples (0.96 seconds). Nine motion frames are carried internally.
  Final partial blocks are zero-padded. RGB output is interleaved uint8 RGB24,
  frame-major, at 25 FPS. Pipeline push computes its returned block vector before
  returning; do not assume individual-frame inference callbacks.
- `app/server/request_dispatch.h`, `runtime.cpp::handle_generic_stream`,
  `task_stream_format.h`, `app/server/api.md`: POST `/v1/tasks/stream` JSON body
  `{model, stream_format:"sse", include_artifacts:true, request:{audio:<absolute
  WAV path>, options:{reference_image_file:<absolute image path>}}}`. audio_base64
  is ignored here. Omitting stream_format buffers the response until completion.
- SSE uses `data: <JSON>\n\n`. `task.stream.event` has `event.artifacts` entries
  `{id, kind, payload, meta}`; payload is Base64, meta string fields are format,
  width, height, frames, fps, chunk_index. `task.stream.done` carries result and
  timing.ttft_ms, then `[DONE]`. Streamed final results do not repeat video.
  An error envelope is `{type:"error",error:{message:...}}`. EOF before done is
  failure, even if some frames were delivered. Disconnect aborts at subsequent
  output writes, not immediately in the middle of a CUDA operation.
- `runtime.cpp::models_json/handle_model_load/ensure_model_loaded_locked`:
  GET `/v1/models?include_session_options=true` exposes id/family/task/mode/path,
  loaded and session_options. Optional POST `/v1/models/load` requires
  ui_management and path; unchanged configuration reuses the loaded model.
  Resident models are reused by subsequent stream requests. The adapter verifies
  the registered streaming FlashHead model and, when management is enabled,
  explicitly loads a cold entry using its exact metadata. Otherwise lazy load is
  part of the stream and isolated load duration is unavailable.
- POST `/v1/ui/upload` accepts raw bytes and returns a temporary path, enabled by
  UI or ui_management. There is no per-upload deletion route. Phase 1 therefore
  uses a shared private filesystem instead: no unbounded engine upload retention.
- `webui/native/src/lib/models/soulx_flashhead/SoulXFlashHeadPanel.svelte`
  resamples audio to 16 kHz, uploads portrait/audio, ensures streaming model mode,
  requests artifacts and forwards SSE to `lib/media/rgb24_video.ts`.
  `lib/api.ts::taskStreamEvents` checks errors and premature closure.
  `rgb24_video.ts` validates metadata/payload sizes and consumes chunks to encode
  MP4 with mediabunny. We reuse its contract/validation, not its MP4 accumulation:
  raw frames go directly to LiveKit as they arrive.

## Application pipeline

Avatar Studio creates an authenticated pending session with validated portrait
and bounded PCM WAV input, joins its own LiveKit room, then starts the worker.
The engine interface accepts private local assets and normalized mono PCM and
returns timestamped RGB/RGBA frames. Mock uses the original synthetic pattern.
FlashHead reads SSE incrementally and slices each RGB24 artifact into frames.
A one-second frame queue applies backpressure to the HTTP reader. HTTP message
and artifact sizes, dimensions, clip duration and uploads are bounded too.
Backpressure can hold the engine busy (a documented server behavior).

The consumer uses media PTS and a monotonic playback deadline. It publishes only
frames that overlap the original WAV, discarding engine silence padding. For each
frame it delivers the matching audio interval in at most 20 ms pieces. Late
video shifts the subsequent playback deadline; audio never runs ahead into
ungenerated video. Underflow causes a frozen picture and an audio gap, rather
than an unbounded queue or a growing source-timeline offset. The SDK audio queue
is capped at 80 ms. Audio queue drainage completes before successful cleanup.
Transport timestamps use the current monotonic playback epoch, not raw source PTS
across stalls. RTP/browser jitter buffers can still introduce additional skew.

Workers own producer tasks, engines, publishers and session directories. All are
closed in finally, including on failure or cancellation. Pending sessions are
reaped too. At most one FlashHead session is reserved in this API process (one
Uvicorn worker required); use a dedicated audio.cpp server with no other callers
for the initial single-inference policy. Cancellation closes the SSE connection,
but GPU work can remain busy until its next write; retries can receive busy errors.

## Measurement definitions and limits

- Model loading: explicit cold `/v1/models/load` HTTP wall time including RPC and
  session construction; null for already-resident or implicit lazy loading. No
  claim of isolated GPU weight-loading time. Mock initialization is measured.
- First generated frame: wall time from engine generation request to first frame
  received by this process, including server load/queue if lazy. Native server
  ttft_ms is reported separately when done arrives.
- Generation FPS: received frames / elapsed time since generation request; bounded
  playback backpressure affects this receive rate. It is not raw GPU throughput.
- Delivered FPS: captured video frames / elapsed playback wall time.
- Video buffer: summed frame durations in the bounded queue; audio buffer:
  SDK queued_duration. These do not include upstream engine or browser buffers.
- Drift: estimated audio media playhead minus estimated video playhead within
  the current frame interval, using submitted audio samples minus SDK queued_duration. Browser A/V skew remains unmeasured.
- First displayed frame: browser requestVideoFrameCallback wall time since Start
  click; null when unsupported. It includes upload, joining and generation.
- WebRTC paths and interval RTP metrics reuse the existing collector. No token
  or private media appears in diagnostics.

## Verification boundary

CPU unit tests and synthetic source-contract fixtures verify parsing, ordering,
bounds, mock generation, scheduling, cleanup and cancellation. The fixtures are
hand-authored from the serializer contract, not captured GPU output. Real CUDA
inference, warm model reuse, busy cancellation latency, direct UDP delivery,
audible playback and browser lip synchronization require the Vast.ai checklist
in README.md. No GPU compilation or inference is performed locally.
