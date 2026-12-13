import asyncio
import logging
import time
import numpy as np
from livekit import rtc
from avatar.mock import synthetic_frame
from avatar.publisher import publish_video_track, publish_audio_track

log = logging.getLogger('test-participant')

class TestParticipant:
    def __init__(self):
        self.room = rtc.Room()
        self.tasks = set()
        self.echoes = {}
        self.mic_rms = 0.0
        self.audio_frames = 0
        self.video_frames = 0
        self.error = None
        self.video_source = None
        self.closing = False

    def task(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        def done(t):
            self.tasks.discard(t)
            if not t.cancelled() and t.exception():
                self.error = str(t.exception())
                log.error('Participant task failed: %s', t.exception())
        task.add_done_callback(done)
        return task

    async def connect(self, url, token):
        @self.room.on('track_subscribed')
        def subscribed(track, publication, participant):
            if not self.closing and track.kind == rtc.TrackKind.KIND_AUDIO:
                self.echoes[publication.sid] = self.task(self.echo(track, participant.identity))

        @self.room.on('track_unsubscribed')
        def unsubscribed(track, publication, participant):
            task = self.echoes.pop(publication.sid, None)
            if task:
                task.cancel()
        await self.room.connect(url, token)
        source, _ = await publish_video_track(self.room, 640, 360, 'moving-test-25fps')
        self.video_source = source
        self.task(self.video(source))

    async def video(self, source):
        start = time.monotonic()
        while True:
            frame_id = int((time.monotonic() - start) * 25)
            source.capture_frame(rtc.VideoFrame(640, 360, rtc.VideoBufferType.RGBA, synthetic_frame(frame_id)))
            self.video_frames += 1
            await asyncio.sleep(max(0, start + (frame_id + 1) / 25 - time.monotonic()))

    async def echo(self, track, identity):
        source = None
        stream = rtc.AudioStream(track, sample_rate=48000, num_channels=1, capacity=50)
        publication = None
        try:
            source, publication = await publish_audio_track(self.room, 48000, 'echo-' + identity)
            async for event in stream:
                samples = np.frombuffer(event.frame.data, dtype=np.int16).astype(np.float32) / 32768
                self.mic_rms = float(np.sqrt(np.mean(samples * samples)))
                self.audio_frames += 1
                await source.capture_frame(event.frame)
        finally:
            self.mic_rms = 0
            try:
                await stream.aclose()
                if publication and self.room.isconnected():
                    await self.room.local_participant.unpublish_track(publication.sid)
            finally:
                if source:
                    await source.aclose()

    async def close(self):
        self.closing = True
        tasks = list(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        try:
            await self.room.disconnect()
        finally:
            if self.video_source:
                await self.video_source.aclose()
                self.video_source = None
