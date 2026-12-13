import asyncio
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import wave
import httpx
import numpy as np
from avatar.audio_buffer import AudioBuffer, decode_wav, write_wav
from avatar.flashhead import FlashHeadEngine, stream_frames
from avatar.mock import MockEngine, synthetic_frame
from avatar.synchronizer import Synchronizer
from avatar.types import Audio, AvatarConfig, EngineInput, VideoFrame
from avatar.worker import AvatarWorker

FIXTURE = Path(__file__).parent / 'fixtures' / 'flashhead.sse'


def wav_bytes(rate=16000, channels=1, duration=.12):
    out = io.BytesIO()
    with wave.open(out, 'wb') as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(np.full((round(rate * duration), channels), 1000, dtype='<i2').tobytes())
    return out.getvalue()


def source(duration=.12):
    return EngineInput(Path('/private/portrait.png'), Path('/private/speech.wav'), Audio(bytes(round(duration * 16000) * 2)))


async def chunks(data, size=7):
    for i in range(0, len(data), size):
        yield data[i:i + size]


class FakePublisher:
    def __init__(self):
        self.frames = []
        self.pcm = bytearray()
        self.closed = self.drained = False
        self.audio_buffer_seconds = 0

    async def connect(self): pass
    async def prepare(self, frame): pass
    async def video(self, frame, deadline): self.frames.append((frame.pts, deadline))
    async def audio(self, pcm):
        assert len(pcm) <= 640, 'Audio exceeds 20 ms'
        self.pcm.extend(pcm)
    async def drain(self): self.drained = True
    async def close(self): self.closed = True


