from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Audio:
    """Signed little-endian 16-bit mono PCM, normalized to 16 kHz."""
    pcm: bytes
    sample_rate: int = 16000

    @property
    def duration(self):
        return len(self.pcm) / (2 * self.sample_rate)


@dataclass(frozen=True)
class VideoFrame:
    data: bytes
    width: int
    height: int
    pts: float
    duration: float = .04
    format: str = 'RGB24'


@dataclass(frozen=True)
class EngineInput:
    portrait: Path
    wav: Path
    audio: Audio


@dataclass(frozen=True)
class AvatarConfig:
    queue_frames: int = 25
    mock_delay: float = .04
    engine_url: str = 'http://127.0.0.1:8081'
    model_id: str = 'flashhead'
    manage_model: bool = False
