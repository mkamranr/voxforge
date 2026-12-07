import { useId } from "react";

export interface LogoProps {
  /** Rendered width and height, in CSS pixels. */
  size?: number;
  className?: string | undefined;
}

/** Bar heights, left to right: their lower ends trace a V. */
const BARS = [112, 160, 208, 256, 208, 160, 112] as const;
const BAR_WIDTH = 40;
const BAR_GAP = 18;
const BAR_TOP = 150;
const FIRST_X = (512 - (BARS.length * BAR_WIDTH + (BARS.length - 1) * BAR_GAP)) / 2;
const SPARK = 3;

/**
 * The VoxForge mark: a waveform whose bars form a V, with the centre bar lit
 * like a spark from the forge. The same drawing as `docs/assets/logo.svg`.
 *
 * Its colours are the brand's and stay fixed in both themes, as an app icon
 * does, so they are not theme tokens. It is decoration: the name is always
 * written next to it, so it is hidden from assistive technology.
 */
export function Logo({ size = 28, className }: LogoProps): React.JSX.Element {
  // Gradient ids are document-global; two logos on one page must not clash.
  const id = useId();
  const tile = `${id}-tile`;
  const wave = `${id}-wave`;
  const spark = `${id}-spark`;

  return (
    <svg
      viewBox="0 0 512 512"
      width={size}
      height={size}
      className={className}
      aria-hidden="true"
      focusable="false"
    >
      <defs>
        <linearGradient id={tile} x1="0" y1="0" x2="1" y2="1">
          <stop offset="0" stopColor="#16243a" />
          <stop offset="1" stopColor="#0e1116" />
        </linearGradient>
        <linearGradient id={wave} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#8cc4ff" />
          <stop offset="1" stopColor="#2f8fff" />
        </linearGradient>
        <linearGradient id={spark} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor="#ffd27a" />
          <stop offset="1" stopColor="#e89923" />
        </linearGradient>
      </defs>
      <rect width="512" height="512" rx="116" fill={`url(#${tile})`} />
      {BARS.map((height, index) => (
        <rect
          key={index}
          x={FIRST_X + index * (BAR_WIDTH + BAR_GAP)}
          y={BAR_TOP}
          width={BAR_WIDTH}
          height={height}
          rx={BAR_WIDTH / 2}
          fill={`url(#${index === SPARK ? spark : wave})`}
        />
      ))}
    </svg>
  );
}
