"""``voxforge serve`` (spec section 3, ADR-029)."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from voxforge_cli.__main__ import main
from voxforge_cli.commands import serve
from voxforge_cli.exit_codes import ExitCode

KEY = "k" * 40


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "data"))
    for name in ("VOXFORGE_EXPOSE", "VOXFORGE_API_KEY", "VOXFORGE_PORT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def launched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> list[tuple[list[str], dict[str, str]]]:
    """Record what would be started instead of starting it."""
    executable = tmp_path / "voxforge-api"
    executable.write_text("")
    monkeypatch.setattr(serve, "api_executable", lambda: executable)
    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(argv: list[str], *, env: dict[str, str], check: bool) -> Any:
        calls.append((argv, env))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(serve.subprocess, "run", fake_run)
    return calls


def test_runs_the_backend_on_loopback(
    launched: list[tuple[list[str], dict[str, str]]],
) -> None:
    assert main(["serve"]) == ExitCode.OK
    ((argv, env),) = launched
    assert argv[0].endswith("voxforge-api")
    assert "VOXFORGE_EXPOSE" not in env


def test_expose_without_a_key_is_refused_before_anything_starts(
    launched: list[tuple[list[str], dict[str, str]]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["serve", "--expose"]) == ExitCode.USAGE
    assert launched == []
    assert "VOXFORGE_API_KEY" in capsys.readouterr().err


def test_expose_with_a_key_turns_the_gates_on(
    launched: list[tuple[list[str], dict[str, str]]],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("VOXFORGE_API_KEY", KEY)
    assert main(["serve", "--expose", "--port", "9100"]) == ExitCode.OK
    ((_argv, env),) = launched
    assert env["VOXFORGE_EXPOSE"] == "1"
    assert env["VOXFORGE_PORT"] == "9100"
    assert "0.0.0.0:9100" in capsys.readouterr().err


def test_says_how_to_install_the_backend_when_it_is_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(serve, "api_executable", lambda: tmp_path / "missing")
    assert main(["serve"]) == ExitCode.FAILURE
    assert "bootstrap" in capsys.readouterr().err
