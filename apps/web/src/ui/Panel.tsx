import { useId, type ReactNode } from "react";

import { cx } from "./cx";
import styles from "./Panel.module.css";

export type PanelElevation = "flat" | "raised" | "overlay";

export interface PanelProps {
  /** Rendered in the header, as the panel's accessible name. */
  title?: ReactNode;
  /** Rendered opposite the title: actions, counts, status. */
  actions?: ReactNode;
  elevation?: PanelElevation;
  /** Removes the body padding, for tables and waveforms that bleed to the edge. */
  flush?: boolean;
  children: ReactNode;
}

export function Panel({
  title,
  actions,
  elevation = "raised",
  flush = false,
  children,
}: PanelProps): React.JSX.Element {
  /*
   * useId rather than a module-level counter: a counter is mutable state
   * outside the component, which produces duplicate or mismatched ids under
   * concurrent rendering and does not survive hydration.
   *
   * A panel with a title is a labelled region, which screen-reader users can
   * jump between. A panel without one is not: an unlabelled region adds a stop
   * in the landmark list that announces nothing, which is worse than no
   * landmark at all.
   */
  const generatedId = useId();
  const headingId = title === undefined ? undefined : generatedId;

  const body = (
    <div className={flush ? styles.bodyFlush : styles.body}>{children}</div>
  );

  if (headingId === undefined) {
    return (
      <div className={cx(styles.panel, styles[elevation])}>{body}</div>
    );
  }

  return (
    <section
      className={cx(styles.panel, styles[elevation])}
      aria-labelledby={headingId}
    >
      <header className={styles.header}>
        <h2 id={headingId} className={styles.title}>
          {title}
        </h2>
        {actions === undefined ? null : (
          <div className={styles.actions}>{actions}</div>
        )}
      </header>
      {body}
    </section>
  );
}
