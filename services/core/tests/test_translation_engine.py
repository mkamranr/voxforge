"""The local translator: choosing a direction, and talking to the mt engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from voxforge_core.engines.manifest import Capabilities, EngineManifest
from voxforge_core.engines.protocol import Method, Response
from voxforge_core.models.catalog import ModelSpec
from voxforge_core.models.manager import InstalledModel
from voxforge_core.translation.engine import EngineTranslator, primary_subtag

MANIFEST = EngineManifest(
    id="opusmt",
    kind="mt",
    languages=("model-dependent",),
    supports=Capabilities(),
    devices=("cpu",),
    platforms=("linux-x86_64",),
    license="MIT",
)


@dataclass
class FakeModels:
    installed: set[str] = field(default_factory=set)

    def is_installed(self, spec: ModelSpec) -> bool:
        return spec.key in self.installed

    def require(self, spec: ModelSpec) -> InstalledModel:
        assert spec.key in self.installed
        directory = Path("/data/models/installed/opusmt") / spec.key
        return InstalledModel(
            engine_id=spec.engine_id,
            key=spec.key,
            directory=directory,
            primary_path=directory / spec.primary_file.filename,
            size_bytes=spec.total_bytes,
            license=spec.license,
        )


@dataclass
class FakeProcess:
    """Records calls; translates by tagging the text with the loaded pair."""

    running: bool = False
    starts: int = 0
    stopped: bool = False
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    loaded: str = ""
    fail: str = ""

    def start(self) -> None:
        self.running = True
        self.starts += 1

    def stop(self) -> None:
        self.running = False
        self.stopped = True

    def call(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> Response:
        params = params or {}
        self.calls.append((method, params))
        if method == self.fail:
            return Response(
                id=1, ok=False, error_code="engine_error", error_message="x"
            )
        if method == Method.LOAD:
            self.loaded = Path(params["model_dir"]).name
            return Response(id=1, ok=True, result={"model": self.loaded})
        if method == Method.TRANSLATE:
            texts = [f"[{self.loaded}] {t}" for t in params["texts"]]
            return Response(id=2, ok=True, result={"texts": texts})
        raise AssertionError(method)


def _translator(
    installed: set[str], process: FakeProcess | None = None
) -> tuple[EngineTranslator, FakeProcess]:
    fake = process or FakeProcess()
    translator = EngineTranslator(
        models=FakeModels(installed),  # type: ignore[arg-type]
        manifest=MANIFEST,
        repo_root=Path(),
        process_factory=lambda _manifest, _root: fake,  # type: ignore[arg-type,return-value]
    )
    return translator, fake


class TestPrimarySubtag:
    @pytest.mark.parametrize(
        ("tag", "expected"), [("en", "en"), ("en-US", "en"), ("DE_at", "de")]
    )
    def test_reduces_a_tag_to_its_language(self, tag: str, expected: str) -> None:
        assert primary_subtag(tag) == expected


class TestCovers:
    def test_an_installed_direction_is_covered(self) -> None:
        translator, _ = _translator({"en-de"})
        assert translator.covers("en-US", "de") is None

    def test_a_known_but_uninstalled_direction_says_what_to_install(self) -> None:
        translator, _ = _translator(set())
        reason = translator.covers("en", "fr")
        assert reason is not None
        assert "en-fr" in reason
        assert "voxforge models install opusmt en-fr" in reason

    def test_an_unknown_direction_lists_what_exists(self) -> None:
        translator, _ = _translator({"en-de"})
        reason = translator.covers("ja", "de")
        assert reason is not None
        assert "ja to de" in reason
        assert "en-de" in reason

    def test_with_the_source_unknown_any_model_into_the_target_will_do(self) -> None:
        translator, _ = _translator({"en-de"})
        assert translator.covers(None, "de") is None
        reason = translator.covers(None, "fr")
        assert reason is not None
        assert "into fr" in reason

    def test_the_same_language_needs_no_model(self) -> None:
        translator, _ = _translator(set())
        assert translator.covers("en", "en-GB") is None


class TestTranslate:
    def test_loads_the_direction_then_translates(self) -> None:
        translator, process = _translator({"en-de"})

        assert translator.translate("hello", "en", "de") == "[en-de] hello"
        assert [method for method, _ in process.calls] == [
            Method.LOAD,
            Method.TRANSLATE,
        ]
        assert process.calls[0][1]["model_dir"].endswith("en-de")

    def test_switching_direction_loads_the_other_pair(self) -> None:
        translator, _ = _translator({"en-de", "en-fr"})

        translator.translate("hello", "en", "de")

        assert translator.translate("hello", "en", "fr") == "[en-fr] hello"

    def test_the_engine_starts_once(self) -> None:
        translator, process = _translator({"en-de"})

        translator.translate("a", "en", "de")
        translator.translate("b", "en", "de")

        assert process.starts == 1

    def test_an_unknown_source_is_refused_rather_than_guessed(self) -> None:
        translator, process = _translator({"en-de"})

        with pytest.raises(ValueError, match="source language is unknown"):
            translator.translate("hello", None, "de")
        assert process.calls == []

    def test_a_missing_model_is_reported_before_the_engine_starts(self) -> None:
        translator, process = _translator(set())

        with pytest.raises(LookupError, match="not installed"):
            translator.translate("hello", "en", "de")
        assert process.starts == 0

    def test_the_same_language_passes_through(self) -> None:
        translator, process = _translator(set())

        assert translator.translate("hello", "en", "en") == "hello"
        assert process.starts == 0

    @pytest.mark.parametrize("method", [Method.LOAD, Method.TRANSLATE])
    def test_an_engine_failure_names_the_engine(self, method: str) -> None:
        translator, _ = _translator({"en-de"}, FakeProcess(fail=method))

        with pytest.raises(RuntimeError, match="opusmt could not"):
            translator.translate("hello", "en", "de")

    def test_close_stops_the_engine(self) -> None:
        translator, process = _translator({"en-de"})
        translator.translate("hello", "en", "de")

        translator.close()

        assert process.stopped
