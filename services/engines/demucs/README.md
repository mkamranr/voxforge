# `voxforge-engine-demucs`

The Tier-0 source separation engine: Demucs `htdemucs`, CPU only
([ADR-020](../../../docs/decisions/ADR-020-separation-and-diarization.md)).
In the container runtime it runs behind the gateway as `engine-demucs`.

## Opt-in, twice

ADR-020's amendment measured `htdemucs` at RTF 1.39 on the slowest supported
machine, which is more than spec §2's whole budget for a dub. So:

- a dub separates only when its request says `separate: true`, and
- this service sits in the `separation` compose profile, so a plain
  `docker compose up` neither builds its image (PyTorch, about a gigabyte) nor
  starts it:

  ```sh
  docker compose --profile separation up -d engine-demucs
  ```

A dub that asks for separation while the engine is not running is refused at
stage 1, and the message includes that command.

## What it does

`separate` reads a 16-bit PCM WAV at 44.1 kHz, which the api container's
ffmpeg extracts at that rate, and writes two stems beside it:

- `vocals` is transcribed and replaced by the dub;
- `bed` is drums, bass and other summed, and is mixed back under the new voice
  (spec §3's background preservation).

Mono input is widened to stereo, because the model is stereo. Output is clipped
rather than wrapped, so a stem that overshoots full scale does not click.

## Protocol

| Method | Params | Result |
|---|---|---|
| `ping` | — | `{"pong", "loaded"}` |
| `load` | `model_dir`, `threads` | `{"model"}` |
| `separate` | `audio_path`, `vocals_path`, `bed_path`, `shifts` | `{"duration_s", "sample_rate", "stems"}` |
| `unload` | — | `{}` |
| `shutdown` | — | process exits |

## The checkpoint

`955717e8-8726e21a.th` from Meta's Demucs release, pinned by SHA-256 in the
catalog. Its name carries the first eight hex digits of that hash, and they
matched when it was downloaded. A Demucs checkpoint pickles its model class,
so it is loaded with `weights_only=False`. That is only acceptable because the
model cache verifies the file before installing it.

## Environment

Locked for Linux only, with CPU builds of `torch` and `torchaudio` from
PyTorch's own index, both pinned to the 2.11 line together. Docker is the
runtime (ADR-018), and a universal lock would have to satisfy macOS x86_64,
where no current torch wheel exists.

## Tests

`tests/` runs under the root suite with the model behind a seam. The real model
was checked by hand on Windows with the same torch line: a 20-second mix
separated into four stems in about 19 seconds, load included.