class AudioTests(unittest.TestCase):
    def test_resample_stereo_exact_slices_and_round_trip(self):
        audio = decode_wav(wav_bytes(48000, 2))
        self.assertAlmostEqual(audio.duration, .12)
        buffer = AudioBuffer(audio)
        self.assertEqual(b''.join(buffer.until(t) for t in (.04, .08, .12, 1)), audio.pcm)
        self.assertEqual(buffer.remaining_duration, 0)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'normalized.wav'
            write_wav(path, audio)
            self.assertEqual(decode_wav(path.read_bytes()), audio)

    def test_reject_corrupt_truncated_and_long_audio(self):
        for data in (b'invalid', wav_bytes()[:-10], wav_bytes(duration=60.01)):
            with self.subTest(length=len(data)), self.assertRaises(ValueError): decode_wav(data)

    def test_downsampling_suppresses_aliasing(self):
        values = (20000 * np.sin(2 * np.pi * 12000 * np.arange(4800) / 48000)).astype('<i2')
        out = io.BytesIO()
        with wave.open(out, 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(48000); wav.writeframes(values.tobytes())
        result = np.frombuffer(decode_wav(out.getvalue()).pcm, dtype='<i2')
        self.assertLess(float(np.std(result[100:-100])), 100)


class SchedulingTests(unittest.IsolatedAsyncioTestCase):
    async def test_order_and_underflow_rebase(self):
        now = [10.0]
        async def sleep(seconds): now[0] += seconds
        sync = Synchronizer(lambda: now[0], sleep)
        frame = lambda pts: VideoFrame(b'123', 1, 1, pts)
        self.assertEqual(await sync.schedule(frame(0)), 10)
        self.assertEqual(await sync.schedule(frame(.04)), 10.04)
        now[0] = 12
        self.assertEqual(await sync.schedule(frame(.08)), 12)
        self.assertAlmostEqual(sync.stall_seconds, 1.92)
        for pts in (.08, .16):
            with self.assertRaises(ValueError): await sync.schedule(frame(pts))

    async def test_mock_worker_complete_and_idempotent_cleanup(self):
        model, publisher, cleanup = MockEngine(0), FakePublisher(), []
        worker = AvatarWorker(model, publisher, source(), queue_frames=1, cleanup=lambda: cleanup.append(True))
        worker.start()
        with self.assertRaises(ValueError): worker.start()
        await asyncio.wait_for(worker.task, 2)
        self.assertEqual(worker.state, 'completed', worker.error)
        self.assertEqual([pts for pts, _ in publisher.frames], [0, .04, .08])
        self.assertEqual(len(publisher.pcm), len(worker.source.audio.pcm))
        self.assertTrue(publisher.drained and publisher.closed and model.closed)
        self.assertEqual(worker.queue.qsize(), 0)
        self.assertIsNotNone(worker.diagnostics()['time_to_first_generated_frame_ms'])
        # FakePublisher.drain returns immediately rather than playing the final
        # 20 ms chunk. Residual drift may be up to that chunk's duration.
        self.assertLessEqual(abs(worker.diagnostics()['av_drift_ms']), 20)
        await worker.close()
        self.assertEqual(cleanup, [True])

    async def test_slow_engine_does_not_run_audio_ahead(self):
        worker = AvatarWorker(MockEngine(.08), FakePublisher(), source())
        worker.start(); await asyncio.wait_for(worker.task, 2)
        self.assertEqual(worker.state, 'completed')
        deadlines = [deadline for _, deadline in worker.publisher.frames]
        self.assertGreaterEqual(deadlines[1] - deadlines[0], .07)
        self.assertGreater(worker.sync.stall_seconds, .04)
        self.assertEqual(len(worker.publisher.pcm), len(worker.source.audio.pcm))

    async def test_cancel_during_generation_and_before_start(self):
        for started in (True, False):
            model, publisher = MockEngine(1), FakePublisher()
            worker = AvatarWorker(model, publisher, source())
            if started: worker.start(); await asyncio.sleep(.01)
            await asyncio.wait_for(worker.close(), 1)
            self.assertEqual(worker.state, 'cancelled')
            self.assertTrue(model.closed and publisher.closed)
            self.assertTrue(worker.producer is None or worker.producer.done())

    async def test_backpressure_and_failure_cleanup(self):
        entered = asyncio.Event()
        class Blocked(FakePublisher):
            async def video(self, frame, deadline): entered.set(); await asyncio.Event().wait()
        worker = AvatarWorker(MockEngine(0), Blocked(), source(2), queue_frames=2)
        worker.start(); await entered.wait(); await asyncio.sleep(.03)
        self.assertEqual(worker.queue.qsize(), 2)
        self.assertLessEqual(worker.generated, 4)
        await asyncio.wait_for(worker.close(), 1)
        self.assertTrue(worker.publisher.closed)
        class Failed(MockEngine):
            async def frames(self):
                yield VideoFrame(b'123', 1, 1, 0)
                raise RuntimeError('GPU failed')
        worker = AvatarWorker(Failed(0), FakePublisher(), source())
        worker.start(); await asyncio.wait_for(worker.task, 1)
        self.assertEqual(worker.state, 'failed')
        self.assertIn('GPU failed', worker.error)
        self.assertTrue(worker.publisher.closed and worker.engine.closed)

    async def test_empty_engine_is_failure(self):
        class Empty(MockEngine):
            async def frames(self):
                if False: yield
        worker = AvatarWorker(Empty(0), FakePublisher(), source())
        worker.start(); await asyncio.wait_for(worker.task, 1)
        self.assertEqual(worker.state, 'failed')

    async def test_final_padding_trimmed(self):
        worker = AvatarWorker(MockEngine(0), FakePublisher(), source(.055))
        worker.start(); await asyncio.wait_for(worker.task, 1)
        self.assertEqual(worker.state, 'completed')
        self.assertEqual(len(worker.publisher.pcm), 1760)

    async def test_synthetic_generator_reused(self):
        model = MockEngine(0); await model.initialize(source(.04))
        frames = [frame async for frame in model.frames()]
        self.assertEqual(frames[0].data, synthetic_frame(0))
        self.assertEqual(len(frames[0].data), 640 * 360 * 4)
        await model.close()


class FlashHeadTests(unittest.IsolatedAsyncioTestCase):
    async def test_fixture_fragmented_lf_and_crlf(self):
        for data in (FIXTURE.read_bytes(), FIXTURE.read_bytes().replace(b'\n', b'\r\n')):
            frames = [frame async for frame in stream_frames(chunks(data, 1))]
            self.assertEqual([frame.pts for frame in frames], [0, .04, .08])
            self.assertEqual([frame.data for frame in frames], [b'\xff\0\0', b'\0\xff\0', b'\0\0\xff'])

    async def test_truncation_error_order_payload_and_bound(self):
        data = FIXTURE.read_bytes()
        bad = [data.split(b'data: {"type":"task.stream.done"')[0], b'data: [DONE]\n\n',
               b'data: {"type":"error","error":{"message":"OOM"}}\n\n',
               data.replace(b'"chunk_index":"1"', b'"chunk_index":"0"'),
               data.replace(b'/wAAAP8A', b'!!!!AP8A'), data.replace(b'"width":"1"', b'"width":"9999"'),
               data.replace(b'"frames":"2"', b'"frames":"3"'), data[:-10]]
        for value in bad:
            with self.subTest(value=value[:50]), self.assertRaises((ValueError, RuntimeError)):
                _ = [frame async for frame in stream_frames(chunks(value))]
        with patch('avatar.flashhead.MAX_MESSAGE_BYTES', 20), self.assertRaisesRegex(ValueError, 'exceeds'):
            _ = [frame async for frame in stream_frames(chunks(data))]

    async def test_adapter_model_reuse_and_schema(self):
        requests = []
        async def handler(request):
            requests.append(request)
            if request.url.path == '/v1/models':
                return httpx.Response(200, json={'data':[{'id':'flashhead','family':'soulx_flashhead','mode':'streaming','loaded':True}]})
            self.assertEqual(request.url.path, '/v1/tasks/stream')
            body = json.loads(request.content)
            self.assertTrue(body['include_artifacts']); self.assertEqual(body['stream_format'], 'sse')
            self.assertEqual(body['request']['options']['reference_image_file'], '/private/portrait.png')
            self.assertEqual(body['request']['audio'], '/private/speech.wav')
            return httpx.Response(200, headers={'content-type':'text/event-stream'}, content=FIXTURE.read_bytes())
        client = httpx.AsyncClient(base_url='http://engine', transport=httpx.MockTransport(handler))
        model = FlashHeadEngine(AvatarConfig(manage_model=True), client)
        await model.initialize(source())
        self.assertEqual(len([frame async for frame in model.frames()]), 3)
        self.assertIsNone(model.model_loading_ms)
        self.assertEqual(model.server_ttft_ms, 123.5)
        self.assertEqual(len(requests), 2)
        await model.close(); self.assertTrue(client.is_closed)

    async def test_cold_load_echoes_config_and_times_rpc(self):
        calls = []
        entry = dict(id='flashhead', path='/models/model.gguf', family='soulx_flashhead',
            mode='streaming', task='sfx', loaded=False, session_options={'soulx_flashhead.exec_plan':'{}'})
        def handler(request):
            calls.append(request.url.path)
            if request.url.path == '/v1/models': return httpx.Response(200, json={'data':[entry]})
            self.assertEqual(json.loads(request.content)['session_options'], entry['session_options'])
            return httpx.Response(200, json={'loaded':True})
        client = httpx.AsyncClient(base_url='http://engine', transport=httpx.MockTransport(handler))
        model = FlashHeadEngine(AvatarConfig(manage_model=True), client)
        await model.initialize(source())
        self.assertEqual(calls, ['/v1/models', '/v1/models/load'])
        self.assertIsNotNone(model.model_loading_ms)
        await model.close()

class TeardownTests(unittest.IsolatedAsyncioTestCase):
    async def test_cancel_during_teardown_still_waits_for_resources(self):
        entered, released, cleaned = asyncio.Event(), asyncio.Event(), []
        class SlowClose(MockEngine):
            async def close(self):
                entered.set(); await released.wait(); await super().close()
        worker = AvatarWorker(SlowClose(0), FakePublisher(), source(.04), cleanup=lambda: cleaned.append(True))
        worker.start(); await asyncio.wait_for(entered.wait(), 1)
        stopping = asyncio.create_task(worker.close())
        await asyncio.sleep(.01)
        self.assertFalse(stopping.done())
        released.set(); await asyncio.wait_for(stopping, 1)
        self.assertTrue(worker.closed and worker.engine.closed and worker.publisher.closed)
        self.assertEqual(cleaned, [True])

    async def test_flashhead_progressive_delivery_and_stream_cancellation(self):
        closed = []
        gate = asyncio.Event()
        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield FIXTURE.read_bytes().split(b'\n\n')[0] + b'\n\n'
                await gate.wait()
                raise AssertionError('Cancelled stream read further')
            async def aclose(self): closed.append(True)
        def handler(request):
            if request.url.path == '/v1/models':
                return httpx.Response(200, json={'data':[dict(id='flashhead',family='soulx_flashhead',mode='streaming',loaded=True)]})
            return httpx.Response(200, headers={'content-type':'text/event-stream'}, stream=Stream())
        client = httpx.AsyncClient(base_url='http://engine', transport=httpx.MockTransport(handler))
        model = FlashHeadEngine(AvatarConfig(), client)
        await model.initialize(source())
        iterator = model.frames()
        first = await asyncio.wait_for(anext(iterator), 1)
        self.assertEqual(first.pts, 0)
        self.assertEqual((await anext(iterator)).pts, .04)
        pending = asyncio.create_task(anext(iterator))
        await asyncio.sleep(.01); pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
        await iterator.aclose(); await model.close()
        self.assertTrue(closed and client.is_closed)
