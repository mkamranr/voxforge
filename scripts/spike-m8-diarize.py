r"""M8 spike: choose the embedding model and threshold for diarization.

Runs the diarize engine over VoxConverse dev (CC-BY-4.0, mirrored as parquet by
diarizers-community on Hugging Face) and reports DER and RTF per configuration.

DER here is the standard definition, frame-based at 10 ms: (missed speech +
false alarm + speaker confusion) / reference speech. Overlapping speech is
scored, a 0.25 s collar either side of every reference boundary is excluded,
and reference speakers are mapped to hypothesis speakers by the assignment
that maximises overlap (Hungarian). This matches md-eval's conventions to
within rounding, which is all a model choice needs.

Neither the data nor the models are committed. Run from the repo root:

    uv run --project services/engines/diarize --with pyarrow --with soundfile \\
        --with scipy python -I scripts/spike-m8-diarize.py \\
        --data ../voxforge-data/voxconverse/dev-00000.parquet \\
        --models ../voxforge-data/models --files 12 --oracle
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import tempfile
import time
import wave
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

FRAME = 0.01
COLLAR = 0.25
RATE = 16_000
SEGMENTATION = "sherpa-onnx-pyannote-segmentation-3-0/model.onnx"


@dataclass(frozen=True)
class Recording:
    """One VoxConverse file, decoded, with its reference turns."""

    name: str
    wav: Path
    seconds: float
    reference: list[tuple[float, float, str]]

    @property
    def speakers(self) -> int:
        """The true speaker count."""
        return len({s for _, _, s in self.reference})


def load_recordings(
    parquet: Path, limit: int, scratch: Path, skip: int = 0
) -> list[Recording]:
    """Decode ``limit`` recordings after the first ``skip`` to 16 kHz mono WAV."""
    import pyarrow.parquet as pq
    import soundfile as sf

    table = pq.read_table(parquet)
    out: list[Recording] = []
    for row in table.slice(skip, limit).to_pylist():
        audio, rate = sf.read(io.BytesIO(row["audio"]["bytes"]), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        if rate != RATE:
            raise SystemExit(f"{row['audio']['path']}: {rate} Hz, expected {RATE}")
        name = Path(row["audio"]["path"] or f"rec{len(out)}").stem
        path = scratch / f"{name}.wav"
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(RATE)
            handle.writeframes(pcm.tobytes())
        reference = list(
            zip(
                row["timestamps_start"],
                row["timestamps_end"],
                row["speakers"],
                strict=True,
            )
        )
        out.append(Recording(name, path, len(audio) / RATE, reference))
    return out


def _frames(
    turns: Sequence[tuple[float, float, str]], total: int
) -> tuple[list[str], np.ndarray]:
    labels = sorted({s for _, _, s in turns})
    grid = np.zeros((total, len(labels)), dtype=bool)
    for start, end, speaker in turns:
        a, b = round(start / FRAME), round(end / FRAME)
        grid[max(a, 0) : min(b, total), labels.index(speaker)] = True
    return labels, grid


def der(
    reference: Sequence[tuple[float, float, str]],
    hypothesis: Sequence[tuple[float, float, str]],
    seconds: float,
) -> tuple[float, float, dict[str, float]]:
    """Return (error seconds, scored reference seconds, components)."""
    from scipy.optimize import linear_sum_assignment

    total = int(np.ceil(seconds / FRAME)) + 1
    _, ref = _frames(reference, total)
    _, hyp = (
        _frames(hypothesis, total) if hypothesis else ([], np.zeros((total, 0), bool))
    )

    scored = np.ones(total, dtype=bool)
    pad = round(COLLAR / FRAME)
    for start, end, _ in reference:
        for edge in (start, end):
            i = round(edge / FRAME)
            scored[max(i - pad, 0) : min(i + pad, total)] = False
    ref, hyp = ref[scored], hyp[scored]

    n_ref, n_hyp = ref.sum(axis=1), hyp.sum(axis=1)
    overlap = ref.T.astype(np.int64) @ hyp.astype(np.int64)
    rows, cols = linear_sum_assignment(-overlap) if overlap.size else ([], [])
    mapped = np.zeros(ref.shape[0], dtype=np.int64)
    for r, c in zip(rows, cols, strict=True):
        mapped += ref[:, r] & hyp[:, c]

    miss = np.maximum(n_ref - n_hyp, 0).sum()
    false_alarm = np.maximum(n_hyp - n_ref, 0).sum()
    confusion = (np.minimum(n_ref, n_hyp) - mapped).sum()
    parts = {"miss": miss * FRAME, "fa": false_alarm * FRAME, "conf": confusion * FRAME}
    return (miss + false_alarm + confusion) * FRAME, n_ref.sum() * FRAME, parts


@dataclass
class Result:
    """One configuration's totals over every recording."""

    embedding: str
    mode: str
    der: float
    miss: float
    fa: float
    conf: float
    rtf: float
    count_exact: int
    files: int


