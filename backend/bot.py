import asyncio
import logging
import time
import numpy as np
from livekit import rtc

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
        source = rtc.VideoSource(640, 360)
        self.video_source = source
        track = rtc.LocalVideoTrack.create_video_track('moving-test-25fps', source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_CAMERA, simulcast=False)
        options.video_encoding.max_framerate = 25
        options.video_encoding.max_bitrate = 1_500_000
        await self.room.local_participant.publish_track(track, options)
        self.task(self.video(source))

    async def video(self, source):
        y, x = np.indices((360, 640))
        start = time.monotonic()
        while True:
            frame_id = int((time.monotonic() - start) * 25)
            image = np.empty((360, 640, 4), dtype=np.uint8)
            image[:, :, 0] = (x + frame_id * 4) % 256
            image[:, :, 1] = (y + frame_id * 2) % 256
            image[:, :, 2] = ((x // 40 + y // 40 + frame_id // 10) % 2) * 180
            image[:, :, 3] = 255
            left = (frame_id * 6) % 580
            image[140:200, left:left + 60, :3] = 255
            source.capture_frame(rtc.VideoFrame(640, 360, rtc.VideoBufferType.RGBA, image.tobytes()))
            self.video_frames += 1
            await asyncio.sleep(max(0, start + (frame_id + 1) / 25 - time.monotonic()))

    async def echo(self, track, identity):
        source = rtc.AudioSource(48000, 1)
        stream = rtc.AudioStream(track, sample_rate=48000, num_channels=1, capacity=50)
        local = rtc.LocalAudioTrack.create_audio_track('echo-' + identity, source)
        publication = None
        try:
            publication = await self.room.local_participant.publish_track(local, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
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
