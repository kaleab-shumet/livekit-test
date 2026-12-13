# Local Phase 1 validation

Validated on 2026-12-13 without CUDA compilation, GPU inference or model weights.

| Check | Result |
| --- | --- |
| Python unittest discovery | 33 passed, including original 12 networking tests |
| Frontend statistics tests | 8 passed |
| TypeScript + Vite production build | Passed; existing large bundle warning remains |
| Original local LiveKit connectivity smoke | Passed: 94 distinct video frames, 49,920 echoed samples |
| Avatar mock media smoke | Passed: 75/75 frames submitted, 52 distinct frames decoded progressively, non-silent audio received |
| Final mock queue duration | Audio and video both zero after cleanup |
| Publisher final drift estimate | Approximately zero; not browser lip synchronization |
| audio.cpp source changes | None |

The local media test ran against the pinned official LiveKit v1.14.0 binary.
Its three-second source clip took longer than real time on this CPU host under
concurrent media load; the mock worker measured 8.85 seconds of cumulative
playback stalls. The implementation pauses audio with unavailable video; this
run does not establish smooth 25 FPS delivery. Receive audio counters include
codec/concealment behavior during gaps and must not be interpreted as exact source
sample recovery. Unit tests verify exact source PCM slicing separately.

The avatar smoke CLI explicitly closes the pinned SDK's native runtime before
Python interpreter finalization to prevent native callback-thread shutdown aborts.
This process-wide call is restricted to that standalone CLI, never session stop.

Not validated here: real FlashHead RGB output, CUDA/cuDNN performance, cold/warm
GPU model reuse, GPU cancellation delay, external direct UDP reachability, browser
autoplay/display timing, perceptual lip alignment and the future final GPU Docker
image. Source-contract fixtures are synthetic, not captured GPU sessions.
See README.md for local/Vast run instructions and the GPU validation checklist.