def run(
    engine_cls: type,
    segmentation: Path,
    embedding: Path,
    recordings: Sequence[Recording],
    *,
    oracle: bool,
    threshold: float,
    window_shift: float,
) -> Result:
    """Diarize every recording with one configuration and score it."""
    engine = engine_cls()
    engine.load(segmentation, embedding, window_shift=window_shift)
    err = ref_total = audio = wall = 0.0
    parts = {"miss": 0.0, "fa": 0.0, "conf": 0.0}
    exact = 0
    for rec in recordings:
        began = time.perf_counter()
        out = engine.diarize(
            rec.wav, speakers=rec.speakers if oracle else None, threshold=threshold
        )
        wall += time.perf_counter() - began
        audio += rec.seconds
        hyp = [(t.start, t.end, f"h{t.speaker}") for t in out.turns]
        e, r, p = der(rec.reference, hyp, rec.seconds)
        err, ref_total = err + e, ref_total + r
        for k in parts:
            parts[k] += p[k]
        exact += out.speakers == rec.speakers
    mode = "oracle" if oracle else f"auto@{threshold:.2f}"
    return Result(
        embedding.stem,
        mode,
        err / ref_total,
        parts["miss"] / ref_total,
        parts["fa"] / ref_total,
        parts["conf"] / ref_total,
        wall / audio,
        exact,
        len(recordings),
    )


def configurations(
    embeddings: Sequence[Path], thresholds: Sequence[float], oracle: bool
) -> Iterator[tuple[Path, bool, float]]:
    """Every embedding, with the true count first if asked, then each threshold."""
    for embedding in embeddings:
        if oracle:
            yield embedding, True, 0.5
        for threshold in thresholds:
            yield embedding, False, threshold


def main() -> int:
    """Run the spike."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--models", type=Path, required=True)
    parser.add_argument("--files", type=int, default=12)
    parser.add_argument(
        "--skip", type=int, default=0, help="held-out runs skip the tuning files"
    )
    parser.add_argument(
        "--embedding",
        action="append",
        default=[],
        help="model file name; repeatable; default every *.onnx",
    )
    parser.add_argument("--threshold", type=float, action="append", default=[])
    parser.add_argument("--window-shift", type=float, default=0.1)
    parser.add_argument(
        "--oracle", action="store_true", help="also run with the true count"
    )
    parser.add_argument("--json", type=Path, help="write results here too")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "services/engines/diarize/src"))
    from voxforge_engine_diarize.engine import DiarizeEngine

    embeddings = (
        [args.models / e for e in args.embedding]
        if args.embedding
        else sorted(args.models.glob("*.onnx"))
    )
    thresholds = args.threshold or [0.5]
    results: list[Result] = []
    with tempfile.TemporaryDirectory() as scratch:
        recordings = load_recordings(args.data, args.files, Path(scratch), args.skip)
        hours = sum(r.seconds for r in recordings) / 3600
        counts = sorted(r.speakers for r in recordings)
        print(
            f"{len(recordings)} recordings, {hours:.2f} h, speakers {counts}",
            flush=True,
        )
        for embedding, oracle, threshold in configurations(
            embeddings, thresholds, args.oracle
        ):
            result = run(
                DiarizeEngine,
                args.models / SEGMENTATION,
                embedding,
                recordings,
                oracle=oracle,
                threshold=threshold,
                window_shift=args.window_shift,
            )
            results.append(result)
            print(
                f"{result.embedding:58} {result.mode:10} DER {result.der:6.1%} "
                f"(miss {result.miss:5.1%} fa {result.fa:5.1%} "
                f"conf {result.conf:5.1%}) "
                f"RTF {result.rtf:.3f}  count {result.count_exact}/{result.files}",
                flush=True,
            )
    if args.json:
        args.json.write_text(json.dumps([r.__dict__ for r in results], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
