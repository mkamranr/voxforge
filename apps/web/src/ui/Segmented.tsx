import { useRef } from "react";

import { useLocale } from "@/i18n/localeContext";

import { cx } from "./cx";
import { moveToEnabled } from "./keyboard";
import styles from "./Segmented.module.css";

export interface SegmentedOption<T extends string> {
  readonly value: T;
  readonly label: string;
  readonly disabled?: boolean;
}

export interface SegmentedProps<T extends string> {
  /** Accessible name for the group. */
  label: string;
  options: readonly SegmentedOption<T>[];
  value: T;
  onChange: (value: T) => void;
  size?: "sm" | "md";
}

/**
 * A segmented control, exposed as a radio group.
 *
 * Not a row of toggle buttons: the options are mutually exclusive and exactly
 * one is always chosen, which is what a radio group means. A screen reader then
 * announces "2 of 3" and the arrow keys behave the way the user already expects
 * from every other radio group, with no custom instructions needed.
 */
export function Segmented<T extends string>({
  label,
  options,
  value,
  onChange,
  size = "md",
}: SegmentedProps<T>): React.JSX.Element {
  const { dir } = useLocale();
  const groupRef = useRef<HTMLDivElement>(null);

  const activeIndex = options.findIndex((option) => option.value === value);
  const disabled = options.map((option) => option.disabled === true);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>): void => {
    const next = moveToEnabled(event.key, activeIndex, disabled, {
      orientation: "horizontal",
      dir,
    });
    if (next === null || next === activeIndex) return;

    event.preventDefault();
    const target = options[next];
    if (target === undefined) return;

    onChange(target.value);
    const radios = groupRef.current?.querySelectorAll<HTMLButtonElement>('[role="radio"]');
    radios?.[next]?.focus();
  };

  return (
    <div
      ref={groupRef}
      role="radiogroup"
      aria-label={label}
      className={cx(styles.group, styles[size])}
      onKeyDown={handleKeyDown}
    >
      {options.map((option) => {
        const checked = option.value === value;
        return (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={checked}
            disabled={option.disabled}
            tabIndex={checked ? 0 : -1}
            className={cx(styles.segment, checked && styles.checked)}
            onClick={() => { onChange(option.value); }}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
