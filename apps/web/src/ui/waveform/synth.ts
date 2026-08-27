/**
 * Deterministic synthetic audio, for tests and for the component gallery.
 *
 * Generated rather than committed as a file. A real clip would need a licence
 * checked and recorded in NOTICE, would put binary media in a repository whose
 * .gitignore deliberately excludes it (spec rule 9), and would make the
 * waveform's appearance depend on an opaque blob. This is reproducible, is a
 * few lines, and can be shaped to exercise the cases that matter -- silence,
 * transients, a decaying tail.
 *
 * Real audio arrives in M2. This is a fixture, not a substitute.
 */

export interface SweepOptions {
  /** Length in seconds. */
  readonly duration?: number;
  readonly sampleRate?: number;
  /** Start and end of the frequency sweep, in Hz. */
  readonly fromHz?: number;
  readonly toHz?: number;
  /** Seed for the noise component, so output is repeatable. */
  readonly seed?: number;
}

/** Small deterministic PRNG. Not for anything but fixtures. */
function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * A frequency sweep with an amplitude envelope, brief silence, and a transient.
 *
 * Shaped deliberately: the silence proves a flat region renders as a flat line
 * rather than as noise, and the transient proves min/max reduction preserves a
 * spike that averaging would erase.
 */
export function synthesizeSweep({
  duration = 3,
  sampleRate = 8000,
  fromHz = 110,
  toHz = 880,
  seed = 1,
}: SweepOptions = {}): Float32Array {
  const count = Math.max(1, Math.floor(duration * sampleRate));
  const samples = new Float32Array(count);
  const random = mulberry32(seed);

  for (let index = 0; index < count; index += 1) {
    const progress = index / count;
    const time = index / sampleRate;

    // Silent gap in the middle third-ish.
    if (progress > 0.45 && progress < 0.55) {
      samples[index] = 0;
      continue;
    }

    const frequency = fromHz + (toHz - fromHz) * progress;
    const envelope = Math.sin(Math.PI * progress) ** 0.6;
    const noise = (random() - 0.5) * 0.04;

    let value = Math.sin(2 * Math.PI * frequency * time) * envelope * 0.7 + noise;

    // A single transient, to prove peak reduction keeps it.
    if (index === Math.floor(count * 0.72)) value = 0.98;

    samples[index] = Math.max(-1, Math.min(1, value));
  }

  return samples;
}
