"""Turn a verified Opus-MT release archive into a model CTranslate2 can load.

The model cache installs what Helsinki-NLP publishes: the original Marian
release, one ``.zip`` per language pair, checked against a SHA-256 in the
catalog. CTranslate2 cannot load that directly, so the first ``load`` of a
pair converts it, once, into a subdirectory beside the archive. Every later
load finds the conversion and skips straight to loading.

Converting here rather than in the api container keeps CTranslate2 in one
image. Converting from the original release, rather than from a third-party
re-upload, keeps the provenance with the people who state the licence
(ADR-019, M6 amendment).

Two processes can load the same pair at once (the backend and its worker each
hold a session, ADR-015), so the conversion is built in a private directory
and moved into place in one rename. Whoever loses the race discards its copy.
"""

from __future__ import annotations

import os
import shutil
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "CONVERTED_DIR",
    "Converter",
    "PrepareError",
    "PreparedModel",
    "convert_marian",
    "find_archive",
    "prepare_model",
]

#: Subdirectory of the installed model that holds the converted weights. The
#: quantisation is in the name, so changing it later converts afresh rather
#: than loading a model built differently from what the name claims.
CONVERTED_DIR = "ct2-int8"

#: Files a usable conversion has. ``model.bin`` is written last by CTranslate2,
#: but the check does not rely on that: a directory only gets this name by a
#: rename after every file is in place.
_REQUIRED = ("model.bin", "source.spm", "target.spm")

#: Turns an extracted Marian directory into a CTranslate2 one. Injected so the
#: orchestration is testable without CTranslate2 installed.
Converter = Callable[[Path, Path], None]


class PrepareError(RuntimeError):
    """The installed files cannot be made into a model."""


@dataclass(frozen=True, slots=True)
class PreparedModel:
    """A converted model, ready for CTranslate2 and SentencePiece."""

    directory: Path

    @property
    def source_spm(self) -> Path:
        """The tokeniser for the source language."""
        return self.directory / "source.spm"

    @property
    def target_spm(self) -> Path:
        """The detokeniser for the target language."""
        return self.directory / "target.spm"


def convert_marian(marian_dir: Path, output_dir: Path) -> None:
    """Convert with CTranslate2's own Marian converter, quantised to int8.

    int8 because Tier 0 is CPU-only, and on a CPU it is about a quarter of the
    float32 size with no audible difference to what is eventually spoken.
    """
    from ctranslate2.converters import OpusMTConverter

    OpusMTConverter(str(marian_dir)).convert(str(output_dir), quantization="int8")


def find_archive(model_dir: Path) -> Path:
    """The single release archive in an installed model directory."""
    archives = sorted(model_dir.glob("*.zip"))
    if len(archives) != 1:
        raise PrepareError(
            f"expected one Opus-MT release archive in {model_dir}, "
            f"found {len(archives)}",
        )
    return archives[0]


def _ready(directory: Path) -> bool:
    return all((directory / name).is_file() for name in _REQUIRED)


def _extract(archive: Path, destination: Path) -> None:
    """Unpack the archive flat, by base name only.

    Opus-MT archives are flat already. Taking only the base name of each
    member means a hostile ``../`` entry lands inside ``destination`` like any
    other file instead of outside it -- the archive is hash-verified, but this
    costs nothing and does not depend on that.
    """
    destination.mkdir(parents=True)
    with zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            name = Path(member.filename).name
            if member.is_dir() or not name or name in {".", ".."}:
                continue
            with bundle.open(member) as source, (destination / name).open("wb") as out:
                shutil.copyfileobj(source, out, length=1 << 20)


def prepare_model(
    model_dir: Path, convert: Converter = convert_marian
) -> PreparedModel:
    """Convert ``model_dir``'s archive if that has not happened yet.

    Raises :class:`PrepareError` when the directory has no single archive, or
    when the archive lacks the tokenisers a conversion needs.
    """
    final = model_dir / CONVERTED_DIR
    if _ready(final):
        return PreparedModel(final)

    archive = find_archive(model_dir)
    work = model_dir / f".{CONVERTED_DIR}.{os.getpid()}.tmp"
    shutil.rmtree(work, ignore_errors=True)
    try:
        marian = work / "marian"
        built = work / "ct2"
        _extract(archive, marian)
        for name in ("source.spm", "target.spm"):
            if not (marian / name).is_file():
                raise PrepareError(f"{archive.name} has no {name}")

        convert(marian, built)
        for name in ("source.spm", "target.spm"):
            shutil.copyfile(marian / name, built / name)
        if not _ready(built):
            raise PrepareError(f"converting {archive.name} produced no model.bin")

        try:
            built.rename(final)
        except OSError:
            # Another process finished first. Its result is as good as ours,
            # as long as it is complete.
            if not _ready(final):
                raise
        return PreparedModel(final)
    finally:
        # The extracted Marian weights are larger than the archive and are
        # never read again.
        shutil.rmtree(work, ignore_errors=True)
