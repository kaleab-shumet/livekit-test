# Avatar platform development

Work in this repository on feature/avatar-integration. The audio.cpp/ Git submodule points to our
independent fork pinned to v0.9.8 (423d43fc58b0ba993bbf23348b1bf2176c6f9c26).
Initialize engine sources with `git submodule update --init --recursive`; never
advance the pin with --remote during normal setup. Commit and push engine changes
to the fork before updating the gitlink here. The main repository is the workspace root; audio.cpp/ is its only engine checkout.
Read docs/architecture.md before changing the media pipeline.

- Preserve backend/config.py identity port selection, authentication, diagnostics,
  install/start scripts and the separate connectivity test. Do not modify LiveKit.
- Phase 1 is portrait + prerecorded PCM WAV only. No STT, LLM, TTS or TikTok.
- Never compile CUDA locally or modify audio.cpp C++ in this phase.
- Keep avatar engines independent of LiveKit; only publisher.py imports its SDK.
- Use bounded queues, propagate producer failures, close async iterators and RTC
  sources on cancellation, and reject concurrent FlashHead sessions. Run one API worker.
- Keep the audio.cpp model resident between requests; do not unload it on session stop.
- The HTTP stream accepts server-local files, not a live PCM upload. Both processes
  must see the private session directory at the same absolute path.
- Never check in credentials, model weights, uploaded portraits/audio, runtime data
  or generated media. Fixtures are tiny synthetic RGB values, not private recordings.
- Report unavailable metrics as null; distinguish HTTP load wall time and received
  frame timing from GPU kernel time and browser display timing.
- Check with `.venv/bin/python -m unittest discover -s tests -v`, then
  `cd frontend && npm test && npm run build`. CPU fixtures cannot prove GPU behavior
  or network/browser A/V synchronization; document those limits.
