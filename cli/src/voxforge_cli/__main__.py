"""Argument parsing and dispatch for ``voxforge``.

argparse rather than click or typer. The surface is four commands with a
handful of options each, and the standard library covers that without adding a
dependency to a package users install to run one command. Revisit if the
command tree grows the kind of depth where argparse subparsers become unwieldy.
"""

from __future__ import annotations

import argparse
import sys

from voxforge_cli import __version__
from voxforge_cli.commands import (
    Context,
    add_agent_parsers,
    add_book_parsers,
    add_project_parsers,
    add_serve_parsers,
    cmd_agents,
    cmd_batch,
    cmd_books,
    cmd_detect,
    cmd_dub,
    cmd_dubs,
    cmd_jobs,
    cmd_mcp,
    cmd_models,
    cmd_narrate,
    cmd_project,
    cmd_say,
    cmd_serve,
    cmd_transcribe,
    cmd_voices,
    repo_root,
)
from voxforge_cli.exit_codes import ExitCode
from voxforge_cli.output import Reporter
from voxforge_core.config import Settings
from voxforge_core.consent import ConsentClass
from voxforge_core.jobs.state import JobState


def build_parser() -> argparse.ArgumentParser:
    """The complete command tree."""
    parser = argparse.ArgumentParser(
        prog="voxforge",
        description="Local-first voice and dubbing studio.",
    )
    parser.add_argument(
        "--version", action="version", version=f"voxforge {__version__}"
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="machine-readable output on stdout; progress stays on stderr",
    )
    parser.add_argument("-q", "--quiet", action="store_true", help="suppress progress")

    commands = parser.add_subparsers(dest="command", required=True)

    say = commands.add_parser("say", help="synthesize speech from text")
    say.add_argument("text", nargs="?", help="text to speak; reads stdin when omitted")
    say.add_argument("--voice", required=True, help="voice profile name")
    say.add_argument("--out", help="output WAV path; defaults to the takes directory")
    say.add_argument(
        "--no-watermark",
        action="store_true",
        help=(
            "disable the provenance watermark. Requires --watermark-reason, "
            "which is stored with the take (spec §6.2)."
        ),
    )
    say.add_argument("--watermark-reason", help="why the watermark was disabled")

    transcribe = commands.add_parser("transcribe", help="turn an audio file into text")
    transcribe.add_argument("path", help="WAV file to transcribe")
    transcribe.add_argument("--model", default="base", help="ASR model key")
    transcribe.add_argument(
        "--language", help="force a BCP-47 language tag instead of detecting"
    )
    transcribe.add_argument(
        "--format",
        default="txt",
        choices=["txt", "srt", "vtt"],
        help=(
            "output format. srt and vtt are valid but not subtitle-compliant; "
            "`voxforge dub` applies the line-length and reading-rate rules"
        ),
    )
    transcribe.add_argument("--out", help="write to a file instead of stdout")
    transcribe.add_argument(
        "--no-cleanup", action="store_true", help="skip the rules-based tidy-up"
    )
    transcribe.add_argument(
        "--no-vad",
        action="store_true",
        help=(
            "disable voice-activity filtering. On by default because Whisper "
            "produces confident sentences over silence."
        ),
    )

    detect = commands.add_parser(
        "detect", help="check whether a file carries the VoxForge watermark"
    )
    detect.add_argument("path", help="WAV file to check")

    voices = commands.add_parser("voices", help="manage voice profiles")
    voices_sub = voices.add_subparsers(dest="voices_action", required=True)
    voices_sub.add_parser("list", help="list voice profiles")
    add = voices_sub.add_parser("add", help="create a voice profile")
    add.add_argument("name")
    add.add_argument("--engine", default="piper")
    add.add_argument("--model", required=True, help="engine voice id")
    add.add_argument(
        "--consent",
        required=True,
        choices=[member.value for member in ConsentClass],
        help="how the right to use this voice was established (spec §6.1)",
    )
    add.add_argument(
        "--consent-reference",
        help=(
            "the document behind the claim; required for documented_consent "
            "and licensed"
        ),
    )

    dub = commands.add_parser("dub", help="dub a video or audio file")
    dub.add_argument("path", help="the file to dub (under /media in the container)")
    dub.add_argument("--to", required=True, help="target language, e.g. de")
    dub.add_argument(
        "--from",
        dest="source_language",
        help="source language; detected when omitted",
    )
    dub.add_argument(
        "--voice",
        action="append",
        default=[],
        help=(
            "voice profile name; omit for subtitles only. Repeat to give the "
            "speakers found different voices, in order of first appearance"
        ),
    )
    dub.add_argument(
        "--speakers",
        default="auto",
        help=(
            "'auto' to detect who speaks (the default), or how many there "
            "are; 1 skips detection"
        ),
    )
    dub.add_argument(
        "--separate",
        action="store_true",
        help=(
            "keep the music and effects under the new voice. Slow, and needs "
            "the separation profile running (ADR-020)"
        ),
    )
    dub.add_argument(
        "--bed-level",
        type=float,
        default=1.0,
        help="how loud the kept music and effects are, 0 to 1",
    )
    dub.add_argument(
        "--no-watermark",
        action="store_true",
        help="disable the watermark. Requires --watermark-reason (spec §6.2)",
    )
    dub.add_argument("--watermark-reason", help="why the watermark was disabled")
    dub.add_argument(
        "--wait", action="store_true", help="follow the job until it finishes"
    )

    dubs = commands.add_parser("dubs", help="list, show and re-dub projects")
    dubs_sub = dubs.add_subparsers(dest="dubs_action", required=True)
    dubs_sub.add_parser("list", help="every project, newest first")
    dubs_show = dubs_sub.add_parser("show", help="one project and its re-dub state")
    dubs_show.add_argument("dub_id")
    dubs_redub = dubs_sub.add_parser(
        "redub", help="rebuild what changed and patch the voice track"
    )
    dubs_redub.add_argument("dub_id")
    dubs_redub.add_argument(
        "--wait", action="store_true", help="follow the re-dub until it finishes"
    )
    dubs_speakers = dubs_sub.add_parser(
        "speakers", help="who speaks in a project, for how long, and in which voice"
    )
    dubs_speakers.add_argument("dub_id")
    dubs_merge = dubs_sub.add_parser(
        "merge-speaker",
        help="relabel every line of one speaker as another, and re-dub",
    )
    dubs_merge.add_argument("dub_id")
    dubs_merge.add_argument("speaker", help="the speaker to merge away")
    dubs_merge.add_argument("--into", required=True, help="the speaker to keep")

    jobs = commands.add_parser("jobs", help="inspect the job queue")
    jobs_sub = jobs.add_subparsers(dest="jobs_action", required=True)

    jobs_list = jobs_sub.add_parser("list", help="recent jobs, newest first")
    jobs_list.add_argument(
        "--state",
        choices=[member.value for member in JobState],
        help="show only jobs in this state",
    )
    jobs_list.add_argument("--limit", type=int, default=20)

    jobs_show = jobs_sub.add_parser("show", help="one job and its stages")
    jobs_show.add_argument("job_id")

    jobs_events = jobs_sub.add_parser("events", help="replay a job's timeline")
    jobs_events.add_argument("job_id")
    # -1 rather than 0, matching the API: sequence numbers start at zero, so
    # "everything" has to be expressible as something other than zero.
    jobs_events.add_argument("--after", type=int, default=-1)
    jobs_events.add_argument("--limit", type=int, default=200)

    models = commands.add_parser("models", help="manage downloaded models")
    models_sub = models.add_subparsers(dest="models_action", required=True)
    models_sub.add_parser("list", help="list known models")
    models_sub.add_parser("disk", help="report disk usage per engine")
    install = models_sub.add_parser("install", help="download a model")
    install.add_argument("engine")
    install.add_argument("key")

    add_book_parsers(commands)
    add_serve_parsers(commands)
    add_agent_parsers(commands)
    add_project_parsers(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns a process exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)

    reporter = Reporter(as_json=args.json, quiet=args.quiet)
    settings = Settings()
    settings.ensure_data_dirs()
    context = Context(settings=settings, reporter=reporter, repo_root=repo_root())

    handlers = {
        "say": cmd_say,
        "transcribe": cmd_transcribe,
        "detect": cmd_detect,
        "dub": cmd_dub,
        "dubs": cmd_dubs,
        "voices": cmd_voices,
        "jobs": cmd_jobs,
        "models": cmd_models,
        "narrate": cmd_narrate,
        "books": cmd_books,
        "batch": cmd_batch,
        "serve": cmd_serve,
        "agents": cmd_agents,
        "mcp": cmd_mcp,
        "project": cmd_project,
    }

    handler = handlers.get(args.command)
    if handler is None:  # pragma: no cover - argparse rejects this first
        parser.error(f"unknown command: {args.command}")

    try:
        return int(handler(context, args))
    except KeyboardInterrupt:
        # 130 is the shell convention for SIGINT, and scripts check for it.
        reporter.warn("interrupted")
        return 130
    except Exception as error:  # the top-level boundary; nothing escapes
        reporter.failure(f"{type(error).__name__}: {error}")
        return int(ExitCode.FAILURE)


if __name__ == "__main__":
    sys.exit(main())
