"""Bounded file input and deterministic resampling; no GPU or RTC imports."""
import io
import wave
import numpy as np
from .types import Audio

MAX_WAV_BYTES = 24 * 1024 * 1024
MAX_DURATION = 60


def decode_wav(data: bytes) -> Audio:
    if len(data) > MAX_WAV_BYTES:
        raise ValueError('WAV exceeds 24 MiB')
    try:
        with wave.open(io.BytesIO(data), 'rb') as wav:
            rate, channels, count = wav.getframerate(), wav.getnchannels(), wav.getnframes()
            if wav.getsampwidth() != 2 or wav.getcomptype() != 'NONE':
                raise ValueError('Use an uncompressed 16-bit PCM WAV')
            if not 8000 <= rate <= 192000 or channels not in (1, 2):
                raise ValueError('WAV must be mono/stereo at 8–192 kHz')
            if count <= 0 or count / rate > MAX_DURATION:
                raise ValueError('WAV must contain between 0 and 60 seconds of audio')
            raw = wav.readframes(count)
            if len(raw) != count * channels * 2:
                raise ValueError('Truncated WAV data')
    except (wave.Error, EOFError) as exc:
        raise ValueError('Invalid PCM WAV') from exc
    samples = np.frombuffer(raw, dtype='<i2').reshape(-1, channels).astype(np.float64).mean(axis=1)
    if rate != 16000:
        # Windowed-sinc polyphase resampling suppresses aliases when downsampling.
        from scipy.signal import resample_poly
        from math import gcd
        factor = gcd(rate, 16000)
        samples = resample_poly(samples, 16000 // factor, rate // factor)
    return Audio(np.clip(np.rint(samples), -32768, 32767).astype('<i2').tobytes())


def write_wav(path, audio: Audio):
    with wave.open(str(path), 'wb') as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(audio.sample_rate)
        wav.writeframes(audio.pcm)


class AudioBuffer:
    """A bounded prerecorded buffer with sample-accurate timestamp slicing."""
    def __init__(self, audio: Audio):
        self.audio = audio
        self.position = 0

    @property
    def remaining_duration(self):
        return self.audio.duration - self.position / self.audio.sample_rate

    def until(self, pts: float) -> bytes:
        end = min(len(self.audio.pcm) // 2, max(self.position, round(pts * self.audio.sample_rate)))
        result = self.audio.pcm[self.position * 2:end * 2]
        self.position = end
        return result
