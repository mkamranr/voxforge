# `voxforge-engine-diarize`

The Tier-0 speaker diarization engine: sherpa-onnx, CPU only, no account and
no gated weights ([ADR-025](../../../docs/decisions/ADR-025-diarization.md)). In the
container runtime it runs behind the gateway as `engine-diarize`.

It answers one question, **who spoke when**, as a list of turns
`{start, end, speaker}` with zero-based cluster numbers. It does not know
about words or labels. The backend joins turns to the transcript and names
speakers `speaker-1…N` (`voxforge_core.dubbing.speakers`).

## Models

| Part | Model | Licence |
|---|---|---|
| Segmentation | `pyannote/segmentation-3.0`, as converted to ONNX by sherpa-onnx | MIT (CNRS) |
| Embedding | 3D-Speaker CAM++, trained on VoxCeleb (chosen by the M8 spike) | Apache-2.0 |

Both are one catalog entry, `diarize/pyannote-seg3-campplus`:

```sh
voxforge models install diarize pyannote-seg3-campplus
```

Upstream gates the Hugging Face download of the segmentation model behind a
contact form. sherpa-onnx redistributes it as MIT permits, so no user of
VoxForge meets the form.

## In the default stack

Unlike Demucs, this engine needs no compose profile: the models are under
40 MB and run on onnxruntime with no torch. A dub detects its speakers unless
it asks for one speaker, and a dub that wants detection while this engine is
down is refused at stage 1 with the fix.

## Tuning

The window shift (0.25) and the clustering threshold (0.7) are passed by the
backend (`voxforge_core.diarization.service.Settings`), not fixed here. Both
are in the dub's diarize-stage address, so changing either re-diarizes.
`scripts/spike-m8-diarize.py` is how they were chosen; the numbers are in
`docs/benchmarks.md`.
