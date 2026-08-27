import type { ReactNode } from "react";

import { cx } from "./cx";
import styles from "./Badge.module.css";

export type BadgeTone = "neutral" | "accent" | "success" | "warning" | "danger";

export interface BadgeProps {
  tone?: BadgeTone;
  /**
   * Shows a coloured dot before the label.
   *
   * Decoration only. Gap G9 forbids conveying state by colour alone, so the
   * label is required and always carries the meaning; the dot only makes it
   * quicker to scan.
   */
  dot?: boolean;
  children: ReactNode;
}

export function Badge({
  tone = "neutral",
  dot = false,
  children,
}: BadgeProps): React.JSX.Element {
  return (
    <span className={cx(styles.badge, styles[tone])}>
      {dot ? <span className={styles.dot} aria-hidden="true" /> : null}
      {children}
    </span>
  );
}
