import type { InputHTMLAttributes, Ref } from "react";

import styles from "./Slider.module.css";

export interface SliderProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "className" | "type"> {
  /**
   * Human-readable form of the current value, announced instead of the raw
   * number. "1.5 seconds" is useful; "1.5" is not.
   */
  valueText?: string;
  /** Renders the formatted value beside the track. */
  showValue?: boolean;
  ref?: Ref<HTMLInputElement>;
}

/**
 * A native `<input type="range">`.
 *
 * Same reasoning as Select: the platform already provides arrow-key stepping,
 * Home and End, Page Up and Page Down, and the correct ARIA. A div with a
 * drag handler provides none of it, and typically ends up keyboard-inoperable.
 */
export function Slider({
  valueText,
  showValue = false,
  value,
  ...rest
}: SliderProps): React.JSX.Element {
  return (
    <div className={styles.wrapper}>
      <input
        type="range"
        className={styles.slider}
        value={value}
        aria-valuetext={valueText}
        {...rest}
      />
      {showValue ? (
        <output className={styles.value}>{valueText ?? String(value ?? "")}</output>
      ) : null}
    </div>
  );
}
