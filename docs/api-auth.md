# Access and sharing

By default VoxForge is reachable from this computer only, and asks for no
credential. To use it from another device, expose it. Every request then
needs a credential, including requests from this computer. The design is in
[ADR-029](decisions/ADR-029-access-gates.md).

## Two modes

| | Closed (default) | Exposed |
|---|---|---|
| Listens on | `127.0.0.1` | every interface |
| Credential | none | the API key, or the share PIN |
| Turned on by | nothing | `VOXFORGE_EXPOSE=1`, `voxforge serve --expose`, or `compose.headless.yaml` |

Exposure is decided by configuration, not by where a request comes from. In
a container every request arrives from the Docker bridge, so the address says
nothing about whether it came from this machine.

The backend refuses to start exposed without an API key.

## The API key

A long secret you set in the environment, which reaches every route:

```sh
export VOXFORGE_API_KEY=$(openssl rand -hex 32)   # at least 32 characters
```

Send it as a bearer token:

```sh
curl -H "Authorization: Bearer $VOXFORGE_API_KEY" http://server:8756/v1/voices
```

The key lives in the environment only. It is never written to the database
or to a settings file.

## The share PIN

A six-digit PIN for handing to someone who should be able to *use* the studio
but not administer it. Turn sharing on in **Settings → Sharing**, or:

```sh
curl -X POST -H "Authorization: Bearer $VOXFORGE_API_KEY" http://server:8756/v1/sharing
# {"pin": "482913"}
```

It is shown once. It is made fresh each time sharing is turned on, held in
memory only, and forgotten when sharing is turned off or the backend restarts.
Send it in a header:

```sh
curl -H "X-VoxForge-PIN: 482913" http://server:8756/v1/jobs
```

After five wrong PINs in a minute from one address, that address is refused
for a minute.

## What each credential reaches

Every route has a class, and a route without one is refused when exposed. A
test over the app's route table fails if any route is unclassed.

| Class | Examples | No credential | PIN | API key |
|---|---|---|---|---|
| Open | `/healthz` | yes | yes | yes |
| Consumption | speak, transcribe, list voices and models, read and edit dubs and books, jobs, export a project, `/v1/audio/*` | no | yes | yes |
| Administration | install and remove models, create and delete voices, settings, sharing, agent bindings, open a project, host paths, `/mcp` | no | no | yes |

Administration is everything that reads or writes host paths, changes what
is installed, or changes who can do what.

A refusal says which credential is needed: `401` for none or a wrong one,
`403` for a PIN on an administration route, and `429` while an address is
locked out.

## WebSockets

Browsers cannot set headers on a WebSocket, so there the credential is sent
as a subprotocol, beside `voxforge`:

```js
new WebSocket(url, ["voxforge", `voxforge.key.${apiKey}`]);   // or voxforge.pin.<pin>
```

A credential in the URL would end up in logs; a subprotocol does not, and the
server never echoes it back.

## Running exposed

**With Docker**, layer the headless file over the main one:

```sh
VOXFORGE_API_KEY=$(openssl rand -hex 32) \
  docker compose -f compose.yaml -f compose.headless.yaml up -d
```

**Without Docker**, from a checkout:

```sh
VOXFORGE_API_KEY=... uv run voxforge serve --expose
```

Put TLS in front before it crosses a network you do not control: the key and
the PIN travel in headers. A reverse proxy or Tailscale both work. For browser
access from another origin, list it in `VOXFORGE_ALLOWED_ORIGINS`.
