"""The engine and its protocol loop, with a fake backend in place of CTranslate2."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest
from voxforge_engine_opusmt.__main__ import serve
from voxforge_engine_opusmt.engine import OpusMtEngine
from voxforge_engine_opusmt.prepare import PreparedModel


class UpperBackend:
    """Translates by upper-casing, so the plumbing is what is under test."""

    def __init__(self) -> None:
        """Start with nothing recorded."""
        self.batches: list[list[list[str]]] = []

    def encode(self, text: str) -> list[str]:
        return text.split()

    def translate(self, batch: list[list[str]], beam_size: int) -> list[list[str]]:
        self.batches.append(batch)
        return [[piece.upper() for piece in pieces] for pieces in batch]

    def decode(self, pieces: list[str]) -> str:
        return " ".join(pieces)


def _ready_model(model_dir: Path) -> Path:
    converted = model_dir / "ct2-int8"
    converted.mkdir(parents=True)
    for name in ("model.bin", "source.spm", "target.spm"):
        (converted / name).write_bytes(b"x")
    return model_dir


def _engine(
    backend: UpperBackend, loads: list[PreparedModel] | None = None
) -> OpusMtEngine:
    def loader(model: PreparedModel, _threads: int) -> UpperBackend:
        if loads is not None:
            loads.append(model)
        return backend

    def no_convert(_marian: Path, _output: Path) -> None:
        raise AssertionError("the model was already converted")

    return OpusMtEngine(loader=loader, converter=no_convert)


def _line(payload: dict[str, Any]) -> str:
    return json.dumps(payload) + "\n"


def _session(engine: OpusMtEngine, *requests: dict[str, Any]) -> list[dict[str, Any]]:
    stdout = io.StringIO()
    serve(engine, io.StringIO("".join(_line(r) for r in requests)), stdout)
    return [json.loads(line) for line in stdout.getvalue().splitlines()]


def _load(model_dir: Path) -> dict[str, Any]:
    return {"id": 1, "method": "load", "params": {"model_dir": str(model_dir)}}


class TestEngine:
    def test_translates_after_loading(self, tmp_path: Path) -> None:
        engine = _engine(UpperBackend())
        engine.load(_ready_model(tmp_path / "en-de"))

        assert engine.translate(["good morning", "see you"]) == [
            "GOOD MORNING",
            "SEE YOU",
        ]

    def test_refuses_before_loading(self) -> None:
        with pytest.raises(RuntimeError, match="no model"):
            _engine(UpperBackend()).translate(["hello"])

    def test_blank_lines_never_reach_the_model(self, tmp_path: Path) -> None:
        backend = UpperBackend()
        engine = _engine(backend)
        engine.load(_ready_model(tmp_path / "en-de"))

        assert engine.translate(["", "hi", "   "]) == ["", "HI", ""]
        assert backend.batches == [[["hi"]]]

    def test_reloading_the_same_pair_is_free(self, tmp_path: Path) -> None:
        loads: list[PreparedModel] = []
        engine = _engine(UpperBackend(), loads)
        model_dir = _ready_model(tmp_path / "en-de")

        engine.load(model_dir)
        engine.load(model_dir)

        assert len(loads) == 1

    def test_a_missing_directory_is_reported_as_missing(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            _engine(UpperBackend()).load(tmp_path / "nope")


class TestProtocol:
    def test_load_then_translate(self, tmp_path: Path) -> None:
        replies = _session(
            _engine(UpperBackend()),
            _load(_ready_model(tmp_path / "en-de")),
            {"id": 2, "method": "translate", "params": {"texts": ["hallo welt"]}},
        )
        assert replies[0] == {"id": 1, "ok": True, "result": {"model": "en-de"}}
        assert replies[1] == {
            "id": 2,
            "ok": True,
            "result": {"texts": ["HALLO WELT"]},
        }

    def test_output_is_ascii_whatever_the_language(self, tmp_path: Path) -> None:
        """Escaped on the wire, so no encoding has to be agreed between processes."""
        stdout = io.StringIO()
        requests = _line(_load(_ready_model(tmp_path / "en-de"))) + _line(
            {"id": 2, "method": "translate", "params": {"texts": ["früh"]}}
        )
        serve(_engine(UpperBackend()), io.StringIO(requests), stdout)

        assert stdout.getvalue().isascii()
        reply = json.loads(stdout.getvalue().splitlines()[1])
        assert reply["result"]["texts"] == ["FRÜH"]

    def test_texts_must_be_strings(self, tmp_path: Path) -> None:
        replies = _session(
            _engine(UpperBackend()),
            _load(_ready_model(tmp_path / "en-de")),
            {"id": 2, "method": "translate", "params": {"texts": "not a list"}},
        )
        assert replies[1]["error"]["code"] == "bad_request"

    def test_an_unusable_install_is_named_as_such(self, tmp_path: Path) -> None:
        empty = tmp_path / "en-de"
        empty.mkdir()
        replies = _session(_engine(UpperBackend()), _load(empty))
        assert replies[0]["error"]["code"] == "model_unusable"

    def test_a_missing_install_is_named_as_such(self, tmp_path: Path) -> None:
        replies = _session(_engine(UpperBackend()), _load(tmp_path / "x"))
        assert replies[0]["error"]["code"] == "model_not_found"

    def test_malformed_lines_do_not_end_the_session(self) -> None:
        stdout = io.StringIO()
        requests = "not json\n" + _line({"id": 3, "method": "ping"})
        serve(_engine(UpperBackend()), io.StringIO(requests), stdout)
        replies = [json.loads(line) for line in stdout.getvalue().splitlines()]

        assert replies[0]["error"]["code"] == "malformed_request"
        assert replies[1] == {
            "id": 3,
            "ok": True,
            "result": {"pong": True, "loaded": False},
        }

    def test_shutdown_ends_the_loop(self) -> None:
        stdout = io.StringIO()
        requests = _line({"id": 1, "method": "shutdown"}) + _line(
            {"id": 2, "method": "ping"}
        )

        assert serve(_engine(UpperBackend()), io.StringIO(requests), stdout) == 0
        assert len(stdout.getvalue().splitlines()) == 1

    def test_unknown_methods_are_refused(self) -> None:
        replies = _session(_engine(UpperBackend()), {"id": 1, "method": "dance"})
        assert replies[0]["error"]["code"] == "bad_request"
