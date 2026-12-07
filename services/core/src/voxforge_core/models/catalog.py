"""What VoxForge knows how to download.

Every entry carries a SHA-256 and a licence. Both are required rather than
optional: an unverified download is an arbitrary file from the internet being
handed to an inference runtime, and spec section 5 requires every model's
licence to be recorded rather than inherited from the engine's.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["CATALOG", "ModelFile", "ModelSpec", "find_model", "models_for_engine"]


@dataclass(frozen=True, slots=True)
class ModelFile:
    """One file within a model. Engines usually need several side by side."""

    #: Name the engine expects on disk, e.g. ``en_US-lessac-medium.onnx``.
    filename: str
    url: str
    sha256: str
    size_bytes: int


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """A downloadable model."""

    engine_id: str
    #: Stable identifier, e.g. ``en_US-lessac-medium``.
    key: str
    #: Shown in the UI.
    display_name: str
    #: BCP-47 tags this model can speak.
    languages: tuple[str, ...]
    #: SPDX identifier where one applies, otherwise the licence's own name.
    #: Recorded per model, not per engine: Piper voices vary by training corpus.
    license: str
    files: tuple[ModelFile, ...]
    #: Sample rate of generated audio, in Hz.
    sample_rate: int

    @property
    def total_bytes(self) -> int:
        """Combined size of every file in this model."""
        return sum(file.size_bytes for file in self.files)

    @property
    def primary_file(self) -> ModelFile:
        """The weights themselves, by convention the first file listed."""
        return self.files[0]


_PIPER_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
_WHISPER_BASE = "https://huggingface.co/Systran"
_OPUS_MT_BASE = "https://object.pouta.csc.fi/OPUS-MT-models"

#: The release archive for each pair, as ``(release, sha256, size_bytes)``.
_OPUS_EN_DE = (
    "opus-2020-02-26",
    "acd747e3b1ec32e132bb0bdd7236dff2c632a070e77f514648f293202b843b50",
    275458389,
)
_OPUS_EN_FR = (
    "opus-2020-02-26",
    "fd2431cea589bf136f11a7428f6f84ba960ce42c3e3f5009deef9e10a766d395",
    278391154,
)


def _opus_mt(
    source: str,
    target: str,
    source_name: str,
    target_name: str,
    release: tuple[str, str, int],
) -> ModelSpec:
    """A catalog entry for one Opus-MT direction."""
    name, sha256, size = release
    return ModelSpec(
        engine_id="opusmt",
        # The key is the direction, because that is what a dub asks for.
        key=f"{source}-{target}",
        display_name=f"Opus-MT {source_name} to {target_name}",
        languages=(source, target),
        license="CC-BY-4.0",
        # Not audio. The field is required because every other kind makes
        # sound; zero says "no sample rate" without a type change for one kind.
        sample_rate=0,
        files=(
            ModelFile(
                filename=f"{name}.zip",
                url=f"{_OPUS_MT_BASE}/{source}-{target}/{name}.zip",
                sha256=sha256,
                size_bytes=size,
            ),
        ),
    )


def _piper_voice(
    key: str,
    display_name: str,
    license_: str,
    onnx: tuple[str, int],
    config: tuple[str, int],
) -> ModelSpec:
    """A catalog entry for one Piper voice: its weights and their config.

    ``key`` is Piper's own name, ``<locale>-<speaker>-<quality>``, and the
    repository path is derived from it the way the repository lays it out.
    """
    locale, speaker, quality = key.split("-")
    folder = f"{_PIPER_BASE}/{locale.split('_')[0]}/{locale}/{speaker}/{quality}"
    return ModelSpec(
        engine_id="piper",
        key=key,
        display_name=display_name,
        languages=(locale.replace("_", "-"),),
        license=license_,
        sample_rate=22050,
        files=(
            ModelFile(f"{key}.onnx", f"{folder}/{key}.onnx", *onnx),
            ModelFile(f"{key}.onnx.json", f"{folder}/{key}.onnx.json", *config),
        ),
    )


#: Verified by downloading each file and hashing it, not copied from a listing.
CATALOG: tuple[ModelSpec, ...] = (
    ModelSpec(
        engine_id="piper",
        key="en_US-lessac-medium",
        display_name="Lessac (US English, medium)",
        languages=("en-US",),
        # The Piper *code* is GPL-3.0-or-later; this voice is trained on the
        # Lessac corpus and released under a Blizzard Challenge licence.
        # Recorded verbatim rather than approximated to an SPDX id, because
        # naming the wrong licence is worse than naming an unusual one.
        license="Blizzard Challenge 2011 (research and personal use)",
        sample_rate=22050,
        files=(
            ModelFile(
                filename="en_US-lessac-medium.onnx",
                url=f"{_PIPER_BASE}/en/en_US/lessac/medium/en_US-lessac-medium.onnx",
                sha256="5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f",
                size_bytes=63201294,
            ),
            ModelFile(
                filename="en_US-lessac-medium.onnx.json",
                url=f"{_PIPER_BASE}/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json",
                sha256="efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0",
                size_bytes=4885,
            ),
        ),
    ),
    # Dubbing targets (M6). One voice per language the MT catalog translates
    # into, so every installable pair can be spoken. Licences are read from
    # each voice's MODEL_CARD, which names its training corpus.
    _piper_voice(
        "de_DE-thorsten-medium",
        "Thorsten (German, medium)",
        # The Thorsten-Voice corpus, finetuned from a CC0 Flemish base.
        "CC0-1.0",
        ("fd270eb3d1ebf91d763f8a0f949b1b1bebdfefaea18c3aaf8577dd34536e064f", 63221984),
        ("e5bb7410dcbbcc0be6f4544f6bc66612b315ab5cb3099ec44bb46d860bc7cca9", 6455),
    ),
    _piper_voice(
        "fr_FR-siwis-medium",
        "SIWIS (French, medium)",
        # The SIWIS corpus, finetuned from Hi-Fi TTS reader 92 (also CC-BY).
        "CC-BY-4.0",
        ("b1d946fd68d0347155fa59bce0a018924abbef3c1561181db45ca463d83963ef", 63221984),
        ("3b3efdbcdcae930c40d8255527170ec5c87bf05e510b67f53d75fd028df40f43", 6369),
    ),
    # --- ASR ------------------------------------------------------------
    #
    # CTranslate2 model directories: the engine loads the *directory*, and
    # every file has to sit in it under its own name. The content-addressed
    # store handles that -- blobs are hash-named and hard-linked into place
    # under the filenames the runtime expects.
    ModelSpec(
        engine_id="whisper",
        key="base",
        display_name="Whisper base (multilingual)",
        # Whisper's multilingual models cover roughly 99 languages. Listing
        # them here would be a wall of text that nothing reads; the manifest
        # says "model-dependent" and this is the model it depends on.
        languages=("multilingual",),
        license="MIT",
        # Whisper resamples internally; this is the rate it works at.
        sample_rate=16000,
        files=(
            ModelFile(
                filename="model.bin",
                url=f"{_WHISPER_BASE}/faster-whisper-base/resolve/main/model.bin",
                sha256="d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
                size_bytes=145217532,
            ),
            ModelFile(
                filename="config.json",
                url=f"{_WHISPER_BASE}/faster-whisper-base/resolve/main/config.json",
                sha256="56a6d8110d311f19c8f0471e562832c7527f146b567275bfca59fcf7c184da9a",
                size_bytes=2309,
            ),
            ModelFile(
                filename="tokenizer.json",
                url=f"{_WHISPER_BASE}/faster-whisper-base/resolve/main/tokenizer.json",
                sha256="fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab",
                size_bytes=2203239,
            ),
            ModelFile(
                filename="vocabulary.txt",
                url=f"{_WHISPER_BASE}/faster-whisper-base/resolve/main/vocabulary.txt",
                sha256="34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913",
                size_bytes=459861,
            ),
        ),
    ),
    ModelSpec(
        engine_id="whisper",
        key="tiny.en",
        display_name="Whisper tiny (English only, fastest)",
        languages=("en",),
        license="MIT",
        sample_rate=16000,
        files=(
            ModelFile(
                filename="model.bin",
                url=f"{_WHISPER_BASE}/faster-whisper-tiny.en/resolve/main/model.bin",
                sha256="1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a",
                size_bytes=75537502,
            ),
            ModelFile(
                filename="config.json",
                url=f"{_WHISPER_BASE}/faster-whisper-tiny.en/resolve/main/config.json",
                sha256="14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5",
                size_bytes=2317,
            ),
            ModelFile(
                filename="tokenizer.json",
                url=f"{_WHISPER_BASE}/faster-whisper-tiny.en/resolve/main/tokenizer.json",
                sha256="929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df",
                size_bytes=2128466,
            ),
            ModelFile(
                filename="vocabulary.txt",
                url=f"{_WHISPER_BASE}/faster-whisper-tiny.en/resolve/main/vocabulary.txt",
                sha256="ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf",
                size_bytes=422309,
            ),
        ),
    ),
    # --- Separation -----------------------------------------------------
    #
    # htdemucs, the single-model default ADR-020 measured. One checkpoint
    # file; its name carries the first eight hex digits of its SHA-256, which
    # matched the full hash below when it was downloaded. MIT, the Demucs
    # repository's licence; the repository states no separate terms for the
    # weights it publishes.
    ModelSpec(
        engine_id="demucs",
        key="htdemucs",
        display_name="Demucs htdemucs (voice and background separation)",
        languages=("multilingual",),
        license="MIT",
        sample_rate=44100,
        files=(
            ModelFile(
                filename="955717e8-8726e21a.th",
                url=(
                    "https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/"
                    "955717e8-8726e21a.th"
                ),
                sha256="8726e21a993978c7ba086d3872e7608d7d5bfca646ca4aca459ffda844faa8b4",
                size_bytes=84141911,
            ),
        ),
    ),
    # --- Diarization ----------------------------------------------------
    #
    # Two files that only work as a pair (ADR-025), so one catalog entry.
    # Segmentation: pyannote/segmentation-3.0 as converted to ONNX by
    # sherpa-onnx, MIT (CNRS), from its author's ungated Hugging Face mirror;
    # the hash matches the copy in sherpa-onnx's GitHub release archive.
    # Embedding: 3D-Speaker CAM++ trained on VoxCeleb, Apache-2.0 per its
    # ModelScope card, from sherpa-onnx's release. The M8 spike chose it.
    ModelSpec(
        engine_id="diarize",
        key="pyannote-seg3-campplus",
        display_name="Speaker detection (pyannote segmentation + CAM++)",
        languages=("multilingual",),
        license="MIT AND Apache-2.0",
        sample_rate=16000,
        files=(
            ModelFile(
                filename="segmentation.onnx",
                url=(
                    "https://huggingface.co/csukuangfj/"
                    "sherpa-onnx-pyannote-segmentation-3-0/resolve/main/model.onnx"
                ),
                sha256="220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
                size_bytes=5992913,
            ),
            ModelFile(
                filename="embedding.onnx",
                url=(
                    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
                    "speaker-recongition-models/"
                    "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
                ),
                sha256="98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5",
                size_bytes=29596979,
            ),
        ),
    ),
    # --- MT -------------------------------------------------------------
    #
    # One model per direction (ADR-019). What is downloaded is Helsinki-NLP's
    # own Marian release, linked from each model card, and the engine converts
    # it to CTranslate2 on first load. The licence is read from the LICENSE
    # file inside each archive, which is the artefact shipped -- not from the
    # Hugging Face card, which for en-fr says Apache-2.0 while the archive
    # says CC-BY-4.0. CC-BY makes attribution a condition, and NOTICE gives it.
    _opus_mt("en", "de", "English", "German", _OPUS_EN_DE),
    _opus_mt("en", "fr", "English", "French", _OPUS_EN_FR),
)


def find_model(engine_id: str, key: str) -> ModelSpec | None:
    """Look up a catalog entry, or ``None`` if it is not one we know."""
    for spec in CATALOG:
        if spec.engine_id == engine_id and spec.key == key:
            return spec
    return None


def models_for_engine(engine_id: str) -> tuple[ModelSpec, ...]:
    """Every catalog entry belonging to one engine."""
    return tuple(spec for spec in CATALOG if spec.engine_id == engine_id)
