# `voxforge-engine-diarize`

The Tier-0 speaker diarization engine: sherpa-onnx, CPU only, no account and
no gated weights (ADR-020's M7 amendment, and ADR-025 once written). In the
container runtime it runs behind the gateway as `engine-diarize`.

It answers one question, **who spoke when**, as a list of turns
`{start, end, speaker}` with zero-based cluster numbers. It does not know
about words or labels. The backend joins turns to the transcript and names
speakers `speaker-1…N` (`voxforge_core.dubbing.speakers`).

## Models

| Part | Model | Licence |
|---|---|---|
| Segmentation | `pyannote/segmentation-3.0`, as converted to ONNX by sherpa-onnx | MIT (CNRS) |
| Embedding | Chosen by the M8 spike; see `docs/benchmarks.md` | Apache-2.0 or CC-BY-4.0 |

Upstream gates the Hugging Face download of the segmentation model behind a
contact form. sherpa-onnx redistributes it as MIT permits, so no user of
VoxForge meets the form.

## Status

M8 work in progress: the adapter (`engine.py`) exists and the spike uses it.
The worker entry point, manifest and image follow once the spike has chosen
the embedding model.
