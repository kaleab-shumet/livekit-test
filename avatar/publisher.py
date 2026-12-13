"""The only avatar module coupled to LiveKit."""
from livekit import rtc


async def publish_video_track(room, width, height, name='avatar-video'):
    source = rtc.VideoSource(width, height)
    try:
        track = rtc.LocalVideoTrack.create_video_track(name, source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_CAMERA, simulcast=False)
        options.video_encoding.max_framerate = 25
        options.video_encoding.max_bitrate = 1_500_000
        publication = await room.local_participant.publish_track(track, options)
        return source, publication
    except BaseException:
        await source.aclose()
        raise


async def publish_audio_track(room, rate, name, queue_size_ms=1000):
    source = rtc.AudioSource(rate, 1, queue_size_ms=queue_size_ms)
    try:
        track = rtc.LocalAudioTrack.create_audio_track(name, source)
        publication = await room.local_participant.publish_track(track,
            rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        return source, publication
    except BaseException:
        await source.aclose()
        raise


class LiveKitPublisher:
    def __init__(self, url, token):
        self.url, self.token = url, token
        self.room = rtc.Room()
        self.video_source = None
        self.audio_source = None
        self.dimensions = None

    async def connect(self):
        await self.room.connect(self.url, self.token)
        self.audio_source, _ = await publish_audio_track(self.room, 16000, 'avatar-audio', queue_size_ms=80)

    @property
    def audio_buffer_seconds(self):
        return self.audio_source.queued_duration if self.audio_source else 0.0

    async def prepare(self, frame):
        dimensions = (frame.width, frame.height)
        if self.video_source is None:
            self.video_source, _ = await publish_video_track(self.room, *dimensions)
            self.dimensions = dimensions
        if dimensions != self.dimensions or frame.format not in ('RGB24', 'RGBA'):
            raise ValueError('Inconsistent video format')

    async def video(self, frame, deadline):
        dimensions = (frame.width, frame.height)
        expected = frame.width * frame.height * (3 if frame.format == 'RGB24' else 4)
        if len(frame.data) != expected:
            raise ValueError('Invalid video frame size')
        kind = rtc.VideoBufferType.RGB24 if frame.format == 'RGB24' else rtc.VideoBufferType.RGBA
        self.video_source.capture_frame(rtc.VideoFrame(*dimensions, kind, frame.data), timestamp_us=int(deadline * 1_000_000))

    async def audio(self, pcm):
        if pcm:
            await self.audio_source.capture_frame(rtc.AudioFrame(pcm, 16000, 1, len(pcm) // 2))

    async def drain(self):
        if self.audio_source:
            await self.audio_source.wait_for_playout()

    async def close(self):
        try:
            if self.audio_source:
                self.audio_source.clear_queue()
            await self.room.disconnect()
        finally:
            if self.audio_source:
                await self.audio_source.aclose()
                self.audio_source = None
            if self.video_source:
                await self.video_source.aclose()
                self.video_source = None
