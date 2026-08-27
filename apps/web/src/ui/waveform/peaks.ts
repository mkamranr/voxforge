/**
 * Peak reduction for waveform display.
 *
 * A minute of audio at 48 kHz is nearly three million samples and a waveform is
 * a few hundred pixels wide, so the samples have to be reduced before they are
 * drawn. Reducing by *averaging* is the intuitive choice and the wrong one: it
 * flattens transients, and a drum hit or a plosive -- exactly the features an
 * editor is looking for -- disappears into the mean. Keeping the minimum and
 * maximum of each bucket preserves the envelope, which is what the eye is
 * actually reading.
 */

export interface Peak {
  /** Most negative sample in the bucket, -1 to 0. */
  readonly min: number;
  /** Most positive sample in the bucket, 0 to 1. */
  readonly max: number;
}

/**
 * Reduce samples to exactly `bucketCount` peaks.
 *
 * Buckets are computed from fractional boundaries rather than a fixed stride,
 * so the last bucket is not systematically short when the sample count does not
 * divide evenly -- which it never does.
 */
export function computePeaks(
  samples: Readonly<Float32Array>,
  bucketCount: number,
): Peak[] {
  if (bucketCount <= 0) return [];
  if (samples.length === 0) {
    return Array.from({ length: bucketCount }, () => ({ min: 0, max: 0 }));
  }

  const peaks: Peak[] = [];

  for (let bucket = 0; bucket < bucketCount; bucket += 1) {
    const start = Math.floor((bucket * samples.length) / bucketCount);
    const end = Math.max(
      start + 1,
      Math.floor(((bucket + 1) * samples.length) / bucketCount),
    );

    let min = Number.POSITIVE_INFINITY;
    let max = Number.NEGATIVE_INFINITY;

    for (let index = start; index < end && index < samples.length; index += 1) {
      const sample = samples[index] ?? 0;
      if (sample < min) min = sample;
      if (sample > max) max = sample;
    }

    peaks.push(
      Number.isFinite(min) && Number.isFinite(max) ? { min, max } : { min: 0, max: 0 },
    );
  }

  return peaks;
}

/** Loudest absolute sample, for normalising a quiet recording for display. */
export function peakAmplitude(peaks: readonly Peak[]): number {
  let loudest = 0;
  for (const peak of peaks) {
    loudest = Math.max(loudest, Math.abs(peak.min), Math.abs(peak.max));
  }
  return loudest;
}

/**
 * Scale peaks so the loudest reaches 1.
 *
 * Display only. It must never be confused with normalising the audio itself:
 * a quiet clip that looks full-height is still quiet, and the label beside the
 * waveform has to keep saying so.
 */
export function normalisePeaks(peaks: readonly Peak[]): Peak[] {
  const loudest = peakAmplitude(peaks);
  if (loudest === 0 || loudest === 1) return [...peaks];

  const scale = 1 / loudest;
  return peaks.map((peak) => ({ min: peak.min * scale, max: peak.max * scale }));
}

/** Convert a time in seconds to a fraction of the duration, clamped to 0..1. */
export function timeToFraction(seconds: number, duration: number): number {
  if (duration <= 0 || !Number.isFinite(seconds)) return 0;
  return Math.min(1, Math.max(0, seconds / duration));
}

/** Format seconds as `m:ss.t`, for labels and announcements. */
export function formatTimecode(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds < 0) return "0:00.0";

  const minutes = Math.floor(seconds / 60);
  const remainder = seconds - minutes * 60;
  const padded = remainder < 10 ? `0${remainder.toFixed(1)}` : remainder.toFixed(1);

  return `${String(minutes)}:${padded}`;
}
