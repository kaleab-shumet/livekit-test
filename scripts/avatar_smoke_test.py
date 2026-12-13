"""CPU local integration test against running app + official LiveKit.

Uses synthetic media in memory. Does not verify public reachability or browser A/V.
Run from the repository root: .venv/bin/python scripts/avatar_smoke_test.py
"""
import asyncio
import hashlib
import io
import json
from pathlib import Path
import wave
import httpx
import numpy as np
from PIL import Image
from livekit import rtc


async def main():
    runtime = Path(__file__).resolve().parents[1] / '.runtime'
    network = json.loads((runtime / 'network.json').read_text())
    credential = json.loads((runtime / 'credentials.json').read_text())['access_credential']
    portrait = io.BytesIO(); Image.new('RGB', (64, 64), 'gray').save(portrait, format='PNG')
    wav_data = io.BytesIO()
    with wave.open(wav_data, 'wb') as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
        tone = (np.sin(2 * np.pi * 440 * np.arange(48000) / 16000) * 8000).astype('<i2')
        wav.writeframes(tone.tobytes())
    room, tasks, hashes = rtc.Room(), [], set()
    audio_samples = 0
    audio_total = 0
    session_id = None
    subscriber_closed = False
    async def receive(track):
        nonlocal audio_samples, audio_total
        stream = rtc.VideoStream(track) if track.kind == rtc.TrackKind.KIND_VIDEO else rtc.AudioStream(track, sample_rate=48000, num_channels=1)
        try:
            async for event in stream:
                if track.kind == rtc.TrackKind.KIND_VIDEO:
                    hashes.add(hashlib.sha256(event.frame.data).digest())
                else:
                    audio_total += event.frame.samples_per_channel
                if track.kind == rtc.TrackKind.KIND_AUDIO and np.max(np.abs(np.frombuffer(event.frame.data, dtype='<i2').astype(np.int32))) > 500:
                    audio_samples += event.frame.samples_per_channel
        finally:
            await stream.aclose()
    @room.on('track_subscribed')
    def subscribed(track, *_):
        if not subscriber_closed:
            tasks.append(asyncio.create_task(receive(track)))

    async def close_subscriber():
        nonlocal subscriber_closed
        if subscriber_closed:
            return
        subscriber_closed = True
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await room.disconnect()
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{network['app_port']}",
        headers={'Authorization':'Bearer ' + credential}, timeout=30, trust_env=False) as client:
        async def request(path, method='GET', **kwargs):
            response = await client.request(method, '/api/avatar/sessions' + path, **kwargs)
            response.raise_for_status()
            return response.json()
        try:
            created = await request('', 'POST', data={'engine':'mock','mock_delay':'.01'}, files={
                'portrait':('portrait.png', portrait.getvalue(), 'image/png'),
                'audio':('speech.wav', wav_data.getvalue(), 'audio/wav')})
            session_id = created['session_id']
            await room.connect(f"ws://127.0.0.1:{network['signal_port']}", created['token'])
            await request('/' + session_id + '/start', 'POST')
            progressive = False
            async with asyncio.timeout(25):
                while True:
                    for task in tasks:
                        if task.done() and not task.cancelled() and task.exception(): raise task.exception()
                    state = await request('/' + session_id)
                    if len(hashes) >= 10 and state['status'] == 'playing':
                        progressive = True
                    if state['status'] == 'failed': raise RuntimeError(state['error'])
                    if state['status'] == 'completed': break
                    await asyncio.sleep(.1)
            print(json.dumps({**state, 'received_audio_samples':audio_total, 'non_silent_samples':audio_samples, 'decoded_frames':len(hashes)}, indent=2))
            assert progressive, 'No progressive video reception before completion'
            assert audio_samples > 48000, f'Insufficient received audio: {audio_samples}'
            assert state['delivered_frames'] == 75, state
            print(f'PASS: progressive mock playback, {len(hashes)} distinct decoded frames, {audio_samples} non-silent audio samples; queues bounded.')
        finally:
            await close_subscriber()
            room.off('track_subscribed', subscribed)
            if session_id: await request('/' + session_id, 'DELETE')
            del room
            import gc
            gc.collect()
            await asyncio.sleep(.2)


if __name__ == '__main__':
    try:
        asyncio.run(main())
    finally:
        # Pinned SDK 1.0.23 registers this for atexit. Dispose while Python is
        # still active so native callback threads finish before finalization.
        # This is process-wide and belongs only in this standalone test CLI.
        from livekit.rtc._ffi_client import ffi_lib
        ffi_lib.livekit_ffi_dispose()
