"""The voxforge command.

Exit codes get most of the attention here. Spec §3 asks for "exit codes that
mean something", which is a request for scripts to branch on failure without
parsing English -- so the codes are part of the contract and are tested as one.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from voxforge_cli.__main__ import build_parser, main
from voxforge_cli.exit_codes import ExitCode


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Never touch the developer's real ~/.voxforge."""
    monkeypatch.setenv("VOXFORGE_DATA_DIR", str(tmp_path / "data"))


class TestParser:
    def test_requires_a_command(self) -> None:
        with pytest.raises(SystemExit) as caught:
            build_parser().parse_args([])
        assert caught.value.code == ExitCode.USAGE

    def test_say_requires_a_voice(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["say", "hello"])

    def test_consent_choices_come_from_the_enum(self) -> None:
        """So adding a consent class cannot leave the CLI behind."""
        with pytest.raises(SystemExit):
            build_parser().parse_args(
                ["voices", "add", "N", "--model", "m", "--consent", "probably_fine"]
            )

    def test_accepts_every_real_consent_class(self) -> None:
        for value in ("own_voice", "documented_consent", "synthetic", "licensed"):
            args = build_parser().parse_args(
                ["voices", "add", "N", "--model", "m", "--consent", value]
            )
            assert args.consent == value


