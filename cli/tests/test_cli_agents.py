"""``voxforge agents`` and ``voxforge mcp`` (ADR-028)."""

from __future__ import annotations

import json
import socket
from pathlib import Path

import pytest

from voxforge_cli.__main__ import main
from voxforge_cli.exit_codes import ExitCode


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("VOXFORGE_API_KEY", raising=False)


def _voice(name: str) -> None:
    assert (
        main(["voices", "add", name, "--model", "v", "--consent", "synthetic"])
        == ExitCode.OK
    )


def test_bind_list_unbind(capsys: pytest.CaptureFixture[str]) -> None:
    _voice("Narrator")
    assert main(["agents", "bind", "claude-code", "Narrator"]) == ExitCode.OK
    capsys.readouterr()

    assert main(["--json", "agents", "list"]) == ExitCode.OK
    listed = json.loads(capsys.readouterr().out)
    rows = listed["rows"] if isinstance(listed, dict) else listed
    assert rows[0]["name"] == "claude-code"
    assert rows[0]["voice"] == "Narrator"

    assert main(["agents", "unbind", "claude-code"]) == ExitCode.OK
    assert main(["agents", "unbind", "claude-code"]) == ExitCode.NOT_FOUND


def test_binding_an_unknown_voice(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["agents", "bind", "a", "Nobody"]) == ExitCode.NOT_FOUND
    assert "Nobody" in capsys.readouterr().err


def test_mcp_without_a_backend_says_how_to_start_one(
    capsys: pytest.CaptureFixture[str],
) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    assert main(["mcp", "--url", url]) == ExitCode.FAILURE
    assert "voxforge serve" in capsys.readouterr().err
