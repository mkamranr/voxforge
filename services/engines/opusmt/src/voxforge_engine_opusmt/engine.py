"""Opus-MT translation, wrapped so the worker loop stays about the protocol.

Nothing here knows about JSON or stdin, as in the other engines. CTranslate2
and SentencePiece are imported when a model is loaded rather than at import
time, so the loop and the preparation logic are testable in an environment
that has neither.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from voxforge_engine_opusmt.prepare import (
    Converter,
    PreparedModel,
    convert_marian,
    prepare_model,
)

__all__ = ["Backend", "OpusMtEngine", "load_ctranslate2"]


class Backend(Protocol):
    """A loaded model that maps tokenised sentences to tokenised sentences."""

    def encode(self, text: str) -> list[str]:
        """Source text to source pieces."""
        ...

    def translate(self, batch: list[list[str]], beam_size: int) -> list[list[str]]:
        """Source pieces to target pieces, one hypothesis per sentence."""
        ...

    def decode(self, pieces: list[str]) -> str:
        """Target pieces to target text."""
        ...


class _Ct2Backend:
    """The real backend: CTranslate2 for the model, SentencePiece either side."""

    def __init__(self, model: PreparedModel, threads: int) -> None:
        import ctranslate2
        import sentencepiece

        self._translator: Any = ctranslate2.Translator(
            str(model.directory),
            device="cpu",
            compute_type="int8",
            inter_threads=1,
            intra_threads=threads,
        )
        self._source: Any = sentencepiece.SentencePieceProcessor(
            model_file=str(model.source_spm)
        )
        self._target: Any = sentencepiece.SentencePieceProcessor(
            model_file=str(model.target_spm)
        )

    def encode(self, text: str) -> list[str]:
        return list(self._source.encode(text, out_type=str))

    def translate(self, batch: list[list[str]], beam_size: int) -> list[list[str]]:
        results = self._translator.translate_batch(batch, beam_size=beam_size)
        return [list(result.hypotheses[0]) for result in results]

    def decode(self, pieces: list[str]) -> str:
        return str(self._target.decode(pieces))


def load_ctranslate2(model: PreparedModel, threads: int) -> Backend:
    """Load ``model`` with the real runtime."""
    return _Ct2Backend(model, threads)


BackendLoader = Callable[[PreparedModel, int], Backend]


class OpusMtEngine:
    """One loaded language pair.

    Kept warm between requests. A dub translates segment by segment, and
    reloading for each one would cost more than the translation.
    """

    def __init__(
        self,
        loader: BackendLoader = load_ctranslate2,
        converter: Converter = convert_marian,
    ) -> None:
        """Create an engine with nothing loaded."""
        self._loader = loader
        self._converter = converter
        self._backend: Backend | None = None
        self._model_dir: Path | None = None

    @property
    def loaded(self) -> bool:
        """Whether a pair is in memory."""
        return self._backend is not None

    def load(self, model_dir: Path, *, threads: int = 0) -> str:
        """Load the pair installed at ``model_dir``, converting it first if needed.

        Reloading the loaded directory is a no-op, so a defensive ``load``
        before every call costs nothing. ``threads=0`` lets CTranslate2 choose.
        """
        if self._backend is not None and self._model_dir == model_dir:
            return model_dir.name
        if not model_dir.is_dir():
            raise FileNotFoundError(f"model directory not found: {model_dir}")

        prepared = prepare_model(model_dir, self._converter)
        self._backend = self._loader(prepared, threads)
        self._model_dir = model_dir
        return model_dir.name

    def unload(self) -> None:
        """Free the loaded pair."""
        self._backend = None
        self._model_dir = None

    def translate(self, texts: list[str], *, beam_size: int = 4) -> list[str]:
        """Translate each of ``texts``. Blank input stays blank.

        Blank lines are not sent to the model: Marian models asked to
        translate nothing tend to produce something, and an invented line in
        a dub is worse than a silent one.
        """
        if self._backend is None:
            raise RuntimeError("no model is loaded")
        if beam_size < 1:
            raise ValueError("beam_size must be at least 1")

        positions = [i for i, text in enumerate(texts) if text.strip()]
        out = [""] * len(texts)
        if not positions:
            return out

        backend = self._backend
        batch = [backend.encode(texts[i].strip()) for i in positions]
        for i, pieces in zip(
            positions, backend.translate(batch, beam_size), strict=True
        ):
            out[i] = backend.decode(pieces).strip()
        return out
