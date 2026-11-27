# ADR-021 — ffmpeg is fetched into the model cache, LGPL build

- **Status:** Accepted
- **Date:** 2026-08-28
- **Milestone:** M6
- **Builds on:** [ADR-001](ADR-001-license.md), [ADR-008](ADR-008-tier0-tts-engine.md)

## Context

M6 is the first milestone that needs a **binary VoxForge does not build**.
Reading a video container, extracting its audio, resampling it, and muxing a
new audio track back in are all ffmpeg's job, and reimplementing any of it is
not a serious option.

Everything VoxForge has depended on so far arrived either as a Python wheel
into a managed environment (ADR-003) or as model weights into the
content-addressed cache built in M2. An executable is neither.

## Decision

**Fetch a static LGPL-licensed ffmpeg into the existing model cache.**

Two decisions in one sentence — how it arrives, and which build.

## How it arrives

The options were `PATH`, bundling, or fetching.

**Require it on `PATH`.** Free to implement. It also breaks spec §2 for exactly
the person §2 describes: *"a non-technical user opens the app, drops in a
10-minute video, and exports a professionally dubbed version... without reading
documentation"*. That user does not have ffmpeg on their `PATH` and will not
enjoy being told to get it. A north star that only holds for people who already
have developer tools installed is not the north star that was written down.

**Bundle it in the installer.** Best first-run experience — nothing to fetch,
nothing to fail. It grows every installer on every platform whether or not the
user ever dubs anything, and it moves the licence obligation into the shipped
artefact, where it has to be satisfied for every download rather than for the
users who opted into dubbing.

**Fetch into the model cache.** Chosen. The cache from M2 already does the
three things this needs and does them for models today: resumable downloads
with an accurate ETA (§9 requires both), per-item disk usage reporting with
safe eviction, and an uninstall that removes what it installed **and says what
it removed** (§9 again). A second acquisition mechanism would have to implement
all three a second time, and would be the one that is less well tested.

Treating a binary as a cache artefact is a small stretch of what the cache was
built for. It is a smaller stretch than a parallel downloader.

## Which build

**LGPL, not GPL.** This is deliberate and it is not about avoiding copyleft in
general — VoxForge is AGPL-3.0-or-later by ADR-001 and already ships a GPL-3.0
Tier-0 TTS engine by ADR-008.

It is about keeping the obligations attached to a **downloaded, separately
licensed artefact** rather than entangling them with the distribution story of
the application itself. The LGPL build does everything M6 asks for — demux,
mux, resample, probe — so the GPL build's extra components buy nothing here.
Taking on stronger obligations for capabilities that go unused would be a cost
with no matching benefit.

As with ADR-008, **the licence is verified against the artefact that is
actually downloaded, not recalled from memory.** ADR-008 exists partly because
that distinction mattered once already.

The NOTICE file records ffmpeg, its version, its licence, and where the build
came from, alongside the entries for Piper and Whisper.

## Failing well

ffmpeg's absence is checked in **stage 1** of the dub job, alongside every
other cheap precondition, and reported with what is missing and what will fix
it. This follows the reasoning `jobs/kinds/synthesize.py` gives for doing all
knowable validation in `plan()`: a forty-minute pipeline failing at the mux
stage for a missing binary that was absent at submission is the worst available
outcome, and it is entirely avoidable.

Verification of the downloaded binary is by content hash, as the model cache
already does for weights. A binary fetched over the network and executed is a
more serious thing to get wrong than a set of weights, so the check is not
optional and a mismatch is fatal rather than a warning.

## The cost that was accepted

**A platform matrix of binaries to source and verify.** Five targets
(`darwin-x86_64`, `darwin-arm64`, `linux-x86_64`, `linux-aarch64`,
`windows-x86_64`), each needing a static LGPL build from a source we are
willing to stand behind, each pinned by hash. This is ongoing maintenance —
when one of those sources stops publishing, it becomes someone's afternoon.

**A first-run download that is not small**, on top of the model downloads M6
already adds. The mitigation is that it happens once, is resumable, and is
reported honestly rather than hidden behind a spinner.

**A binary in the cache is a new class of thing.** Eviction has to know it is
not evictable while a dub is running, and the uninstall report has to name it
as a program rather than as a model.

## Amendment (M6, after ADR-018) — the image is the distribution

- **Date:** 2026-11-26
- **Status:** Accepted, replaces "How it arrives" above. "Which build" and
  "Failing well" stand.

ADR-018 made Docker the only runtime after this ADR was accepted, and before
the fetcher was built: only the lookup existed. That changes the comparison in
"How it arrives". Bundling was rejected because it grew every installer
whether or not the user dubbed anything. With containers the api image is the
installer, it is already several GB, and a static ffmpeg adds about 130 MB to
the download (unmeasured in the built image). Fetching on first run would mean
a second mechanism inside a container whose purpose is to arrive complete.

**ffmpeg is copied into the api image at build time.**

- A build stage downloads a **dated** BtbN LGPL static build, never a
  `latest` tag, for `linux64` or `linuxarm64` according to `TARGETARCH`. It
  checks the archive against a SHA-256 written in `services/api/Dockerfile`, and
  keeps `ffmpeg`, `ffprobe` and the licence file in `/opt/ffmpeg`. A mismatch
  fails the build.
- The image sets `VOXFORGE_FFMPEG_DIR=/opt/ffmpeg`. `media/tools.py` looks
  there and then on `PATH`. `PATH` is only for host test runs. The model-cache
  lookup is removed, so there is one mechanism.
- The licence was read from the downloaded archive, as this ADR requires:
  LGPL version 3. NOTICE names the build and the release.
  `tests/unit/test_api_image_ffmpeg.py` fails if the pin stops being dated,
  loses a checksum, moves to a GPL flavour, or drifts from NOTICE.

### What this costs instead

- **The platform matrix shrinks to two** (Linux amd64 and arm64), because
  macOS and Windows run the Linux image. That is most of what "The cost that
  was accepted" described, and it goes away.
- **BtbN prunes old autobuilds.** A pinned release eventually disappears, and
  the build then fails at the checksum stage's download. That is the right
  failure. The fix is a deliberate bump of five values and NOTICE, and M9's
  published images remove the problem for users, who will pull rather than
  build.
- **No `libx264`**, which the LGPL build does not have. Nothing in M6 encodes
  video: stage 9 copies the video stream and encodes audio with ffmpeg's native
  AAC encoder. The real-ffmpeg integration test now makes its fixture with
  `mpeg4`, so it runs on the binary users get. It has been run against the
  Windows build from the same pinned release.
