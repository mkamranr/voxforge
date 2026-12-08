# ADR-029 — Access gates, and exposure as configuration

- **Status:** Accepted
- **Date:** 2026-12-08
- **Milestone:** M10
- **Builds on:** [ADR-018](ADR-018-containerised-runtime.md), [ADR-027](ADR-027-openai-compatible-api.md), [ADR-028](ADR-028-mcp.md)

## Context

Spec §7:

> Backend binds to loopback only by default; no key, PIN, or header needed for
> local tools. Two independent, inert-by-default gates for non-loopback access:
> a per-session **share PIN** (6 digits, regenerated each time sharing is
> enabled, never persisted) for consumption routes, and a durable **API key**
> env var for everything including WebSockets. Routes that touch host paths,
> settings, or model installation are RCE-class. They are reachable from
> loopback or with the API key only — never with a brute-forceable PIN.

Until now the backend could not be reached beyond loopback at all, and the
code says that will last until the gates exist (`config.py`, `compose.yaml`,
`STRUCTURE.md`). Headless mode (§3) is the reason to build them: a GPU box
that only its own console can reach is not much of a server.

The spec phrases the rule by peer: loopback needs nothing, everything else
needs a gate. In the container runtime (ADR-018) the peer says nothing. A
request from the host's own browser arrives at the api container from the
bridge gateway, the same as a request from another machine through a widened
publish.

## Decision

### Two modes, chosen by configuration

- **Closed** (default): unchanged. The publish is `127.0.0.1` (the compose
  file, held by a test), the host bind is loopback, and no credential is
  asked for.
- **Exposed**: `VOXFORGE_EXPOSE=1`, set by `compose.headless.yaml` (which
  also publishes on `0.0.0.0`) or by `voxforge serve --expose` (which binds
  `0.0.0.0` on a host). **Every** request needs a credential, from loopback
  too. The backend refuses to start exposed without `VOXFORGE_API_KEY`.

Exposure is decided by the operator, who knows how the port is published,
not by the request, which in a container cannot tell.

### Route classes

Every route is **consumption** or **administration**, declared beside the
route and collected into a table at startup.

- **Administration**: anything that touches host paths (`/v1/transcribe` with
  a path, `/v1/dubs` and `/v1/books` from a path, `voxproj` import from a
  path), settings, model installation and removal, sharing itself, deletes,
  debug and metrics routes, and `/mcp` (ADR-028).
- **Consumption**: everything else. That includes synthesis, the
  OpenAI-compatible routes (ADR-027), uploads, reads, job progress and
  downloads.

A route with no class is refused in exposed mode (deny by default), and a test
over the app's route table fails if any route lacks one. `/healthz` is the
one route open without a credential, and it reveals nothing beyond up or down
when exposed.

### The credentials

- **API key**: `VOXFORGE_API_KEY`, environment only, at least 32 characters,
  compared in constant time. HTTP sends `Authorization: Bearer <key>`;
  WebSockets send it as a subprotocol (`voxforge.key.<key>`), so it never
  appears in a URL or an access log. It opens every route.
- **Share PIN**: 6 random digits from `secrets`, made by `POST /v1/sharing`
  (an administration route), held in memory, never written to disk or logs.
  Turning sharing off, or restarting, discards it. Sent as `X-VoxForge-PIN`.
  It opens consumption routes only. After 5 failed attempts in a minute from
  one peer, that peer is refused for 60 s, and every failure is logged without
  the attempted value. In a container the peer may be the bridge for everyone,
  in which case the limit is global. That is still the safe direction.

### CORS

Unchanged in closed mode. In exposed mode, origins beyond the app's own come
from `VOXFORGE_ALLOWED_ORIGINS` only, and credentials remain disallowed:
neither gate uses cookies.

## Rejected

- **Trusting the peer address.** In a container it is the bridge for every
  caller, so "loopback needs nothing" would either open everything or close
  the desktop app.
- **A PIN for administration routes.** Six digits are a million guesses; the
  spec forbids it, and so does arithmetic.
- **Persisting the PIN, or deriving it from the key.** A PIN that survives a
  restart is a weak password, not a share.
- **The key in a query string for WebSockets.** Browsers cannot set headers
  on WebSockets, but query strings end up in logs and proxies; the
  subprotocol is the standard workaround.
- **Exposure with only a PIN.** Nothing could then administer the server
  remotely, and an operator would reach for widening the PIN.

## Costs

- Exposed mode asks local tools for the key as well. A user on the server's
  own console sets the key once in their environment. That is the price of not
  trusting the peer.
- The first-party UI cannot yet talk to an exposed backend: §7's short-lived
  session exchange is for a UI on another machine, and that UI is out of scope
  in M10. The desktop app keeps using the closed local stack.
- Every new route must be classed, a small tax the route-table test makes
  impossible to skip.
