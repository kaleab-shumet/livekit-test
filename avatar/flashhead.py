"""audio.cpp v0.9.8 generic task SSE adapter. No C++ changes required."""
import base64
import binascii
import json
import math
import time
import httpx
from .engine import AvatarEngine
from .types import VideoFrame

# A 512x512x24 RGB chunk is ~24 MiB encoded. Bound the parser independently
# of HTTP socket read boundaries and reject larger/unexpected outputs.
MAX_MESSAGE_BYTES = 48 * 1024 * 1024
MAX_CHUNK_BYTES = 32 * 1024 * 1024


async def sse_messages(chunks):
    pending = bytearray()
    search_at = 0
    async for chunk in chunks:
        pending.extend(chunk)
        while True:
            # Both LF and CRLF are valid SSE delimiters; chunks may split either.
            lf, crlf = pending.find(b'\n\n', search_at), pending.find(b'\r\n\r\n', search_at)
            candidates = [(pos, size) for pos, size in ((lf, 2), (crlf, 4)) if pos >= 0]
            if not candidates:
                search_at = max(0, len(pending) - 3)
                break
            pos, size = min(candidates)
            if pos > MAX_MESSAGE_BYTES:
                raise ValueError('FlashHead SSE message exceeds limit')
            raw = bytes(pending[:pos])
            del pending[:pos + size]
            search_at = 0
            data = b'\n'.join(line[5:].lstrip(b' ') for line in raw.splitlines() if line.startswith(b'data:'))
            if data:
                yield data.decode('utf-8')
        if len(pending) > MAX_MESSAGE_BYTES:
            raise ValueError('FlashHead SSE message exceeds limit')
    if pending.strip():
        raise ValueError('Truncated FlashHead SSE message')


class RGBDecoder:
    def __init__(self):
        self.next_chunk = 0
        self.frame_count = 0
        self.shape = None

    def decode(self, artifact):
        meta = artifact.get('meta', {})
        if meta.get('format') != 'rgb24':
            raise ValueError('FlashHead artifact is not RGB24')
        width, height, count = (int(meta[key]) for key in ('width', 'height', 'frames'))
        fps, chunk = float(meta['fps']), int(meta['chunk_index'])
        if (not 1 <= width <= 1024 or not 1 <= height <= 1024 or not 1 <= count <= 64
                or not math.isfinite(fps) or fps != 25 or chunk != self.next_chunk):
            raise ValueError('Invalid or unordered FlashHead video metadata')
        shape = (width, height, fps)
        if self.shape and shape != self.shape:
            raise ValueError('FlashHead video format changed during generation')
        expected = width * height * 3 * count
        if expected > MAX_CHUNK_BYTES:
            raise ValueError('FlashHead chunk exceeds limit')
        payload = artifact['payload']
        if not isinstance(payload, str) or len(payload) != 4 * ((expected + 2) // 3):
            raise ValueError('FlashHead RGB24 payload size mismatch')
        try:
            rgb = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError('Invalid FlashHead Base64 payload') from exc
        if len(rgb) != expected:
            raise ValueError('FlashHead RGB24 payload size mismatch')
        self.shape = shape
        self.next_chunk += 1
        size = width * height * 3
        for index in range(count):
            yield VideoFrame(rgb[index * size:(index + 1) * size], width, height, self.frame_count / fps, 1 / fps)
            self.frame_count += 1


async def stream_frames(chunks, metrics=None):
    decoder = RGBDecoder()
    done = False
    async for data in sse_messages(chunks):
        if data == '[DONE]':
            if not done:
                raise ValueError('FlashHead stream ended without task.stream.done')
            return
        message = json.loads(data)
        kind = message.get('type')
        if kind == 'error':
            raise RuntimeError('FlashHead: ' + str(message.get('error', {}).get('message', 'generation failed')))
        if done:
            raise ValueError('FlashHead sent output after task.stream.done')
        if kind == 'task.stream.event':
            for artifact in message['event'].get('artifacts', []):
                for frame in decoder.decode(artifact):
                    yield frame
        elif kind == 'task.stream.done':
            done = True
            if metrics is not None:
                metrics.server_ttft_ms = message.get('result', {}).get('timing', {}).get('ttft_ms')
        else:
            raise ValueError('Unknown FlashHead stream event')
    if not done:
        raise ValueError('FlashHead connection closed before task.stream.done')


class FlashHeadEngine(AvatarEngine):
    def __init__(self, config, client=None):
        self.config = config
        self.client = client or httpx.AsyncClient(base_url=config.engine_url.rstrip('/'),
            timeout=httpx.Timeout(connect=10, read=180, write=30, pool=10), trust_env=False)
        self.source = None
        self.response = None

    async def initialize(self, source):
        self.source = source
        response = await self.client.get('/v1/models', params={'include_session_options': 'true'})
        response.raise_for_status()
        model = next((entry for entry in response.json()['data'] if entry['id'] == self.config.model_id), None)
        if not model or model.get('family') != 'soulx_flashhead' or model.get('mode') != 'streaming':
            raise ValueError('Configure an audio.cpp soulx_flashhead model in streaming mode with the selected ID')
        if not model.get('loaded') and self.config.manage_model:
            # Echo exact configured settings: never accidentally reconfigure a warm model.
            body = {key: model[key] for key in ('id', 'path', 'family', 'task', 'mode', 'device', 'session_options') if key in model}
            started = time.monotonic()
            response = await self.client.post('/v1/models/load', json=body)
            response.raise_for_status()
            self.model_loading_ms = (time.monotonic() - started) * 1000

    async def frames(self):
        if self.source is None:
            raise RuntimeError('FlashHead engine is not initialized')
        body = {'model': self.config.model_id, 'stream_format': 'sse', 'include_artifacts': True,
                'request': {'audio': str(self.source.wav.resolve()),
                            'options': {'reference_image_file': str(self.source.portrait.resolve())}}}
        async with self.client.stream('POST', '/v1/tasks/stream', json=body) as response:
            self.response = response
            response.raise_for_status()
            if 'text/event-stream' not in response.headers.get('content-type', ''):
                raise ValueError('audio.cpp did not return SSE; check pinned server version')
            iterator = stream_frames(response.aiter_bytes(), self)
            try:
                async for frame in iterator:
                    yield frame
            finally:
                await iterator.aclose()
                self.response = None

    async def close(self):
        if self.response:
            await self.response.aclose()
            self.response = None
        await self.client.aclose()
        self.source = None