class TestVoices:
    def test_listing_nothing_succeeds(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["voices", "list"]) == ExitCode.OK
        assert "(none)" in capsys.readouterr().out

    def test_creates_a_profile(self, capsys: pytest.CaptureFixture[str]) -> None:
        code = main(
            ["voices", "add", "Narrator", "--model", "v", "--consent", "synthetic"]
        )
        assert code == ExitCode.OK
        assert "Narrator" in capsys.readouterr().out

    @pytest.mark.parametrize("consent", ["documented_consent", "licensed"])
    def test_external_consent_claims_need_a_reference(self, consent: str) -> None:
        """Refused with the policy code, not a generic failure.

        A script can then tell "you must supply more information" apart from
        "something went wrong", which is the point of §3's exit codes.
        """
        code = main(["voices", "add", "N", "--model", "v", "--consent", consent])
        assert code == ExitCode.POLICY

    def test_a_reference_satisfies_it(self) -> None:
        code = main(
            [
                "voices",
                "add",
                "N",
                "--model",
                "v",
                "--consent",
                "licensed",
                "--consent-reference",
                "CC0, from freesound",
            ]
        )
        assert code == ExitCode.OK

    def test_the_listing_shows_the_consent_record(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Spec §6.1: shown on every card, and a terminal listing is a card.
        main(["voices", "add", "N", "--model", "v", "--consent", "own_voice"])
        capsys.readouterr()
        main(["voices", "list"])
        assert "own_voice" in capsys.readouterr().out


class TestSay:
    def test_an_unknown_voice_is_not_found(self) -> None:
        assert main(["say", "hello", "--voice", "Ghost"]) == ExitCode.NOT_FOUND

    def test_disabling_the_watermark_without_a_reason_is_a_policy_failure(self) -> None:
        main(
            [
                "voices",
                "add",
                "N",
                "--model",
                "en_US-lessac-medium",
                "--consent",
                "synthetic",
            ]
        )
        code = main(["say", "hello", "--voice", "N", "--no-watermark"])
        # POLICY, not FAILURE: the request was understood and refused on
        # spec §6.2 grounds, and a caller may want to handle that differently.
        assert code == ExitCode.POLICY

    def test_a_missing_model_says_how_to_install_it(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        main(
            [
                "voices",
                "add",
                "N",
                "--model",
                "en_US-lessac-medium",
                "--consent",
                "synthetic",
            ]
        )
        capsys.readouterr()
        code = main(["say", "hello", "--voice", "N"])

        assert code == ExitCode.MODEL_MISSING
        assert "voxforge models install" in capsys.readouterr().err


class TestTranscribe:
    def test_a_missing_file_is_not_found(self) -> None:
        assert main(["transcribe", "/nonexistent/audio.wav"]) == ExitCode.NOT_FOUND

    def test_an_unknown_model_is_not_found(self, tmp_path: Path) -> None:
        audio = tmp_path / "a.wav"
        audio.write_bytes(b"")
        assert main(["transcribe", str(audio), "--model", "nope"]) == ExitCode.NOT_FOUND

    def test_the_format_choices_are_constrained(self) -> None:
        with pytest.raises(SystemExit):
            build_parser().parse_args(["transcribe", "a.wav", "--format", "docx"])

    def test_voice_activity_filtering_is_on_unless_disabled(self) -> None:
        # ADR-012: Whisper produces confident sentences over silence, so the
        # filter defaults on and turning it off is explicit.
        assert build_parser().parse_args(["transcribe", "a.wav"]).no_vad is False
        assert (
            build_parser().parse_args(["transcribe", "a.wav", "--no-vad"]).no_vad
            is True
        )


class TestDetect:
    def test_a_missing_file_is_not_found(self) -> None:
        assert main(["detect", "/nonexistent/audio.wav"]) == ExitCode.NOT_FOUND

    def test_a_non_wav_file_fails_cleanly(self, tmp_path: Path) -> None:
        path = tmp_path / "notes.txt"
        path.write_text("not audio")
        assert main(["detect", str(path)]) == ExitCode.FAILURE

    def test_detecting_nothing_still_exits_zero(self, tmp_path: Path) -> None:
        """An unmarked file is a successful answer, not a failed check.

        Exiting non-zero would conflate "this file is unmarked" with "the
        detector could not run", and a script cannot tell them apart from a
        status code alone. The JSON carries the verdict.
        """
        import wave

        import numpy as np

        path = tmp_path / "plain.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(22050)
            rng = np.random.default_rng(1)
            handle.writeframes(
                (rng.normal(0, 0.2, 44100) * 20000).astype("<i2").tobytes()
            )

        assert main(["detect", str(path)]) == ExitCode.OK


class TestModels:
    def test_lists_the_catalog_with_licences(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["models", "list"]) == ExitCode.OK
        output = capsys.readouterr().out
        assert "en_US-lessac-medium" in output
        # Spec §5: the licence is shown before anything is downloaded.
        assert "Blizzard" in output

    def test_an_unknown_model_is_not_found(self) -> None:
        assert main(["models", "install", "piper", "nope"]) == ExitCode.NOT_FOUND

    def test_reports_disk_usage(self, capsys: pytest.CaptureFixture[str]) -> None:
        assert main(["models", "disk"]) == ExitCode.OK
        assert "total" in capsys.readouterr().out


class TestJsonMode:
    def test_json_goes_to_stdout_and_parses(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        main(["--json", "models", "list"])
        payload = json.loads(capsys.readouterr().out)
        assert isinstance(payload, list)
        assert payload[0]["key"] == "en_US-lessac-medium"

    def test_progress_never_contaminates_stdout(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A caller pipes stdout into a parser and must not have to filter it."""
        main(["--json", "voices", "add", "N", "--model", "v", "--consent", "synthetic"])
        captured = capsys.readouterr()
        json.loads(captured.out)  # raises if anything else was written

    def test_failures_are_machine_readable_too(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # Same shape whether it worked or not, so a script does not have to
        # guess which one it received before reading it.
        main(["--json", "voices", "add", "N", "--model", "v", "--consent", "licensed"])
        payload = json.loads(capsys.readouterr().out)
        assert payload["ok"] is False
        assert payload["error"]["code"] == "consent_reference_required"


class TestExitCodeContract:
    def test_every_code_is_distinct(self) -> None:
        values = [member.value for member in ExitCode]
        assert len(values) == len(set(values))

    def test_success_is_zero_and_usage_is_two(self) -> None:
        # Shell convention, and what argparse already emits.
        assert ExitCode.OK == 0
        assert ExitCode.USAGE == 2
