import { cssVars } from "./cssVars";
import { cx } from "./cx";
import styles from "./Progress.module.css";

export interface ProgressProps {
  /**
   * Completion from 0 to 1. Omit for an indeterminate bar — for work that has
   * started but whose duration is unknown, which is most of a model download
   * before the first byte arrives.
   */
  value?: number;
  /**
   * Accessible name. Required: a progress bar announcing only a percentage
   * tells a screen-reader user how far along *something* is.
   */
  label: string;
  /** Shows the percentage as text beside the bar. */
  showValue?: boolean;
  size?: "sm" | "md";
}

function clampFraction(value: number): number {
  if (Number.isNaN(value)) return 0;
  return Math.min(1, Math.max(0, value));
}

export function Progress({
  value,
  label,
  showValue = false,
  size = "md",
}: ProgressProps): React.JSX.Element {
  const indeterminate = value === undefined;
  const fraction = indeterminate ? 0 : clampFraction(value);
  const percent = Math.round(fraction * 100);

  return (
    <div className={styles.wrapper}>
      <div
        role="progressbar"
        aria-label={label}
        // Omitted entirely when indeterminate: an aria-valuenow of 0 would
        // announce "0 percent", which is a claim rather than an absence.
        aria-valuenow={indeterminate ? undefined : percent}
        aria-valuemin={indeterminate ? undefined : 0}
        aria-valuemax={indeterminate ? undefined : 100}
        aria-valuetext={indeterminate ? undefined : `${String(percent)}%`}
        className={cx(styles.track, styles[size])}
      >
        <div
          className={indeterminate ? styles.indeterminate : styles.fill}
          style={indeterminate ? undefined : cssVars({ "--progress-percent": percent })}
        />
      </div>
      {showValue ? (
        <span className={styles.value}>{indeterminate ? "—" : `${String(percent)}%`}</span>
      ) : null}
    </div>
  );
}
