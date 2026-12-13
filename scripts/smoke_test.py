"""Local integration test; intentionally does not claim public reachability."""
import asyncio
import hashlib
import json
from pathlib import Path
import sys
import urllib.request
import numpy as np
from livekit import rtc

ROOT = Path(__file__).resolve().parents[1]
network = json.loads((ROOT / '.runtime/network.json').read_text())
credentials = json.loads((ROOT / '.runtime/credentials.json').read_text())

def request(path, method, data=None):
    req = urllib.request.Request(f"http://127.0.0.1:{network['app_port']}/api/{path}",
        method=method, data=json.dumps(data).encode() if data is not None else None,
        headers={'Authorization':'Bearer ' + credentials['access_credential'], 'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=35) as response:
        return json.load(response)

async def main():
    session = await asyncio.to_thread(request, 'token', 'POST', {'mode':'microphone'})
    room = rtc.Room()
    hashes = set()
    audio_samples = 0
    tasks = []
    async def receive_video(track):
        stream = rtc.VideoStream(track)
        try:
            async for event in stream:
                hashes.add(hashlib.sha256(event.frame.data).digest())
        finally:
            await stream.aclose()
    async def receive_audio(track):
        nonlocal audio_samples
        stream = rtc.AudioStream(track, sample_rate=48000, num_channels=1)
        try:
            async for event in stream:
                data = np.frombuffer(event.frame.data, dtype=np.int16)
                if np.max(np.abs(data.astype(np.int32))) > 500:
                    audio_samples += len(data)
        finally:
            await stream.aclose()
    @room.on('track_subscribed')
    def subscribed(track, publication, participant):
        tasks.append(asyncio.create_task(receive_video(track) if track.kind == rtc.TrackKind.KIND_VIDEO else receive_audio(track)))
    source = rtc.AudioSource(48000, 1)
    async def tone():
        offset = 0
        while True:
            samples = (np.sin(2 * np.pi * 440 * (np.arange(480) + offset) / 48000) * 8000).astype(np.int16)
            await source.capture_frame(rtc.AudioFrame(samples.tobytes(), 48000, 1, 480))
            offset += 480
    try:
        await room.connect(f"ws://127.0.0.1:{network['signal_port']}", session['token'])
        track = rtc.LocalAudioTrack.create_audio_track('smoke-tone', source)
        await room.local_participant.publish_track(track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        tasks.append(asyncio.create_task(tone()))
        async def wait_for_media():
            while len(hashes) < 10 or audio_samples < 48000:
                for task in tasks:
                    if task.done() and not task.cancelled() and task.exception():
                        raise task.exception()
                await asyncio.sleep(.1)
        await asyncio.wait_for(wait_for_media(), 25)
        print(f'PASS: {len(hashes)} distinct video frames and {audio_samples} echoed audio samples. Local plumbing only; test public UDP in a browser.')
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await room.disconnect()
        await source.aclose()
        await asyncio.to_thread(request, 'session/' + session['session_id'], 'DELETE')

if __name__ == '__main__':
    try:
        asyncio.run(main())
    except Exception as exc:
        print(f'FAIL: {type(exc).__name__}: {exc}', file=sys.stderr)
        sys.exit(1)
