"""Voice activity detection on 16 kHz mono PCM16.

`SileroVAD` runs the Silero v6 ONNX model bundled with faster-whisper: one call per
512-sample window (32 ms), with 64 samples of context from the previous window and LSTM
state (h, c) carried across calls. The ONNX session is shared process-wide (sessions are
thread-safe for run()); the streaming state is per instance, i.e. per interview.

Hysteresis (as Silero recommends): speech starts at prob >= threshold and continues while
prob >= threshold - 0.15, so a word's quieter tail isn't chopped into silence.

`EnergyVAD` is a deterministic RMS-threshold detector for tests and for running without
the speech extras installed.
"""

from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np

SAMPLE_RATE = 16_000


class VAD(Protocol):
    frame_samples: int

    def is_speech(self, frame: np.ndarray) -> bool: ...


@lru_cache
def _silero_session() -> Any:
    import faster_whisper
    import onnxruntime

    path = Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx"
    opts = onnxruntime.SessionOptions()
    opts.inter_op_num_threads = 1
    opts.intra_op_num_threads = 1
    opts.log_severity_level = 4
    return onnxruntime.InferenceSession(
        str(path), providers=["CPUExecutionProvider"], sess_options=opts
    )


class SileroVAD:
    frame_samples = 512
    _context = 64

    def __init__(self, threshold: float = 0.5) -> None:
        self.threshold = threshold
        self.session = _silero_session()
        self.h = np.zeros((1, 1, 128), dtype=np.float32)
        self.c = np.zeros((1, 1, 128), dtype=np.float32)
        self.prev = np.zeros(self._context, dtype=np.float32)
        self.speaking = False
        self.last_prob = 0.0

    def is_speech(self, frame: np.ndarray) -> bool:
        x = np.concatenate([self.prev, frame]).reshape(1, -1).astype(np.float32)
        out, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.prev = frame[-self._context :]
        self.last_prob = float(np.asarray(out).reshape(-1)[0])
        cutoff = self.threshold - 0.15 if self.speaking else self.threshold
        self.speaking = self.last_prob >= cutoff
        return self.speaking


class EnergyVAD:
    frame_samples = 320  # 20 ms

    def __init__(self, threshold: float = 0.02) -> None:
        self.threshold = threshold

    def is_speech(self, frame: np.ndarray) -> bool:
        return float(np.sqrt(np.mean(frame**2))) >= self.threshold


class FrameSplitter:
    """Re-frames arbitrary PCM16 byte chunks into the VAD's fixed window size."""

    def __init__(self, vad: VAD) -> None:
        self.vad = vad
        self.pending = np.zeros(0, dtype=np.float32)
        self.frame_ms = 1000 * vad.frame_samples / SAMPLE_RATE

    def push(self, pcm16: bytes) -> Iterator[bool]:
        """Yields one speech/silence decision per complete window."""
        samples = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        self.pending = np.concatenate([self.pending, samples])
        n = self.vad.frame_samples
        while len(self.pending) >= n:
            frame, self.pending = self.pending[:n], self.pending[n:]
            yield self.vad.is_speech(frame)
