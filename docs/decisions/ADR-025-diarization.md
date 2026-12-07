# ADR-025 — Diarization: sherpa-onnx, the models, and where it stops

- **Status:** Accepted
- **Date:** 2026-12-07
- **Milestone:** M8
- **Builds on:** [ADR-004](ADR-004-tier0-cpu-engine-tier.md), [ADR-011](ADR-011-engine-process-isolation.md), [ADR-020](ADR-020-separation-and-diarization.md), [ADR-023](ADR-023-incremental-redub.md)

## Context

Until M8 every line of a dub was `speaker-1`. M7 gave each speaker a voice
and let an editor relabel lines by hand. Spec §2 asks for more: a human
editor reviewing a dub "changes wording, not timing … speaker assignment [is]
already right."

ADR-020 ruled out pyannote's pipeline because its weights are gated behind a
Hugging Face account, against §1's "no account, no API key". It named
sherpa-onnx as the non-gated route and warned that tuning it was "a research
task with an uncertain answer". M8 did the research. This records the answer.

## Decision

**A Tier-0 `diarize` engine on sherpa-onnx, in the default stack, with:**

| Part | Choice | Licence |
|---|---|---|
| Segmentation | `pyannote/segmentation-3.0`, as sherpa-onnx converts it to ONNX | MIT (CNRS) |
| Embedding | 3D-Speaker **CAM++**, trained on VoxCeleb | Apache-2.0 |
| Clustering | sherpa-onnx fast clustering, threshold **0.7** | — |
| Window shift | **0.25** of the 10 s window | — |

A dub diarizes by default. The user can instead give the exact count, or say
there is one speaker, which skips the stage and gives M7's output.

### The segmentation weights are gated upstream, and that is acceptable

pyannote publishes `segmentation-3.0` on Hugging Face behind a form asking
for contact details. **The weights are MIT**, as the LICENSE file shipped
with them says, and MIT permits redistribution. sherpa-onnx redistributes the
ONNX conversion on GitHub and its author's ungated Hugging Face mirror. The
catalog fetches the mirror and pins the file by SHA-256, which matches the
GitHub archive's copy. So no VoxForge user meets the form.

This is different from what ADR-020 rejected. There, the *pipeline* needs an
access token at load time. Here, a permissively licensed file is fetched from
a redistribution the licence allows. If the mirror disappears, the hash
identifies the file wherever it is found again.

### Why these models: the spike

Measured on dev-win against VoxConverse dev (CC-BY-4.0, mirrored by
diarizers-community). DER is frame-based, overlap scored, with a 0.25 s
collar. RTF is wall time over audio length, 4 threads. Run with
`scripts/spike-m8-diarize.py`.

**Embedding**, 12 recordings (0.83 h, 1 to 17 speakers), window shift 0.25:

| Embedding | DER, true count | DER, auto @0.5 | RTF |
|---|---|---|---|
| **3D-Speaker CAM++ (English, VoxCeleb)** | **3.5%** | 8.3% | 0.044 |
| 3D-Speaker CAM++ (Chinese and English) | 4.4% | 7.4% | 0.041 |
| 3D-Speaker ERes2Net (English) | 4.3% | 8.0% | 0.113 |
| NeMo TitaNet-small | 4.8% | 10.0% | 0.048 |
| WeSpeaker ResNet34-LM | 15.5% | 18.8% | — |

ERes2Net matched CAM++ for 2.5 times the time. WeSpeaker confused speakers
badly (its RTF was taken alongside other work and is not reported).
TitaNet was close but behind.

**Threshold**, same 12 recordings, auto count:

| Threshold | 0.3 | 0.4 | 0.6 | **0.7** | 0.8 | 0.9 |
|---|---|---|---|---|---|---|
| CAM++ English | 27.3% | 19.1% | 4.0% | **2.9%** | 3.6% | 8.0% |
| CAM++ Chinese and English | 27.4% | 13.6% | 5.0% | **3.5%** | 5.9% | 10.3% |

