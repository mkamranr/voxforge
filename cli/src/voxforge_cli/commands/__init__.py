"""Command implementations.

Kept apart from argument parsing so each command is a plain function over
parsed values, testable without building a parser or a process. Grouped by what
the command does -- speech out, speech in, library management -- after the
single module crossed spec rule 4's 400-line limit.
"""

from voxforge_cli.commands._context import Context, engine_manifest, repo_root
from voxforge_cli.commands.agents import add_parsers as add_agent_parsers
from voxforge_cli.commands.agents import cmd_agents, cmd_mcp
from voxforge_cli.commands.asr import cmd_detect, cmd_transcribe
from voxforge_cli.commands.books import add_parsers as add_book_parsers
from voxforge_cli.commands.books import cmd_batch, cmd_books, cmd_narrate
from voxforge_cli.commands.dub import cmd_dub
from voxforge_cli.commands.dubs import cmd_dubs
from voxforge_cli.commands.jobs import cmd_jobs
from voxforge_cli.commands.library import cmd_models, cmd_voices
from voxforge_cli.commands.projects import add_parsers as add_project_parsers
from voxforge_cli.commands.projects import cmd_project
from voxforge_cli.commands.serve import add_parsers as add_serve_parsers
from voxforge_cli.commands.serve import cmd_serve
from voxforge_cli.commands.speech import cmd_say

__all__ = [
    "Context",
    "add_agent_parsers",
    "add_book_parsers",
    "add_project_parsers",
    "add_serve_parsers",
    "cmd_agents",
    "cmd_batch",
    "cmd_books",
    "cmd_detect",
    "cmd_dub",
    "cmd_dubs",
    "cmd_jobs",
    "cmd_mcp",
    "cmd_models",
    "cmd_narrate",
    "cmd_project",
    "cmd_say",
    "cmd_serve",
    "cmd_transcribe",
    "cmd_voices",
    "engine_manifest",
    "repo_root",
]
