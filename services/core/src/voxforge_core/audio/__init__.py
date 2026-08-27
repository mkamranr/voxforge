"""Audio handling: WAV, watermarking, segmentation, provenance."""

from voxforge_core.audio.segmentation import ends_with_abbreviation, split_sentences
from voxforge_core.audio.watermark import (
    DEFAULT_THRESHOLD,
    SCHEME,
    WatermarkResult,
    detect,
    embed,
)
from voxforge_core.audio.wav import AudioBuffer, read_wav, write_wav

__all__ = [
    "DEFAULT_THRESHOLD",
    "SCHEME",
    "AudioBuffer",
    "WatermarkResult",
    "detect",
    "embed",
    "ends_with_abbreviation",
    "read_wav",
    "split_sentences",
    "write_wav",
]
