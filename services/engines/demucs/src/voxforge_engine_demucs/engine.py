"""Demucs separation, wrapped so the worker loop stays about the protocol.

One call splits a mixture into the two stems a dub needs: ``vocals``, which is
transcribed and replaced, and ``bed`` -- everything else, summed -- which is
mixed back under the new voice (spec §3's background preservation).

PyTorch and Demucs are imported when a model is loaded, so the separation
logic is testable without either.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from voxforge_engine_demucs.audio import Audio, read_wav, write_wav

__all__ = ["DemucsEngine", "Model", "load_demucs"]


class Model(Protocol):
    """A loaded separation model."""

    @property
    def sample_rate(self) -> int:
        """The rate the model was trained at; input must match it."""
        ...

    @property
    def channels(self) -> int:
        """Channels the model expects."""
        ...

    def separate(self, mixture: Audio, shifts: int) -> dict[str, Audio]:
        """Stems by name, each shaped like ``mixture``."""
        ...


@dataclass
class _DemucsModel:
    model: Any
    threads: int

    @property
    def sample_rate(self) -> int:
        return int(self.model.samplerate)

    @property
    def channels(self) -> int:
        return int(self.model.audio_channels)

    def separate(self, mixture: Audio, shifts: int) -> dict[str, Audio]:
        import torch
        from demucs.apply import apply_model

        if self.threads > 0:
            torch.set_num_threads(self.threads)
        wav = torch.from_numpy(mixture)
        # The normalisation demucs' own CLI applies, so results match it.
        reference = wav.mean(0)
        mean, std = reference.mean(), reference.std() + 1e-8
        with torch.inference_mode():
            stems = apply_model(
                self.model,
                ((wav - mean) / std)[None],
                shifts=shifts,
                split=True,
                overlap=0.25,
                device="cpu",
                progress=False,
            )[0]
        stems = stems * std + mean
        return {
            name: stems[index].numpy().astype(np.float32)
            for index, name in enumerate(self.model.sources)
        }


def load_demucs(checkpoint: Path, threads: int) -> Model:
    """Load a Demucs checkpoint file.

    ``weights_only=False`` because a Demucs checkpoint pickles the model class
    and its arguments, which PyTorch's restricted loader refuses. That makes
    the file executable in effect, which is acceptable here for one reason:
    the model cache only installs it after checking its SHA-256 against the
    catalog, so the bytes are the ones Meta published.
    """
    import torch
    from demucs.states import load_model

    package = torch.load(checkpoint, map_location="cpu", weights_only=False)
    model = load_model(package)
    model.eval()
    return _DemucsModel(model, threads)


Loader = Callable[[Path, int], Model]


class DemucsEngine:
    """One loaded separation model, kept warm between requests."""

    def __init__(self, loader: Loader = load_demucs) -> None:
        """Create an engine with nothing loaded."""
        self._loader = loader
        self._model: Model | None = None
        self._checkpoint: Path | None = None

    @property
    def loaded(self) -> bool:
        """Whether a model is in memory."""
        return self._model is not None

    def load(self, model_dir: Path, *, threads: int = 0) -> str:
        """Load the single checkpoint in ``model_dir``. Reloading is free."""
        checkpoints = sorted(model_dir.glob("*.th")) if model_dir.is_dir() else []
        if len(checkpoints) != 1:
            raise FileNotFoundError(
                f"expected one Demucs checkpoint in {model_dir}, "
                f"found {len(checkpoints)}"
            )
        if self._model is not None and self._checkpoint == checkpoints[0]:
            return model_dir.name
        self._model = self._loader(checkpoints[0], threads)
        self._checkpoint = checkpoints[0]
        return model_dir.name

    def unload(self) -> None:
        """Free the model."""
        self._model = None
        self._checkpoint = None

    def separate(
        self, audio_path: Path, vocals_path: Path, bed_path: Path, *, shifts: int = 1
    ) -> dict[str, Any]:
        """Split ``audio_path`` into a vocals stem and a bed of everything else."""
        if self._model is None:
            raise RuntimeError("no model is loaded")
        if shifts < 1:
            raise ValueError("shifts must be at least 1")
        if not audio_path.is_file():
            raise FileNotFoundError(f"audio not found: {audio_path}")

        mixture, rate = read_wav(audio_path)
        if rate != self._model.sample_rate:
            raise ValueError(
                f"{audio_path.name} is {rate} Hz; this model needs "
                f"{self._model.sample_rate} Hz"
            )
        if mixture.shape[0] == 1 and self._model.channels == 2:
            mixture = np.repeat(mixture, 2, axis=0)

        stems = self._model.separate(mixture, shifts)
        if "vocals" not in stems:
            raise RuntimeError(f"the model produced no vocals stem: {sorted(stems)}")
        bed = np.zeros_like(mixture)
        for name, stem in stems.items():
            if name != "vocals":
                bed = bed + stem

        write_wav(vocals_path, stems["vocals"], rate)
        write_wav(bed_path, bed, rate)
        return {
            "duration_s": mixture.shape[1] / rate,
            "sample_rate": rate,
            "stems": sorted(stems),
        }
