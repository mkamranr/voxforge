import type { Ref, SelectHTMLAttributes } from "react";

import { cx } from "./cx";
import styles from "./Select.module.css";

export interface SelectOption<T extends string = string> {
  readonly value: T;
  readonly label: string;
  readonly disabled?: boolean;
}

export interface SelectProps<T extends string = string>
  extends Omit<
    SelectHTMLAttributes<HTMLSelectElement>,
    // `size` on a native select is the number of visible rows. Ours is a
    // control height, so the native meaning is removed rather than shadowed.
    "className" | "children" | "size"
  > {
  options: readonly SelectOption<T>[];
  size?: "sm" | "md" | "lg";
  block?: boolean;
  ref?: Ref<HTMLSelectElement>;
}

/**
 * A native `<select>`, deliberately.
 *
 * A custom listbox would allow a matching visual treatment, and would also mean
 * reimplementing type-ahead, mobile pickers, platform keyboard conventions, and
 * screen-reader announcement — reliably enough to beat what the platform
 * already does. That trade is not worth making for a settings dropdown. Revisit
 * only for a control the native element genuinely cannot express, such as
 * option groups with rich content.
 */
export function Select<T extends string = string>({
  options,
  size = "md",
  block = false,
  ...rest
}: SelectProps<T>): React.JSX.Element {
  return (
    <div className={cx(styles.wrapper, block && styles.block)}>
      <select
        className={cx(styles.select, styles[size], block && styles.block)}
        {...rest}
      >
        {options.map((option) => (
          <option key={option.value} value={option.value} disabled={option.disabled}>
            {option.label}
          </option>
        ))}
      </select>
      <span className={styles.chevron} aria-hidden="true">
        ▾
      </span>
    </div>
  );
}
