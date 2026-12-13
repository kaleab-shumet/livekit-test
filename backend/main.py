import asyncio
from contextlib import asynccontextmanager
from datetime import timedelta
import json
import logging
import secrets
import time
from typing import Literal
from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import JSONResponse
from backend.avatar_api import AvatarSessions
from pydantic import BaseModel
from livekit import api, rtc
from backend.bot import TestParticipant
from backend.config import ROOT, RUNTIME

logging.basicConfig(level=logging.INFO)
credentials = json.loads((RUNTIME / 'credentials.json').read_text())
network = json.loads((RUNTIME / 'network.json').read_text())
sessions = {}
lock = asyncio.Lock()

def authorize(authorization):
    expected = 'Bearer ' + credentials['access_credential']
    if not secrets.compare_digest((authorization or '').encode(), expected.encode()):
        raise HTTPException(401, 'Invalid test access credential')

def token(room, identity, publish, bot=False):
    return (api.AccessToken(credentials['api_key'], credentials['api_secret'])
            .with_identity(identity).with_ttl(timedelta(minutes=5))
            .with_grants(api.VideoGrants(room_join=True, room=room, can_subscribe=True,
                can_publish=publish, can_publish_data=False,
                can_publish_sources=['camera', 'microphone'] if bot else (['microphone'] if publish else [])))
            .to_jwt())

async def reap():
    while True:
        await asyncio.sleep(10)
        async with lock:
            expired = [sid for sid, (_, last) in sessions.items() if time.monotonic() - last > 90]
            bots = [sessions.pop(sid)[0] for sid in expired]
        await avatar_sessions.reap()
        for bot in bots:
            try:
                await bot.close()
            except Exception:
                logging.exception('Failed to clean up expired participant')

@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(reap())
    yield
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await avatar_sessions.close()
    await asyncio.gather(*(bot.close() for bot, _ in sessions.values()), return_exceptions=True)

app = FastAPI(lifespan=lifespan)

@app.middleware('http')
async def private_api_responses(request, call_next):
    if request.url.path.startswith('/api/avatar/'):
        try:
            authorize(request.headers.get('authorization'))
        except HTTPException as exc:
            return JSONResponse({'detail': exc.detail}, status_code=exc.status_code, headers={'Cache-Control': 'no-store'})
        if request.method == 'POST' and request.url.path == '/api/avatar/sessions':
            length = request.headers.get('content-length', '')
            if not length.isdecimal():
                return JSONResponse({'detail': 'Content-Length required for uploads'}, status_code=411, headers={'Cache-Control': 'no-store'})
            if int(length) > 34 * 1024 * 1024:
                return JSONResponse({'detail': 'Upload exceeds 34 MiB'}, status_code=413, headers={'Cache-Control': 'no-store'})
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response

class Join(BaseModel):
    mode: Literal['receive', 'microphone'] = 'receive'

@app.get('/api/health')
async def health():
    return {'status': 'ok'}

@app.post('/api/token')
async def join(body: Join, authorization: str | None = Header(default=None)):
    authorize(authorization)
    async with lock:
        if len(sessions) >= 4:
            raise HTTPException(429, 'Maximum four active test sessions; disconnect one or wait 90 seconds')
        sid = secrets.token_hex(12)
        room = 'connectivity-' + sid
        bot = TestParticipant()
        try:
            await asyncio.wait_for(bot.connect(f"ws://127.0.0.1:{network['signal_port']}", token(room, 'test-source', True, True)), 25)
        except Exception as exc:
            await bot.close()
            logging.exception('Test participant could not connect')
            raise HTTPException(503, 'Server participant failed; inspect backend and LiveKit logs') from exc
        sessions[sid] = (bot, time.monotonic())
    return dict(session_id=sid, token=token(room, 'browser-' + sid, body.mode == 'microphone'), network=network)

@app.get('/api/session/{sid}')
async def status(sid: str, authorization: str | None = Header(default=None)):
    authorize(authorization)
    async with lock:
        if sid not in sessions:
            raise HTTPException(404, 'Session expired; reconnect')
        bot, _ = sessions[sid]
        sessions[sid] = (bot, time.monotonic())
        return dict(connection=rtc.ConnectionState.Name(bot.room.connection_state), microphone_rms=bot.mic_rms,
                    audio_frames=bot.audio_frames, video_frames=bot.video_frames, error=bot.error)

@app.delete('/api/session/{sid}')
async def leave(sid: str, authorization: str | None = Header(default=None)):
    authorize(authorization)
    async with lock:
        entry = sessions.pop(sid, None)
    if entry:
        await entry[0].close()
    return {'status': 'closed'}

avatar_sessions = AvatarSessions(authorize, token, network)
app.include_router(avatar_sessions.router)

app.mount('/', StaticFiles(directory=ROOT / 'frontend' / 'dist', html=True), name='frontend')
