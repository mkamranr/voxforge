"""Capability manifests and engine selection.

Spec section 5 is emphatic that the orchestrator "never silently substitutes".
Most of these tests are about refusing correctly, and about the refusal saying
something the user can act on.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from voxforge_core.engines.manifest import (
    Capabilities,
    EngineManifest,
    ManifestError,
    current_platform_tag,
    load_manifest,
)
from voxforge_core.engines.registry import (
    EngineRegistry,
    EngineRequest,
    NoSuitableEngineError,
)

HERE = Path(__file__).resolve()
REPO_ROOT = HERE.parents[3]

#: A real tag that is not this machine's. A fixed one fails on the host it
#: names: "linux-x86_64" on the Linux runner, "windows-x86_64" on Windows.
ELSEWHERE = next(
    tag
    for tag in ("linux-x86_64", "windows-x86_64", "darwin-arm64")
    if tag != current_platform_tag()
)

MINIMAL = """
id: example
kind: tts
languages: [en, de]
devices: [cpu]
platforms: [darwin-x86_64, linux-x86_64]
license: MIT
"""


def write_manifest(directory: Path, body: str) -> Path:
    path = directory / "manifest.yaml"
    path.write_text(body, encoding="utf-8")
    return path


def make(**overrides: object) -> EngineManifest:
    defaults: dict[str, object] = {
        "id": "example",
        "kind": "tts",
        "languages": ("en",),
        "supports": Capabilities(),
        "devices": ("cpu",),
        "platforms": (current_platform_tag(),),
        "license": "MIT",
    }
    defaults.update(overrides)
    return EngineManifest(**defaults)  # type: ignore[arg-type]


class TestLoading:
    def test_loads_a_minimal_manifest(self, tmp_path: Path) -> None:
        manifest = load_manifest(write_manifest(tmp_path, MINIMAL))
        assert manifest.id == "example"
        assert manifest.languages == ("en", "de")
        assert manifest.license == "MIT"

    def test_absent_capabilities_are_false(self, tmp_path: Path) -> None:
        """Absence must never read as "probably yes".

        The orchestrator's job is refusing work an engine cannot do, and a
        manifest that omits a capability is a manifest that does not claim it.
        """
        manifest = load_manifest(write_manifest(tmp_path, MINIMAL))
        assert manifest.supports == Capabilities()

    @pytest.mark.parametrize(
        "missing", ["id", "kind", "languages", "devices", "platforms", "license"]
    )
    def test_a_missing_required_key_is_an_error(
        self, tmp_path: Path, missing: str
    ) -> None:
        # Defaulting a missing field would make the manifest lie about the
        # engine, and every refusal decision is made from it.
        body = "\n".join(
            line
            for line in MINIMAL.strip().splitlines()
            if not line.startswith(missing)
        )
        with pytest.raises(ManifestError, match="missing required keys"):
            load_manifest(write_manifest(tmp_path, body))

    def test_an_unknown_capability_is_an_error(self, tmp_path: Path) -> None:
        # A typo like `word_timestamp` would otherwise read as "not supported"
        # and be invisible.
        body = MINIMAL + "supports:\n  telepathy: true\n"
        with pytest.raises(ManifestError, match="unknown capabilities"):
            load_manifest(write_manifest(tmp_path, body))

    def test_invalid_yaml_names_the_file(self, tmp_path: Path) -> None:
        with pytest.raises(ManifestError, match="invalid YAML"):
            load_manifest(write_manifest(tmp_path, "id: [unclosed\n"))

    def test_a_non_mapping_document_is_an_error(self, tmp_path: Path) -> None:
        with pytest.raises(ManifestError, match="mapping"):
            load_manifest(write_manifest(tmp_path, "- just\n- a\n- list\n"))

    def test_empty_languages_is_an_error(self, tmp_path: Path) -> None:
        body = MINIMAL.replace("languages: [en, de]", "languages: []")
        with pytest.raises(ManifestError, match="non-empty"):
            load_manifest(write_manifest(tmp_path, body))


class TestShippedManifest:
    """The real Piper manifest, not a fixture."""

    def test_it_loads(self) -> None:
        manifest = load_manifest(REPO_ROOT / "services/engines/piper/manifest.yaml")
        assert manifest.id == "piper"
        assert manifest.kind == "tts"

    def test_it_does_not_claim_cloning(self) -> None:
        """The ADR-004 amendment, asserted rather than trusted to documentation.

        If this ever becomes true without a Tier-1 engine behind it, the
        orchestrator would start accepting cloning jobs it cannot do.
        """
        manifest = load_manifest(REPO_ROOT / "services/engines/piper/manifest.yaml")
        assert manifest.supports.cloning is False

    def test_it_runs_on_this_machine(self) -> None:
        # Gap G7: the CPU tier must run on the development machine. If this
        # fails, the platform list and reality have diverged.
        manifest = load_manifest(REPO_ROOT / "services/engines/piper/manifest.yaml")
        assert manifest.runs_here(), f"piper does not declare {current_platform_tag()}"

    def test_its_interpreter_path_is_declared(self) -> None:
        manifest = load_manifest(REPO_ROOT / "services/engines/piper/manifest.yaml")
        assert manifest.interpreter
        assert manifest.worker_module == "voxforge_engine_piper"


class TestShippedWhisperManifest:
    """The real Whisper manifest."""

    @pytest.fixture
    def whisper(self) -> EngineManifest:
        return load_manifest(REPO_ROOT / "services/engines/whisper/manifest.yaml")

    def test_it_is_an_asr_engine(self, whisper: EngineManifest) -> None:
        assert whisper.kind == "asr"

    def test_it_declares_word_timestamps(self, whisper: EngineManifest) -> None:
        """The one place Tier 0 exceeds what spec §5 expected.

        §5 assigns word timestamps to a Tier-1 engine. Tier 0 having them is
        what lets M6's dubbing derive segment timings without a second ASR, so
        it is asserted rather than left as a happy accident.
        """
        assert whisper.supports.word_timestamps is True

    def test_it_does_not_claim_to_stream(self, whisper: EngineManifest) -> None:
        """Live partials are the pipeline's sliding window, not the engine's.

        Declaring streaming here would have the orchestrator promise an engine
        capability that belongs to the layer above it -- and §5 puts a genuinely
        streaming ASR at Tier 1.
        """
        assert whisper.supports.streaming is False

    def test_its_languages_are_model_dependent(self, whisper: EngineManifest) -> None:
        # Multilingual weights cover ~99 languages and the .en weights cover
        # one. A fixed list would be wrong for both.
        assert whisper.language_independent
        assert whisper.speaks("ja")

    def test_it_runs_on_this_machine(self, whisper: EngineManifest) -> None:
        assert whisper.runs_here(), f"whisper does not declare {current_platform_tag()}"


class TestTwoEnginesCoexist:
    """Both shipped engines, registered together.

    This is the case M3 exists to prove: ADR-011 claimed the process boundary
    would let engines with incompatible dependencies coexist, and a second
    engine is the first real test of it.
    """

    @pytest.fixture
    def registry(self) -> EngineRegistry:
        built = EngineRegistry()
        built.discover(REPO_ROOT / "services/engines")
        return built

    def test_both_are_discovered(self, registry: EngineRegistry) -> None:
        assert {manifest.id for manifest in registry.all()} >= {"piper", "whisper"}

    def test_a_tts_request_selects_piper(self, registry: EngineRegistry) -> None:
        assert registry.select(EngineRequest(kind="tts", language="en")).id == "piper"

    def test_an_asr_request_selects_whisper(self, registry: EngineRegistry) -> None:
        assert registry.select(EngineRequest(kind="asr", language="en")).id == "whisper"

    def test_a_word_timestamp_request_finds_the_asr_engine(
        self, registry: EngineRegistry
    ) -> None:
        selected = registry.select(
            EngineRequest(kind="asr", requires=Capabilities(word_timestamps=True))
        )
        assert selected.id == "whisper"

    def test_asking_tts_for_word_timestamps_is_refused_with_a_reason(
        self, registry: EngineRegistry
    ) -> None:
        # Spec §5: never silently substitute. Asking the wrong engine class for
        # a capability must name what was missing, not fall through to the
        # engine that happens to have it.
        with pytest.raises(NoSuitableEngineError) as caught:
            registry.select(
                EngineRequest(kind="tts", requires=Capabilities(word_timestamps=True))
            )
        assert "lacks word_timestamps" in str(caught.value)

    def test_they_declare_different_interpreters(
        self, registry: EngineRegistry
    ) -> None:
        """The isolation, as the manifests describe it.

        Measured separately: the backend has numpy 2.4.6 and no inference
        runtime, Piper has numpy 1.26.4 with onnxruntime 1.16.3, and Whisper
        has numpy 2.4.6 with onnxruntime 1.19.2 and CTranslate2. Two engines
        with incompatible pins of both, which a shared environment could not
        express.
        """
        interpreters = {manifest.interpreter for manifest in registry.all()}
        assert len(interpreters) == len(registry.all())


class TestLanguageMatching:
    @pytest.mark.parametrize(
        ("declared", "requested", "expected"),
        [
            (("en",), "en", True),
            (("en",), "en-GB", True),
            (("en-US",), "en", True),
            (("en", "de"), "de-AT", True),
            (("en",), "fr", False),
            (("en",), "ar", False),
        ],
    )
    def test_matches_on_the_primary_subtag(
        self, declared: tuple[str, ...], requested: str, expected: bool
    ) -> None:
        assert make(languages=declared).speaks(requested) is expected

    def test_model_dependent_accepts_anything(self) -> None:
        # Whisper-class engines take their languages from the loaded weights,
        # so the manifest cannot enumerate them.
        assert make(languages=("model-dependent",)).speaks("ja") is True


class TestSelection:
    def test_selects_a_capable_engine(self) -> None:
        registry = EngineRegistry([make(id="a")])
        assert registry.select(EngineRequest(kind="tts", language="en")).id == "a"

    def test_refuses_rather_than_substituting_a_different_kind(self) -> None:
        registry = EngineRegistry([make(id="asr-only", kind="asr")])
        with pytest.raises(NoSuitableEngineError, match="is a asr engine"):
            registry.select(EngineRequest(kind="tts"))

    def test_refuses_an_unsupported_language_and_says_what_it_speaks(self) -> None:
        registry = EngineRegistry([make(id="english", languages=("en",))])
        with pytest.raises(NoSuitableEngineError) as caught:
            registry.select(EngineRequest(kind="tts", language="ja"))
        assert "does not speak ja" in str(caught.value)
        assert "speaks en" in str(caught.value)

    def test_refuses_a_missing_capability_and_names_it(self) -> None:
        """The central requirement of spec section 5.

        Naming the capability is what makes the refusal actionable: "lacks
        cloning" tells the user what to look for, "unsupported" does not.
        """
        registry = EngineRegistry([make(id="piper")])
        with pytest.raises(NoSuitableEngineError) as caught:
            registry.select(
                EngineRequest(kind="tts", requires=Capabilities(cloning=True))
            )
        assert "lacks cloning" in str(caught.value)
        assert "cloning" in str(caught.value)

    def test_refuses_an_engine_that_cannot_run_here(self) -> None:
        registry = EngineRegistry([make(id="cuda-only", platforms=(ELSEWHERE,))])
        with pytest.raises(NoSuitableEngineError) as caught:
            registry.select(EngineRequest(kind="tts"))
        assert "does not support" in str(caught.value)

    def test_reports_every_candidate_not_just_the_first(self) -> None:
        # With three engines installed and none suitable, hearing about one of
        # them sends the user to check the wrong thing.
        registry = EngineRegistry(
            [
                make(id="wrong-kind", kind="asr"),
                make(id="wrong-language", languages=("fr",)),
                make(id="wrong-platform", platforms=(ELSEWHERE,)),
            ]
        )
        with pytest.raises(NoSuitableEngineError) as caught:
            registry.select(EngineRequest(kind="tts", language="en"))
        assert set(caught.value.reasons) == {
            "wrong-kind",
            "wrong-language",
            "wrong-platform",
        }

    def test_says_so_when_nothing_is_installed(self) -> None:
        with pytest.raises(NoSuitableEngineError, match="no engines are installed"):
            EngineRegistry().select(EngineRequest(kind="tts"))

    def test_can_name_engines_with_a_capability_anywhere(self) -> None:
        """So the UI can say "cloning needs an engine you have not installed".

        Better than "cloning is unsupported", which is false and unhelpful.
        """
        registry = EngineRegistry(
            [
                make(id="piper"),
                make(
                    id="future-gpu",
                    supports=Capabilities(cloning=True),
                    platforms=("linux-x86_64",),
                ),
            ]
        )
        assert registry.engines_with(Capabilities(cloning=True), "tts") == (
            "future-gpu",
        )

    def test_candidates_excludes_unsuitable_engines(self) -> None:
        registry = EngineRegistry([make(id="a"), make(id="b", kind="asr")])
        assert [m.id for m in registry.candidates(EngineRequest(kind="tts"))] == ["a"]


class TestDiscovery:
    def test_finds_manifests_under_a_root(self, tmp_path: Path) -> None:
        (tmp_path / "one").mkdir()
        write_manifest(tmp_path / "one", MINIMAL)
        (tmp_path / "two").mkdir()
        write_manifest(tmp_path / "two", MINIMAL.replace("id: example", "id: second"))

        registry = EngineRegistry()
        found = registry.discover(tmp_path)

        assert {m.id for m in found} == {"example", "second"}

    def test_a_malformed_manifest_raises_rather_than_being_skipped(
        self, tmp_path: Path
    ) -> None:
        """Skipping would make an engine silently absent.

        "Why is my engine not listed?" is a much worse question to debug than a
        startup error naming the file.
        """
        (tmp_path / "broken").mkdir()
        write_manifest(tmp_path / "broken", "id: broken\n")

        with pytest.raises(ManifestError):
            EngineRegistry().discover(tmp_path)

    def test_discovers_the_real_engines_directory(self) -> None:
        registry = EngineRegistry()
        found = registry.discover(REPO_ROOT / "services/engines")
        assert "piper" in {manifest.id for manifest in found}
