import asyncio
import math
import time


class Synchronizer:
    """Rebase the wall clock on underflow; never skip or reorder source frames."""
    def __init__(self, clock=time.monotonic, sleep=asyncio.sleep):
        self.clock, self.sleep = clock, sleep
        self.next_deadline = None
        self.next_pts = 0.0
        self.stall_seconds = 0.0

    async def schedule(self, frame):
        if (not math.isfinite(frame.pts) or not math.isfinite(frame.duration)
                or frame.duration <= 0 or abs(frame.pts - self.next_pts) > 1e-5):
            raise ValueError('Video timestamps are missing, unordered or discontinuous')
        now = self.clock()
        deadline = now if self.next_deadline is None else self.next_deadline
        self.stall_seconds += max(0, now - deadline)
        deadline = max(now, deadline)
        await self.sleep(max(0, deadline - now))
        self.next_pts = frame.pts + frame.duration
        self.next_deadline = deadline + frame.duration
        return deadline
