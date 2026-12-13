from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from .types import EngineInput, VideoFrame


class AvatarEngine(ABC):
    """File-driven Phase 1 contract. No transport or model-specific types.

    initialize may prepare/reuse a model; frames progressively generates one clip.
    Cancellation must close the iterator followed by close. Live PCM is future work.
    """
    model_loading_ms: float | None = None
    server_ttft_ms: float | None = None

    @abstractmethod
    async def initialize(self, source: EngineInput): ...

    @abstractmethod
    def frames(self) -> AsyncIterator[VideoFrame]: ...

    async def interrupt(self):
        await self.close()

    @abstractmethod
    async def close(self): ...
