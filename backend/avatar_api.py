"""Authenticated file-driven avatar sessions. Register before the static mount."""
import asyncio
import io
import os
from pathlib import Path
import secrets
import tempfile
import time
from typing import Literal
from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from avatar.audio_buffer import decode_wav, write_wav, MAX_WAV_BYTES
from avatar.flashhead import FlashHeadEngine
from avatar.mock import MockEngine
from avatar.publisher import LiveKitPublisher
from avatar.types import AvatarConfig, EngineInput
from avatar.worker import AvatarWorker
from backend.config import RUNTIME


class AvatarSessions:
    def __init__(self, authorize, token, network):
        self.authorize, self.token, self.network = authorize, token, network
        self.entries = {}
        self.lock = asyncio.Lock()
        self.router = APIRouter(prefix='/api/avatar')
        self.router.add_api_route('/sessions', self.create, methods=['POST'])
        self.router.add_api_route('/sessions/{sid}/start', self.start, methods=['POST'])
        self.router.add_api_route('/sessions/{sid}', self.status, methods=['GET'])
        self.router.add_api_route('/sessions/{sid}', self.delete, methods=['DELETE'])

    async def create(self, engine: Literal['mock', 'flashhead'] = Form(...),
                     portrait: UploadFile = File(...), audio: UploadFile = File(...),
                     mock_delay: float = Form(.04, ge=0, le=5),
                     authorization: str | None = Header(default=None)):
        self.authorize(authorization)
        async with self.lock:
            if len(self.entries) >= 4:
                raise HTTPException(429, 'Maximum four avatar sessions; stop a session first')
            if engine == 'flashhead' and any(kind == 'flashhead' and not worker.closed
                                             for worker, _, kind in self.entries.values()):
                raise HTTPException(409, 'One FlashHead session is already reserved; stop it first')
            directory = None
            try:
                pcm = await asyncio.to_thread(decode_wav, await audio.read(MAX_WAV_BYTES + 1))
                image_data = await portrait.read(8 * 1024 * 1024 + 1)
                if len(image_data) > 8 * 1024 * 1024:
                    raise ValueError('Portrait exceeds 8 MiB')
                root = Path(os.environ.get('AVATAR_MEDIA_DIR', str(RUNTIME / 'avatar'))).resolve()
                root.mkdir(parents=True, mode=0o700, exist_ok=True)
                directory = tempfile.TemporaryDirectory(prefix='session-', dir=root)
                path = Path(directory.name)
                # Decode and re-encode to strip metadata and reject corrupt content.
                await asyncio.to_thread(self.save_portrait, image_data, path / 'portrait.png')
                write_wav(path / 'audio.wav', pcm)
                source = EngineInput(path / 'portrait.png', path / 'audio.wav', pcm)
                config = AvatarConfig(mock_delay=mock_delay,
                    engine_url=os.environ.get('AUDIOCPP_URL', 'http://127.0.0.1:8081'),
                    model_id=os.environ.get('AUDIOCPP_MODEL_ID', 'flashhead'),
                    manage_model=os.environ.get('AUDIOCPP_MANAGE_MODEL', '0') == '1')
                sid = secrets.token_hex(12)
                room = 'avatar-' + sid
                model = MockEngine(config.mock_delay) if engine == 'mock' else FlashHeadEngine(config)
                publisher = LiveKitPublisher(f"ws://127.0.0.1:{self.network['signal_port']}", self.token(room, 'avatar-source', True, True))
                worker = AvatarWorker(model, publisher, source, config.queue_frames, directory.cleanup)
                self.entries[sid] = (worker, time.monotonic(), engine)
                return dict(session_id=sid, token=self.token(room, 'browser-' + sid, False), network=self.network)
            except (ValueError, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
                if directory:
                    directory.cleanup()
                raise HTTPException(422, str(exc)) from exc
            except BaseException:
                if directory:
                    directory.cleanup()
                raise

    @staticmethod
    def save_portrait(data, target):
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in ('PNG', 'JPEG', 'BMP') or not (32 <= image.width <= 4096 and 32 <= image.height <= 4096):
                raise ValueError('Portrait must be a PNG/JPEG/BMP with dimensions 32–4096')
            image.convert('RGB').save(target)

    def lookup(self, sid):
        if sid not in self.entries:
            raise HTTPException(404, 'Avatar session expired; create another')
        worker, _, kind = self.entries[sid]
        self.entries[sid] = (worker, time.monotonic(), kind)
        return worker

    async def start(self, sid: str, authorization: str | None = Header(default=None)):
        self.authorize(authorization)
        async with self.lock:
            worker = self.lookup(sid)
            try:
                worker.start()
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
            return worker.diagnostics()

    async def status(self, sid: str, authorization: str | None = Header(default=None)):
        self.authorize(authorization)
        async with self.lock:
            return self.lookup(sid).diagnostics()

    async def delete(self, sid: str, authorization: str | None = Header(default=None)):
        self.authorize(authorization)
        async with self.lock:
            entry = self.entries.get(sid)
            if entry:
                # Keep the GPU reservation until teardown has completed.
                await entry[0].close()
                self.entries.pop(sid, None)
        return {'status': 'closed'}

    async def reap(self):
        async with self.lock:
            for sid, (worker, last, _) in list(self.entries.items()):
                if time.monotonic() - last > 90:
                    await worker.close()
                    self.entries.pop(sid, None)

    async def close(self):
        await asyncio.gather(*(worker.close() for worker, _, _ in self.entries.values()), return_exceptions=True)
        self.entries.clear()
