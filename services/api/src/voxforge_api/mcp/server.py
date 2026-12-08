"""The MCP server: seven tools over the app's services (ADR-028).

One server, built once per app, served over Streamable HTTP at ``/mcp`` and
reached over stdio through ``voxforge mcp``. Each tool learns the agent from
the client name sent at connection, records that it was seen, and runs the
synchronous work in a thread so the event loop keeps serving.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypeVar

import anyio
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.utilities.types import Audio
from pydantic import Field

from voxforge_api.dependencies import AppResources
from voxforge_api.mcp import tools
from voxforge_api.version import __version__
from voxforge_core import agents

__all__ = ["agent_name", "build_server"]

_T = TypeVar("_T")

INSTRUCTIONS = (
    "VoxForge speaks and transcribes on this machine. synthesize speaks in the "
    "voice bound to you unless you pass one; list_voices shows the voices and "
    "which is yours. dub_video returns a job id at once: poll job_status."
)


def agent_name(context: Context[Any, Any]) -> str | None:
    """The client name the agent sent in ``initialize``, if it sent one."""
    params = context.session.client_params
    info = params.client_info if params is not None else None
    name = (info.name or "").strip() if info is not None else ""
    return name or None


def build_server(resources: Callable[[], AppResources]) -> MCPServer:
    """The server, reading the app's resources when a tool runs."""
    server: MCPServer = MCPServer(
        "voxforge", instructions=INSTRUCTIONS, version=__version__
    )

    async def run(
        context: Context[Any, Any], work: Callable[..., _T], *args: Any
    ) -> _T:
        current = resources()
        agent = agent_name(context)
        try:
            if agent is not None:
                await anyio.to_thread.run_sync(agents.seen, current.db, agent)
            return await anyio.to_thread.run_sync(lambda: work(current, *args))
        except tools.ToolRefusal as refusal:
            raise ToolError(str(refusal)) from refusal

    @server.tool(structured_output=False)
    async def synthesize(
        text: Annotated[str, Field(description="What to say.")],
        ctx: Context[Any, Any],
        voice: Annotated[
            str | None,
            Field(description="A voice name or id. Omit to use your bound voice."),
        ] = None,
        instructions: Annotated[
            str | None,
            Field(description="Delivery, e.g. 'a bit slower, calm'."),
        ] = None,
    ) -> list[object]:
        """Speak text. Returns WAV audio and the take id; the audio is watermarked."""
        agent = agent_name(ctx)
        audio, take_id, name = await run(
            ctx,
            lambda current: tools.synthesize(current, agent, text, voice, instructions),
        )
        return [Audio(data=audio, format="wav"), f"take {take_id}, voice {name}"]

    @server.tool()
    async def clone_voice(
        reference_path: Annotated[str, Field(description="A recording of the voice.")],
        name: Annotated[str, Field(description="The new voice's name.")],
        consent_class: Annotated[
            str,
            Field(
                description=(
                    "own_voice, documented_consent, licensed or synthetic. "
                    "Nothing is assumed."
                )
            ),
        ],
        ctx: Context[Any, Any],
        consent_reference: Annotated[
            str | None,
            Field(description="Where the consent or licence is recorded."),
        ] = None,
    ) -> dict[str, object]:
        """Make a voice from a recording, with its consent recorded."""
        return await run(
            ctx,
            lambda current: tools.clone_voice(
                current, reference_path, name, consent_class, consent_reference
            ),
        )

    @server.tool()
    async def transcribe(
        ctx: Context[Any, Any],
        path: Annotated[
            str | None, Field(description="A file on the machine VoxForge runs on.")
        ] = None,
        audio_base64: Annotated[
            str | None, Field(description="The audio itself, base64, instead.")
        ] = None,
        filename: Annotated[str | None, Field(description="Its name.")] = None,
        language: Annotated[
            str | None, Field(description="A language code; omit to detect.")
        ] = None,
    ) -> dict[str, object]:
        """Transcribe audio or video to text with timed segments."""
        return await run(
            ctx,
            lambda current: tools.transcribe(
                current, path, audio_base64, filename, language
            ),
        )

    @server.tool()
    async def dub_video(
        path: Annotated[str, Field(description="A video on the VoxForge machine.")],
        target_language: Annotated[str, Field(description="e.g. 'es'.")],
        ctx: Context[Any, Any],
        voices: Annotated[
            list[str] | None,
            Field(description="Voices for the speakers found, in order."),
        ] = None,
    ) -> dict[str, object]:
        """Dub a video into another language. Returns a job id at once."""
        return await run(
            ctx,
            lambda current: tools.dub_video(
                current, path, target_language, list(voices or [])
            ),
        )

    @server.tool()
    async def job_status(
        job_id: Annotated[str, Field(description="From dub_video.")],
        ctx: Context[Any, Any],
    ) -> dict[str, object]:
        """A job's state, stage, progress and, when it is done, its outputs."""
        return await run(ctx, lambda current: tools.job_status(current, job_id))

    @server.tool()
    async def list_voices(ctx: Context[Any, Any]) -> dict[str, object]:
        """The voices, their consent, and which agent each is bound to."""
        agent = agent_name(ctx)
        return await run(ctx, lambda current: tools.list_voices(current, agent))

    @server.tool()
    async def check_health(ctx: Context[Any, Any]) -> dict[str, object]:
        """Whether speech, transcription, models and the job worker are ready."""
        return await run(ctx, tools.check_health)

    return server
