/**
 * Waveform maths.
 *
 * Pure functions, so they get the exhaustive treatment spec §10 asks for. The
 * canvas drawing itself is not tested here -- jsdom has no 2d context -- and is
 * covered by the Playwright pass.
 */

import { describe, expect, it } from "vitest";

import {
  computePeaks,
  formatTimecode,
  normalisePeaks,
  peakAmplitude,
  timeToFraction,
} from "@/ui/waveform/peaks";
import { synthesizeSweep } from "@/ui/waveform/synth";

describe("computePeaks", () => {
  it("returns exactly the number of buckets asked for", () => {
    const samples = new Float32Array(1000).fill(0.5);
    expect(computePeaks(samples, 37)).toHaveLength(37);
  });

  it("returns nothing for zero buckets", () => {
    expect(computePeaks(new Float32Array(10), 0)).toEqual([]);
  });

  it("returns flat peaks for empty input", () => {
    // A component asking for peaks before audio loads should get a flat line,
    // not a crash or a jagged nothing.
    expect(computePeaks(new Float32Array(0), 3)).toEqual([
      { min: 0, max: 0 },
      { min: 0, max: 0 },
      { min: 0, max: 0 },
    ]);
  });

  it("captures the extremes of each bucket", () => {
    const samples = new Float32Array([-1, 0, 1, -0.5, 0, 0.5]);
    expect(computePeaks(samples, 2)).toEqual([
      { min: -1, max: 1 },
      { min: -0.5, max: 0.5 },
    ]);
  });

  it("preserves a transient that averaging would erase", () => {
    /**
     * The reason this uses min/max rather than a mean. A single loud sample in
     * a quiet bucket is a drum hit or a plosive -- exactly what an editor is
     * scanning for -- and averaging buries it below visibility.
     */
    const samples = new Float32Array(1000).fill(0.01);
    samples[500] = 0.95;

    const peaks = computePeaks(samples, 10);
    const mean = 0.01 + (0.95 - 0.01) / 100;

    // toBeCloseTo, not toBe: Float32Array stores 0.95 as 0.949999988079071.
    expect(peakAmplitude(peaks)).toBeCloseTo(0.95, 5);
    expect(peakAmplitude(peaks)).toBeGreaterThan(mean * 5);
  });

  it("does not systematically short-change the last bucket", () => {
    // 100 samples into 7 buckets divides unevenly; a fixed stride would leave
    // the tail truncated and the final peak wrong.
    const samples = new Float32Array(100);
    samples[99] = 1;

    const peaks = computePeaks(samples, 7);
    expect(peaks[6]?.max).toBe(1);
  });

  it("handles more buckets than samples without gaps", () => {
    const samples = new Float32Array([1, -1]);
    const peaks = computePeaks(samples, 8);
    expect(peaks).toHaveLength(8);
    expect(peaks.every((peak) => Number.isFinite(peak.min))).toBe(true);
  });

  it("reports silence as flat", () => {
    expect(computePeaks(new Float32Array(100), 4)).toEqual(
      Array.from({ length: 4 }, () => ({ min: 0, max: 0 })),
    );
  });
});

describe("normalisePeaks", () => {
  it("scales the loudest peak to full height", () => {
    const peaks = [
      { min: -0.2, max: 0.4 },
      { min: -0.1, max: 0.2 },
    ];
    const normalised = normalisePeaks(peaks);
    expect(peakAmplitude(normalised)).toBeCloseTo(1);
  });

  it("preserves relative amplitude", () => {
    const normalised = normalisePeaks([
      { min: 0, max: 0.5 },
      { min: 0, max: 0.25 },
    ]);
    expect(normalised[1]?.max).toBeCloseTo((normalised[0]?.max ?? 0) / 2);
  });

  it("leaves silence alone rather than dividing by zero", () => {
    expect(normalisePeaks([{ min: 0, max: 0 }])).toEqual([{ min: 0, max: 0 }]);
  });

  it("is a no-op when already at full scale", () => {
    const peaks = [{ min: -1, max: 1 }];
    expect(normalisePeaks(peaks)).toEqual(peaks);
  });
});

describe("timeToFraction", () => {
  it.each([
    [0, 10, 0],
    [5, 10, 0.5],
    [10, 10, 1],
  ])("maps %ss of %ss to %s", (seconds, duration, expected) => {
    expect(timeToFraction(seconds, duration)).toBe(expected);
  });

  it("clamps out-of-range positions", () => {
    expect(timeToFraction(-5, 10)).toBe(0);
    expect(timeToFraction(50, 10)).toBe(1);
  });

  it("returns zero for a zero or unknown duration", () => {
    expect(timeToFraction(5, 0)).toBe(0);
    expect(timeToFraction(Number.NaN, 10)).toBe(0);
  });
});

describe("formatTimecode", () => {
  it.each([
    [0, "0:00.0"],
    [1.25, "0:01.3"],
    [9.94, "0:09.9"],
    [61.5, "1:01.5"],
    [600, "10:00.0"],
  ])("formats %ss as %s", (seconds, expected) => {
    expect(formatTimecode(seconds)).toBe(expected);
  });

  it("pads seconds below ten", () => {
    // "1:5.0" would be read as one minute five, which is wrong by 55 seconds.
    expect(formatTimecode(65)).toBe("1:05.0");
  });

  it("degrades safely on nonsense input", () => {
    expect(formatTimecode(-1)).toBe("0:00.0");
    expect(formatTimecode(Number.NaN)).toBe("0:00.0");
  });
});

describe("synthesizeSweep", () => {
  it("produces the requested number of samples", () => {
    expect(synthesizeSweep({ duration: 2, sampleRate: 100 })).toHaveLength(200);
  });

  it("is deterministic for a given seed", () => {
    const first = synthesizeSweep({ duration: 1, sampleRate: 200, seed: 7 });
    const second = synthesizeSweep({ duration: 1, sampleRate: 200, seed: 7 });
    expect([...first]).toEqual([...second]);
  });

  it("differs between seeds", () => {
    const a = synthesizeSweep({ duration: 1, sampleRate: 200, seed: 1 });
    const b = synthesizeSweep({ duration: 1, sampleRate: 200, seed: 2 });
    expect([...a]).not.toEqual([...b]);
  });

  it("stays inside the valid sample range", () => {
    const samples = synthesizeSweep({ duration: 1, sampleRate: 2000 });
    expect(Math.max(...samples)).toBeLessThanOrEqual(1);
    expect(Math.min(...samples)).toBeGreaterThanOrEqual(-1);
  });

  it("contains a genuinely silent region", () => {
    // Deliberate: proves a flat stretch renders as a flat line rather than noise.
    const samples = synthesizeSweep({ duration: 1, sampleRate: 1000 });
    const middle = samples.slice(480, 520);
    expect([...middle].every((sample) => sample === 0)).toBe(true);
  });

  it("contains a transient loud enough to survive reduction", () => {
    const samples = synthesizeSweep({ duration: 1, sampleRate: 1000 });
    expect(peakAmplitude(computePeaks(samples, 50))).toBeCloseTo(0.98, 2);
  });

  it("never produces a zero-length buffer", () => {
    expect(synthesizeSweep({ duration: 0 }).length).toBeGreaterThan(0);
  });
});
