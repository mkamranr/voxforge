"""The local translator: the ``mt`` engine behind the ``Translator`` protocol.

This is the bottom of ADR-019's chain, the part that must always work. It
chooses a model by direction -- Opus-MT is one model per pair -- and asks the
engine to load it, so switching a dub from German to French is a reload, not a
restart.

Two questions are answered separately because they are asked at different
times. :meth:`EngineTranslator.covers` is cheap and runs at stage 1, so a dub
into a language nothing installed can produce is refused in the first second.
:meth:`EngineTranslator.translate` runs at stage 6, segment by segment.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from voxforge_core.engines.manifest import EngineManifest
from voxforge_core.engines.protocol import Method
from voxforge_core.engines.supervisor import EngineProcess
from voxforge_core.models.catalog import ModelSpec, models_for_engine
from voxforge_core.models.manager import ModelManager

__all__ = ["EngineTranslator", "primary_subtag"]

#: Translation is quick, but a long segment on a slow CPU with beam search is
#: not instant, and the first load of a pair converts it (about two seconds,
#: more on a small machine).
_TIMEOUT_SECONDS = 300.0


def primary_subtag(tag: str) -> str:
    """``en-US`` -> ``en``. Opus-MT pairs are keyed by the primary subtag."""
    return tag.strip().lower().replace("_", "-").split("-")[0]


class EngineTranslator:
    """Translates through the ``mt`` engine, one segment per call."""

    def __init__(
        self,
        *,
        models: ModelManager,
        manifest: EngineManifest,
        repo_root: Path,
        process_factory: Callable[[EngineManifest, Path], EngineProcess] | None = None,
    ) -> None:
        """Wire the collaborators. The engine process starts on first use."""
        self.models = models
        self.manifest = manifest
        self.repo_root = repo_root
        self._factory = process_factory or (
            lambda manifest, root: EngineProcess(manifest, repo_root=root)
        )
        self._process: EngineProcess | None = None

    # -- which directions exist ------------------------------------------------

    def _pairs(self) -> tuple[ModelSpec, ...]:
        return models_for_engine(self.manifest.id)

    def model_for(self, source: str, target: str) -> ModelSpec | None:
        """The catalog entry for ``source`` -> ``target``, installed or not."""
        key = f"{primary_subtag(source)}-{primary_subtag(target)}"
        return next((spec for spec in self._pairs() if spec.key == key), None)

    def installed_directions(self) -> list[str]:
        """Every direction that can be translated right now, e.g. ``en-de``."""
        return [spec.key for spec in self._pairs() if self.models.is_installed(spec)]

    def covers(self, source: str | None, target: str) -> str | None:
        """Why ``source`` -> ``target`` cannot be translated, or None if it can.

        With the source unknown -- it is detected at stage 4 -- the question
        is whether *any* installed model translates into ``target``. That
        catches the common mistake early without guessing the source.
        """
        installed = self.installed_directions()
        wanted_target = primary_subtag(target)
        if source and primary_subtag(source) == wanted_target:
            # Nothing to translate. Dubbing into the source language is odd but
            # legitimate -- a re-voicing -- and needs no model.
            return None
        if source:
            spec = self.model_for(source, target)
            if spec is None:
                return (
                    f"no translation model exists for {primary_subtag(source)} to "
                    f"{wanted_target}. Available directions: "
                    f"{', '.join(s.key for s in self._pairs()) or 'none'}."
                )
            if spec.key not in installed:
                return (
                    f"the {spec.key} translation model ({spec.display_name}) is "
                    f"not installed. Install it with: voxforge models install "
                    f"{spec.engine_id} {spec.key}"
                )
            return None
        if not any(key.endswith(f"-{wanted_target}") for key in installed):
            return (
                f"no installed translation model translates into {wanted_target}. "
                f"Installed directions: {', '.join(installed) or 'none'}."
            )
        return None

    # -- translating -------------------------------------------------------------

    def _engine(self) -> EngineProcess:
        if self._process is None:
            self._process = self._factory(self.manifest, self.repo_root)
        if not self._process.running:
            self._process.start()
        return self._process

    def translate(self, text: str, source: str | None, target: str) -> str:
        """Translate ``text`` from ``source`` into ``target``.

        Raises ``ValueError`` when the source language is unknown: Opus-MT has
        no detection, and guessing a direction would produce confident text in
        the wrong language. The dub job passes the language transcription
        detected, so in practice this means a transcript with no language.
        """
        if not source:
            raise ValueError(
                "the source language is unknown, so no translation model can be "
                "chosen. Set the source language and run the dub again.",
            )
        if primary_subtag(source) == primary_subtag(target):
            return text
        problem = self.covers(source, target)
        if problem is not None:
            raise LookupError(problem)
        spec = self.model_for(source, target)
        if spec is None:  # pragma: no cover - covers() said it exists
            raise LookupError(f"no translation model for {source} to {target}")

        installed = self.models.require(spec)
        engine = self._engine()
        loaded = engine.call(Method.LOAD, {"model_dir": str(installed.directory)})
        if loaded.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not load {spec.key}: "
                f"{loaded.error_code}: {loaded.error_message}"
            )

        response = engine.call(
            Method.TRANSLATE, {"texts": [text]}, timeout=_TIMEOUT_SECONDS
        )
        if response.failed:
            raise RuntimeError(
                f"{self.manifest.id} could not translate: "
                f"{response.error_code}: {response.error_message}"
            )
        texts = response.result.get("texts")
        if not isinstance(texts, list) or len(texts) != 1:
            raise RuntimeError(f"{self.manifest.id} returned {texts!r} for one text")
        return str(texts[0])

    def close(self) -> None:
        """Stop the engine, if one was started."""
        if self._process is not None:
            self._process.stop()
            self._process = None
