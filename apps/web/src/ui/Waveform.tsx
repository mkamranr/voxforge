import { useEffect, useId, useRef } from "react";

import { cssVars } from "./cssVars";
import styles from "./Waveform.module.css";
import {
  computePeaks,
  formatTimecode,
  normalisePeaks,
  timeToFraction,
  type Peak,
} from "./waveform/peaks";

export interface WaveformProps {
  samples: Readonly<Float32Array>;
  /** Total duration in seconds. */
  duration: number;
  /** Playhead position in seconds. */
  position?: number;
  onSeek?: (seconds: number) => void;
  /** Describes what the audio is, for the image label. */
  label: string;
  /** Scale the drawing so the loudest peak fills the height. Display only. */
  normalise?: boolean;
  height?: number;
}

/** Seconds moved by one arrow press; Shift multiplies it. */
const STEP_SECONDS = 0.1;
const COARSE_STEP_SECONDS = 1;

/**
 * A waveform with a keyboard-operable playhead.
 *
 * Two accessibility problems here that a canvas gets wrong by default:
 *
 * 1. **A canvas is invisible to assistive technology.** It carries `role="img"`
 *    and a label describing the audio and its duration, so it is at least
 *    announced as something rather than skipped silently.
 * 2. **Scrubbing is normally pointer-only.** The playhead is a real slider with
 *    arrow-key stepping and a spoken timecode, so the component is operable
 *    without seeing it or using a mouse.
 */
export function Waveform({
  samples,
  duration,
  position = 0,
  onSeek,
  label,
  normalise = false,
  height = 96,
}: WaveformProps): React.JSX.Element {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const id = useId();

  useEffect(() => {
    const canvas = canvasRef.current;
    const wrapper = wrapperRef.current;
    if (canvas === null || wrapper === null) return;

    const ratio = window.devicePixelRatio || 1;
    const cssWidth = wrapper.clientWidth || 600;

    canvas.width = Math.floor(cssWidth * ratio);
    canvas.height = Math.floor(height * ratio);

    const context = canvas.getContext("2d");
    // Null in jsdom, which has no 2d context. Drawing is not what the unit
    // tests are for; the maths is tested directly and the rendering is checked
    // by the Playwright pass.
    if (context === null) return;

    context.scale(ratio, ratio);
    drawPeaks(context, cssWidth, height, samples, normalise);
  }, [samples, height, normalise]);

  const fraction = timeToFraction(position, duration);

  const handleKeyDown = (event: React.KeyboardEvent): void => {
    if (onSeek === undefined) return;

    const step = event.shiftKey ? COARSE_STEP_SECONDS : STEP_SECONDS;
    let next: number | null = null;

    // Logical, not physical: in an RTL layout the waveform still runs left to
    // right, because time does. Audio editors do not mirror the time axis, and
    // an Arabic-speaking editor expects ArrowRight to mean "later" here.
    if (event.key === "ArrowRight") next = position + step;
    else if (event.key === "ArrowLeft") next = position - step;
    else if (event.key === "Home") next = 0;
    else if (event.key === "End") next = duration;

    if (next === null) return;
    event.preventDefault();
    onSeek(Math.min(duration, Math.max(0, next)));
  };

  return (
    <div ref={wrapperRef} className={styles.wrapper}>
      <canvas
        ref={canvasRef}
        role="img"
        aria-label={`${label}, ${formatTimecode(duration)}`}
        className={styles.canvas}
        style={cssVars({ "--waveform-height": `${String(height)}px` })}
      />

      <div
        role="slider"
        id={id}
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={duration}
        aria-valuenow={position}
        aria-valuetext={`${formatTimecode(position)} of ${formatTimecode(duration)}`}
        aria-orientation="horizontal"
        tabIndex={onSeek === undefined ? -1 : 0}
        className={styles.playhead}
        style={cssVars({ "--playhead-fraction": fraction })}
        onKeyDown={handleKeyDown}
      />
    </div>
  );
}

function drawPeaks(
  context: CanvasRenderingContext2D,
  width: number,
  height: number,
  samples: Readonly<Float32Array>,
  normalise: boolean,
): void {
  const styles_ = getComputedStyle(context.canvas);
  const peakColor = styles_.getPropertyValue("--wave-peak").trim() || "#5aabff";
  const axisColor = styles_.getPropertyValue("--wave-axis").trim() || "#39404c";

  const bucketCount = Math.max(1, Math.floor(width));
  const raw = computePeaks(samples, bucketCount);
  const peaks: Peak[] = normalise ? normalisePeaks(raw) : raw;

  context.clearRect(0, 0, width, height);

  const middle = height / 2;
  context.strokeStyle = axisColor;
  context.beginPath();
  context.moveTo(0, middle);
  context.lineTo(width, middle);
  context.stroke();

  context.fillStyle = peakColor;
  peaks.forEach((peak, index) => {
    const top = middle - peak.max * middle;
    const bottom = middle - peak.min * middle;
    context.fillRect(index, top, 1, Math.max(1, bottom - top));
  });
}
