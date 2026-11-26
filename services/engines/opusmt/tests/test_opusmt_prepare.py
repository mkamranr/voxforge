"""Converting an installed Opus-MT archive, once, without CTranslate2."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from voxforge_engine_opusmt.prepare import (
    CONVERTED_DIR,
    PrepareError,
    find_archive,
    prepare_model,
)


def _archive(model_dir: Path, members: dict[str, bytes] | None = None) -> Path:
    model_dir.mkdir(parents=True, exist_ok=True)
    path = model_dir / "opus-2020-02-26.zip"
    contents = members or {
        "decoder.yml": b"models: [model.npz]\n",
        "model.npz": b"weights",
        "source.spm": b"src-spm",
        "target.spm": b"tgt-spm",
    }
    with zipfile.ZipFile(path, "w") as bundle:
        for name, data in contents.items():
            bundle.writestr(name, data)
    return path


class FakeConverter:
    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.calls: list[Path] = []
        self.seen: set[str] = set()

    def __call__(self, marian: Path, output: Path) -> None:
        self.calls.append(marian)
        self.seen = {p.name for p in marian.iterdir()}
        output.mkdir()
        (output / "model.bin").write_bytes(b"ct2")
        (output / "config.json").write_text("{}")


def test_converts_once_and_then_reuses(tmp_path: Path) -> None:
    _archive(tmp_path)
    convert = FakeConverter()

    first = prepare_model(tmp_path, convert)
    second = prepare_model(tmp_path, convert)

    assert first.directory == tmp_path / CONVERTED_DIR
    assert second == first
    assert len(convert.calls) == 1


def test_the_tokenisers_travel_with_the_converted_model(tmp_path: Path) -> None:
    _archive(tmp_path)

    model = prepare_model(tmp_path, FakeConverter())

    assert model.source_spm.read_bytes() == b"src-spm"
    assert model.target_spm.read_bytes() == b"tgt-spm"
    assert (model.directory / "model.bin").is_file()


def test_the_converter_sees_the_extracted_release(tmp_path: Path) -> None:
    _archive(tmp_path)
    convert = FakeConverter()

    prepare_model(tmp_path, convert)

    assert {"decoder.yml", "model.npz", "source.spm", "target.spm"} <= convert.seen


def test_nothing_but_the_archive_and_the_conversion_is_left(tmp_path: Path) -> None:
    """The extracted weights are bigger than the archive; they must not linger."""
    _archive(tmp_path)

    prepare_model(tmp_path, FakeConverter())

    assert sorted(p.name for p in tmp_path.iterdir()) == [
        CONVERTED_DIR,
        "opus-2020-02-26.zip",
    ]


def test_a_failed_conversion_leaves_no_half_model(tmp_path: Path) -> None:
    _archive(tmp_path)

    def broken(_marian: Path, output: Path) -> None:
        output.mkdir()
        raise RuntimeError("converter crashed")

    with pytest.raises(RuntimeError, match="converter crashed"):
        prepare_model(tmp_path, broken)

    assert [p.name for p in tmp_path.iterdir()] == ["opus-2020-02-26.zip"]


def test_a_conversion_without_weights_is_refused(tmp_path: Path) -> None:
    _archive(tmp_path)

    def empty(_marian: Path, output: Path) -> None:
        output.mkdir()

    with pytest.raises(PrepareError, match=r"no model\.bin"):
        prepare_model(tmp_path, empty)


def test_an_archive_without_tokenisers_is_refused_before_converting(
    tmp_path: Path,
) -> None:
    _archive(tmp_path, {"model.npz": b"weights", "source.spm": b"s"})
    convert = FakeConverter()

    with pytest.raises(PrepareError, match=r"target\.spm"):
        prepare_model(tmp_path, convert)
    assert convert.calls == []


def test_archive_paths_cannot_escape_the_model_directory(tmp_path: Path) -> None:
    model_dir = tmp_path / "model"
    _archive(
        model_dir,
        {
            "../../escaped.txt": b"x",
            "nested/source.spm": b"s",
            "target.spm": b"t",
        },
    )

    prepare_model(model_dir, FakeConverter())

    assert not (tmp_path / "escaped.txt").exists()
    assert not (tmp_path.parent / "escaped.txt").exists()


def test_a_complete_conversion_from_another_process_is_used(tmp_path: Path) -> None:
    _archive(tmp_path)
    done = tmp_path / CONVERTED_DIR
    done.mkdir()
    for name in ("model.bin", "source.spm", "target.spm"):
        (done / name).write_bytes(b"theirs")
    convert = FakeConverter()

    model = prepare_model(tmp_path, convert)

    assert model.directory == done
    assert convert.calls == []


def test_an_archive_is_needed(tmp_path: Path) -> None:
    with pytest.raises(PrepareError, match="found 0"):
        find_archive(tmp_path)


def test_exactly_one_archive_is_needed(tmp_path: Path) -> None:
    (tmp_path / "a.zip").write_bytes(b"")
    (tmp_path / "b.zip").write_bytes(b"")
    with pytest.raises(PrepareError, match="found 2"):
        find_archive(tmp_path)
