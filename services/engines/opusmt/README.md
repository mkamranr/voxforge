# `voxforge-engine-opusmt`

The Tier-0 machine translation engine: Opus-MT on CTranslate2
([ADR-019](../../../docs/decisions/ADR-019-machine-translation-engine.md)).
In the container runtime it runs behind the gateway as `engine-opusmt`.

## Models

One model per direction, `en-de`, `en-fr`, and so on, each a catalog entry
with its own licence. What is installed is **Helsinki-NLP's original Marian
release archive**, the one each Hugging Face model card links to as "original
weights", checked against a SHA-256 in the catalog.

The first `load` of a pair converts that archive into `ct2-int8/` beside it,
using CTranslate2's own `OpusMTConverter`. That needs numpy and pyyaml, not
PyTorch. It takes about two seconds and produces an int8 model of about 80 MB.
Later loads skip straight to loading. The conversion is built in a private
directory and moved into place in one rename, so the backend and the worker
loading the same pair at once cannot leave a half-written model behind.
Uninstalling the model removes the conversion with it.

## Protocol

Newline-delimited JSON on stdin and stdout, as the other engines. Output is
ASCII with escapes, so no encoding has to be agreed between processes.

| Method | Params | Result |
|---|---|---|
| `ping` | — | `{"pong", "loaded"}` |
| `load` | `model_dir`, `threads` | `{"model"}` |
| `translate` | `texts` (list of strings), `beam_size` | `{"texts"}`, same length and order |
| `unload` | — | `{}` |
| `shutdown` | — | process exits |

Blank input lines come back blank and are never sent to the model: a Marian
model asked to translate nothing tends to produce something.

Error codes: `model_not_found` (no such directory), `model_unusable` (no single
archive, or an archive without its tokenisers), `bad_request`, `engine_error`.

## Tests

`tests/` runs under the root suite with CTranslate2 and SentencePiece behind
seams, so it needs neither. The real runtime was checked by hand against the
`en-de` archive: conversion, then "Where is the train station?" → "Wo ist der
Bahnhof?" over the protocol.
