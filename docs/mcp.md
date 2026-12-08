# MCP server

VoxForge is an [MCP](https://modelcontextprotocol.io) server, so an AI agent
can speak, transcribe and dub through it. Each agent can be given a voice of
its own. The design is in [ADR-028](decisions/ADR-028-mcp.md).

> **Keep it on loopback.** On this machine, MCP needs no credential, by
> design: an agent running here is as trusted as you are. When the backend is
> [exposed](api-auth.md), `/mcp` requires the API key, because `transcribe`
> and `dub_video` read files on the host. Never put it on a network you do
> not control without TLS in front of it (a reverse proxy or Tailscale).

## Connecting

Two transports, the same tools on each.

**Streamable HTTP** at `http://127.0.0.1:8756/mcp`, for clients that speak it:

```json
{
  "mcpServers": {
    "voxforge": { "type": "http", "url": "http://127.0.0.1:8756/mcp" }
  }
}
```

**stdio**, for clients that launch a command. `voxforge mcp` proxies stdio to
the running backend, so it needs the stack up:

```json
{
  "mcpServers": {
    "voxforge": { "command": "voxforge", "args": ["mcp"] }
  }
}
```

With the CLI in the container, use `scripts/voxforge` as the command. To reach
an exposed backend, set `VOXFORGE_API_KEY` in the command's environment and
pass `--url`.

The legacy SSE transport is not provided.

## Tools

| Tool | What it does |
|---|---|
| `synthesize` | Speaks text and returns WAV audio and the take id. Watermarked, like every take. With no `voice`, uses the agent's bound voice. `instructions` takes direction notes. |
| `transcribe` | Text and timed segments from a host path or inline base64 audio. |
| `dub_video` | Starts a dub of a host video into another language and returns a job id at once. |
| `job_status` | A job's state, stage and progress, and its outputs when done. |
| `list_voices` | The voices, their consent records, and which agent each is bound to. |
| `clone_voice` | Makes a voice from a recording, given a consent class and, for documented consent, its reference. No CPU engine clones, so today it says so and lists the voices there are. |
| `check_health` | Whether speech, transcription, models and the job worker are ready. |

A refusal is a tool error that says what to do, not a protocol error, so the
agent can act on it.

## A voice per agent

The agent is the client name an MCP client sends when it connects, such as
`claude-code` or `cursor`. Bind a voice to that name, and `synthesize` with no
`voice` speaks in it:

```sh
voxforge agents list                     # names that have connected, and their voices
voxforge agents bind claude-code Narrator
voxforge agents unbind claude-code
```

The same table is in the app under **Settings → Agents**, where a name can be
bound before it first connects. An agent with no bound voice that calls
`synthesize` without one is told how to bind one. It is never given a default
voice, because choosing whose voice an agent speaks in is your decision.

## Host checking

On loopback, `/mcp` accepts only requests whose `Host` header is loopback with
the backend's port. That stops a web page from reaching it through DNS
rebinding. To use another name, such as a reverse proxy's, add it:

```sh
VOXFORGE_MCP_ALLOWED_HOSTS=voxforge.local:8756
```
