# ADR-028 — MCP, and a voice per agent

- **Status:** Accepted
- **Date:** 2026-12-08
- **Milestone:** M10
- **Builds on:** [ADR-016](ADR-016-job-store.md), [ADR-027](ADR-027-openai-compatible-api.md), [ADR-029](ADR-029-access-gates.md)

## Context

Spec §2 asks for "an MCP server so coding agents can synthesize and transcribe
locally". §3 names the tools: `synthesize`, `clone_voice`, `transcribe`,
`dub_video`, `list_voices` and `check_health`, "plus per-agent voice binding so
different agents speak in different voices". §7 says the MCP transport "is
unauthenticated by design", belongs behind loopback, Tailscale or TLS, and
needs a host allowlist against DNS rebinding.

MCP has changed transports once already: the HTTP+SSE transport was replaced
by Streamable HTTP. Agents run it two ways, as a subprocess speaking stdio,
or as a URL.

## Decision

### The SDK and the transports

The official `mcp` Python SDK (MIT), pinned at 2.3.0. One `MCPServer` (the
2.x name for what 1.x called `FastMCP`) is built in `voxforge_api.mcp` and
served two ways:

- **Streamable HTTP at `/mcp`**, mounted in the FastAPI app, so it shares the
  port, the services and the access model (ADR-029).
- **stdio through `voxforge mcp`**, for agents that launch their tools as
  subprocesses. It is a thin proxy to the running backend's `/mcp`, not a
  second backend: two processes holding one data directory would each start a
  worker, which ADR-015 forbids.

The legacy SSE transport is not served.

### The tools

The six the spec names, and `job_status`:

| Tool | Does |
|---|---|
| `synthesize` | Text, an optional voice and an optional direction note → audio content and the take id. Watermarked, a take like any other |
| `clone_voice` | A reference recording, a name and a **consent class** → a profile. "Documented consent" also requires the reference text. Nothing is defaulted |
| `transcribe` | A path or an upload → text, segments and the transcript id |
| `dub_video` | A path, a target language and voices → a job id. It returns at once |
| `job_status` | A job id → state, stage, progress and, when done, the outputs |
| `list_voices` | The profiles, with consent class and whether each is bound to an agent |
| `check_health` | The `/healthz` document: engines, models, worker |

`job_status` is the one addition: a dub takes minutes, and a tool call that
blocks for minutes is cut off by most agents' timeouts.

### A voice per agent

The agent is the client name an MCP client sends in `initialize`
(`clientInfo.name`). A binding maps that name to a voice profile, and is stored
in an `agent_binding` table that also records when each name was last seen, so
Settings can offer the names that have actually connected. `synthesize`
without a voice uses the binding. An unbound agent calling it without a voice
gets an error naming the agent and the command that binds it. It does not get
a default voice: two agents falling back to the same default is the situation
the binding exists to prevent.

Bindings are set from Settings, `voxforge agents bind <name> <voice>`, and the
API.

### The host allowlist

`/mcp` rejects requests whose `Host` is not `127.0.0.1`, `localhost` or `[::1]`
with the backend's port, or a host listed in `VOXFORGE_MCP_ALLOWED_HOSTS`. A
web page that rebinds its own domain to 127.0.0.1 therefore cannot drive the
tools from the user's browser. The SDK's transport security settings do the
check.

The allowlist applies on loopback. Exposed, every `/mcp` request already
needs the API key, which a rebinding page cannot know, and the names LAN
clients use for the host are not knowable in advance, so the key does the
work there. `Origin` is checked alongside `Host` on loopback.

### Authentication

On loopback, none, as §7 says. When the backend is exposed (ADR-029), `/mcp`
is an administration route and needs the API key: `transcribe` and
`dub_video` read paths on the host, which §7 counts as RCE-class. This
narrows §7's "unauthenticated by design" to the loopback case, and
`docs/mcp.md` says so.

## Rejected

- **The legacy HTTP+SSE transport.** Deprecated by the protocol; current
  clients speak Streamable HTTP or stdio.
- **A standalone MCP process with its own services.** It would load its own
  engines and start its own worker beside the backend's.
- **Binding by a custom header.** Agents' MCP configurations rarely let users
  set headers; every client sends `clientInfo.name`.
- **A blocking `dub_video`.** It would exceed agents' tool timeouts on any
  real video.
- **MCP unauthenticated when exposed.** A path-reading tool open to the
  network is the RCE-class exposure §7 exists to prevent.

## Costs

- `clientInfo.name` is chosen by the client, not verified. Two agents that
  give the same name share a binding, and an agent can claim another's name.
  A binding picks a voice. It grants nothing, so this is a matter of identity,
  not security, and the docs say so.
- The stdio proxy needs the backend running. `voxforge mcp` says so and exits
  non-zero if it is not.
- The protocol is still young. The SDK is pinned, and the contract tests use
  the SDK's own client.