Lower thresholds split one person into several. At 0.7 the English model
found the right count on 9 of 12 recordings and beat its own true-count
result (2.9% against 3.5%), so automatic detection is the default.

**Held out**: the other 32 recordings in the shard (3.41 h, 1 to 10
speakers), which played no part in the choices above:

| Embedding | DER, true count | DER, auto @0.7 | Right count, auto | RTF |
|---|---|---|---|---|
| **3D-Speaker CAM++ (English, VoxCeleb)** | **5.1%** | **6.0%** | 16 of 32 | 0.042 – 0.046 |
| 3D-Speaker CAM++ (Chinese and English) | 6.1% | 6.2% | 13 of 32 | 0.040 – 0.041 |

Missed speech (0.7%) and false alarms (1.0%) are the same in every row, so
the differences are all speaker confusion. The choice holds out of sample:
the English model is ahead on both counts.

Out of sample, automatic detection no longer beats the true count; it trails
it by 0.9 points and finds the right number on half the recordings. It stays
the default, because a user rarely knows the count, and when they do
`--speakers` uses it. Merging in the review screen fixes the usual mistake,
one person found as two.

**Window shift.** sherpa-onnx's default, 0.1, measured RTF 0.27 on one
recording: 2.7 minutes per 10 minutes of audio, against M8's budget of 30
seconds. 0.25 costs a little accuracy (4.6% to 6.8% DER on that recording,
true count) and measured RTF 0.04 to 0.05 across the spike. 0.5 halved the
time again and doubled the error. 0.25 it is.

### Words to speakers, and the 2 s floor

The engine returns turns. The backend (`dubbing/speakers.py`) joins them to
the transcript's words:

- each word takes the speaker whose turn overlaps it most, and a word in no
  turn takes the nearest one;
- clusters with less than **2 s** of speech in the whole file are folded
  away first, and their words go to the nearest remaining turn;
- labels are `speaker-1…N` in order of first appearance.

The segmenter then breaks at every change of speaker, so a subtitle event
never holds two people's words.

### Overlap is a known limitation

When two people talk at once, the word goes to the turn that covers more of
it, and one voice speaks it. A dub cannot say two things at once, and nothing
in M8 tries to.

### The consent boundary

Diarization finds *who speaks when*. **It never creates a voice profile from
a source speaker.** The review screen plays each speaker's longest line from
the original audio so an editor can tell who `speaker-3` is. That sample is
served for listening, not stored, and it is not a cloning input. Cloning a
person in the source still needs a profile with a consent record (spec §6.1),
made the usual way.

## Rejected

- **pyannote's own pipeline.** It is the most accurate option, but it needs a
  Hugging Face token at load time (ADR-020).
- **`reverb-diarization-v1`**, the other segmentation model sherpa-onnx
  ships. Its licence is non-commercial, which VoxForge's AGPL-3.0 (ADR-001)
  cannot carry.
- **Our own embedding-and-clustering code.** ADR-020 costed it at a
  milestone of its own. The spike found an off-the-shelf pair at 6.0% DER held out,
  which leaves nothing for that milestone to win.
- **A per-language embedding choice.** VoxConverse is mostly English, so
  this spike cannot say whether the bilingual model wins on Chinese, or
  either model on Arabic. A per-language switch with no numbers behind it
  would be a guess. The bilingual model stays one catalog entry away if
  measurement later says so.

## Costs

1. **Accuracy outside English is unmeasured.** The figures above are for
   mostly English broadcast speech. The editor can fix what is wrong by
   listening, merging and relabelling, and the review screen asks them to
   check.
2. **Music under speech makes false speakers** when separation is off, which
   is the default (ADR-020). The vocals stem is diarized whenever one exists.
3. **The engine has to be running.** It is in the default stack. A dub that
   wants detection when the engine is down is refused at stage 1 with the
   fix, and "one speaker" still works without it.
