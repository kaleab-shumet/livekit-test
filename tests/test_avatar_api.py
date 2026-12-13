import asyncio
import io
import tempfile
import time
import unittest
from unittest.mock import patch
from fastapi import FastAPI, HTTPException
from PIL import Image
import httpx
from backend.avatar_api import AvatarSessions
from test_avatar import FakePublisher, wav_bytes


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.env = patch.dict('os.environ', {'AVATAR_MEDIA_DIR': self.directory.name})
        self.env.start()
        def authorize(value):
            if value != 'Bearer secret': raise HTTPException(401, 'Invalid credential')
        self.sessions = AvatarSessions(authorize, lambda *args: 'test-token', {'signal_port': 7880})
        self.app = FastAPI(); self.app.include_router(self.sessions.router)
        self.client = httpx.AsyncClient(base_url='http://app', transport=httpx.ASGITransport(app=self.app),
                                       headers={'Authorization':'Bearer secret'})
        self.publisher = patch('backend.avatar_api.LiveKitPublisher', lambda *args: FakePublisher())
        self.publisher.start()
        out = io.BytesIO(); Image.new('RGB', (32, 32)).save(out, format='PNG'); self.portrait = out.getvalue()

    async def asyncTearDown(self):
        await self.sessions.close(); await self.client.aclose()
        self.publisher.stop(); self.env.stop(); self.directory.cleanup()

    async def create(self, engine='mock', portrait=None):
        return await self.client.post('/api/avatar/sessions', data={'engine':engine,'mock_delay':'0'},
            files={'portrait':('portrait.png', self.portrait if portrait is None else portrait, 'image/png'),
                   'audio':('speech.wav', wav_bytes(), 'audio/wav')})

    async def test_complete_api_lifecycle_and_cleanup(self):
        response = await self.create(); self.assertEqual(response.status_code, 200, response.text)
        sid = response.json()['session_id']; base = '/api/avatar/sessions/' + sid
        worker = self.sessions.entries[sid][0]
        self.assertTrue(worker.source.portrait.exists())
        self.assertEqual((await self.client.post(base + '/start')).status_code, 200)
        self.assertEqual((await self.client.post(base + '/start')).status_code, 409)
        await worker.task
        state = (await self.client.get(base)).json()
        self.assertEqual(state['status'], 'completed', state)
        self.assertFalse(worker.source.portrait.exists())
        self.assertEqual((await self.client.delete(base)).status_code, 200)
        self.assertEqual((await self.client.get(base)).status_code, 404)

    async def test_gpu_admission_cancellation_and_reap(self):
        first = await self.create('flashhead'); self.assertEqual(first.status_code, 200)
        self.assertEqual((await self.create('flashhead')).status_code, 409)
        sid = first.json()['session_id']; worker, _, kind = self.sessions.entries[sid]
        self.sessions.entries[sid] = (worker, time.monotonic() - 91, kind)
        await self.sessions.reap()
        self.assertTrue(worker.closed)
        self.assertFalse(worker.source.portrait.exists())
        self.assertEqual((await self.create('flashhead')).status_code, 200)

    async def test_invalid_upload_and_authentication(self):
        self.assertEqual((await self.create(portrait=b'invalid')).status_code, 422)
        self.assertEqual(self.sessions.entries, {})
        self.client.headers['Authorization'] = 'Bearer wrong'
        self.assertEqual((await self.create()).status_code, 401)
        self.assertEqual(self.sessions.entries, {})

    async def test_session_limit_and_stop_before_start(self):
        for _ in range(4): self.assertEqual((await self.create()).status_code, 200)
        self.assertEqual((await self.create()).status_code, 429)
        sid = next(iter(self.sessions.entries)); worker = self.sessions.entries[sid][0]
        await self.client.delete('/api/avatar/sessions/' + sid)
        self.assertTrue(worker.closed)
        self.assertFalse(worker.source.wav.exists())
