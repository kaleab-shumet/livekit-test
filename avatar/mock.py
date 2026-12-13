import asyncio
import math
from functools import lru_cache
import time
import numpy as np
from .engine import AvatarEngine
from .types import VideoFrame


@lru_cache(maxsize=1)
def coordinates():
    return np.indices((360, 640))


def synthetic_frame(frame_id: int) -> bytes:
    """Original connectivity-test RGBA pattern, shared by both modes."""
    y, x = coordinates()
    image = np.empty((360, 640, 4), dtype=np.uint8)
    image[:, :, 0] = (x + frame_id * 4) % 256
    image[:, :, 1] = (y + frame_id * 2) % 256
    image[:, :, 2] = ((x // 40 + y // 40 + frame_id // 10) % 2) * 180
    image[:, :, 3] = 255
    left = (frame_id * 6) % 580
    image[140:200, left:left + 60, :3] = 255
    return image.tobytes()


class MockEngine(AvatarEngine):
    def __init__(self, delay=.04):
        if not 0 <= delay <= 5:
            raise ValueError('Mock delay must be between 0 and 5 seconds')
        self.delay = delay
        self.closed = False
        self.source = None

    async def initialize(self, source):
        started = time.monotonic()
        self.source = source
        self.model_loading_ms = (time.monotonic() - started) * 1000

    async def frames(self):
        if self.source is None or self.closed:
            raise RuntimeError('Mock engine is not initialized')
        for index in range(math.ceil(self.source.audio.duration * 25)):
            await asyncio.sleep(self.delay)
            if self.closed:
                return
            yield VideoFrame(synthetic_frame(index), 640, 360, index / 25, format='RGBA')

    async def close(self):
        self.closed = True
        self.source = None
