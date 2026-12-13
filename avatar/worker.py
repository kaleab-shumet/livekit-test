import asyncio
from contextlib import aclosing
import time
from .audio_buffer import AudioBuffer
from .synchronizer import Synchronizer


class AvatarWorker:
    """One clip; bounded producer/consumer and cancellation-safe ownership."""
    def __init__(self, engine, publisher, source, queue_frames=25, cleanup=lambda: None):
        if not 1 <= queue_frames <= 25:
            raise ValueError('Frame queue must hold 1–25 frames')
        self.engine, self.publisher, self.source = engine, publisher, source
        self.queue = asyncio.Queue(maxsize=queue_frames)
        self.cleanup = cleanup
        self.task = None
        self.producer = None
        self.state = 'ready'
        self.error = None
        self.generated = self.delivered = 0
        self.first_frame_ms = None
        self.generation_started = self.generation_ended = self.playback_started = self.playback_ended = None
        self.audio_playhead = self.video_pts = 0.0
        self.video_deadline = None
        self.video_duration = 0.0
        self.sync = Synchronizer()
        self.closed = False
        self.release_task = None

    def start(self):
        if self.state != 'ready':
            raise ValueError('Session can only be started once')
        self.state = 'starting'
        self.task = asyncio.create_task(self.run())

    async def produce(self):
        self.generation_started = time.monotonic()
        try:
            async with aclosing(self.engine.frames()) as frames:
                async for frame in frames:
                    if self.first_frame_ms is None:
                        self.first_frame_ms = (time.monotonic() - self.generation_started) * 1000
                    self.generated += 1
                    # FlashHead pads the final block. Do not play past the WAV.
                    if frame.pts < self.source.audio.duration:
                        await self.queue.put(frame)
        finally:
            self.generation_ended = time.monotonic()

    async def run(self):
        audio = AudioBuffer(self.source.audio)
        try:
            await self.engine.initialize(self.source)
            await self.publisher.connect()
            self.state = 'generating'
            self.producer = asyncio.create_task(self.produce())
            while True:
                # Race against producer completion: no sentinel deadlocks when full
                # or a producer fails while the consumer is awaiting a frame.
                getter = asyncio.create_task(self.queue.get())
                try:
                    done, _ = await asyncio.wait((getter, self.producer), return_when=asyncio.FIRST_COMPLETED)
                    if self.producer in done:
                        self.producer.result()  # Propagate failures even with queued frames.
                        if not getter.done() and self.queue.empty():
                            break
                    frame = await getter
                finally:
                    if not getter.done():
                        getter.cancel()
                    await asyncio.gather(getter, return_exceptions=True)
                await self.publisher.prepare(frame)
                deadline = await self.sync.schedule(frame)
                if self.playback_started is None:
                    self.playback_started = time.monotonic()
                self.state = 'playing'
                await self.publisher.video(frame, deadline)
                self.delivered += 1
                self.video_pts = frame.pts
                self.video_deadline = deadline
                self.video_duration = min(frame.duration, self.source.audio.duration - frame.pts)
                pcm = audio.until(frame.pts + frame.duration)
                # Cap SDK submissions to 20 ms, align their start to video deadline.
                for offset in range(0, len(pcm), 640):
                    await asyncio.sleep(max(0, deadline + offset / 32000 - time.monotonic()))
                    part = pcm[offset:offset + 640]
                    await self.publisher.audio(part)
                    self.audio_playhead += len(part) / 32000
            if self.delivered == 0 or audio.remaining_duration > 1 / 16000:
                raise RuntimeError('Engine ended before providing video for the complete audio clip')
            await self.publisher.drain()
            self.state = 'completed'
        except asyncio.CancelledError:
            self.state = 'cancelled'
            raise
        except Exception as exc:
            self.error = f'{type(exc).__name__}: {exc}'
            self.state = 'failed'
        finally:
            self.playback_ended = time.monotonic()
            if self.producer:
                self.producer.cancel()
                await asyncio.gather(self.producer, return_exceptions=True)
            await self.release()

    async def release(self):
        if self.release_task is None:
            self.release_task = asyncio.create_task(self._release())
        # A concurrent Stop must not cancel teardown that has already started.
        await asyncio.shield(self.release_task)

    async def _release(self):
        try:
            results = await asyncio.gather(self.engine.close(), self.publisher.close(), return_exceptions=True)
            for result in results:
                if isinstance(result, BaseException):
                    self.error = self.error or f'Cleanup failed: {result}'
                    self.state = 'failed'
        finally:
            try:
                self.cleanup()
            except Exception as exc:
                self.error = self.error or f'Upload cleanup failed: {exc}'
                self.state = 'failed'
            finally:
                self.closed = True
                while not self.queue.empty():
                    self.queue.get_nowait()

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        else:
            self.state = 'cancelled'
        await self.release()

    def diagnostics(self):
        now = time.monotonic()
        generation_seconds = ((self.generation_ended or now) - self.generation_started) if self.generation_started else 0
        playback_seconds = ((self.playback_ended or now) - self.playback_started) if self.playback_started else 0
        audio_buffer = self.publisher.audio_buffer_seconds
        video_playhead = self.video_pts + min(self.video_duration, max(0, now - self.video_deadline)) if self.video_deadline is not None else 0
        return dict(status=self.state, error=self.error, model_loading_ms=self.engine.model_loading_ms,
            time_to_first_generated_frame_ms=self.first_frame_ms, server_ttft_ms=self.engine.server_ttft_ms,
            generation_fps=self.generated / generation_seconds if generation_seconds > 0 else None,
            delivered_fps=self.delivered / playback_seconds if playback_seconds > 0 else None,
            generated_frames=self.generated, delivered_frames=self.delivered,
            video_buffer_seconds=self.queue.qsize() / 25, audio_buffer_seconds=audio_buffer,
            av_drift_ms=(self.audio_playhead - audio_buffer - video_playhead) * 1000 if self.delivered else None,
            stall_seconds=self.sync.stall_seconds)
