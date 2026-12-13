`flashhead.sse` is a synthetic contract fixture derived from v0.9.8
`src/models/soulx_flashhead/session.cpp::publish`, the artifact serializer and
`app/server/task_stream_format.h`. It uses 1x1 RGB pixels to keep it tiny.
Real FlashHead defaults to 512x512 and Lite emits 24 frames per chunk. The wire
shape (string metadata, payload, event/done envelopes) is the same. This is
hand-authored, not a recorded GPU run, and does not prove inference correctness.
