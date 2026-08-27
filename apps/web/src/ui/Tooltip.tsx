import { cloneElement, useEffect, useId, useRef, useState, type ReactElement } from "react";

import styles from "./Tooltip.module.css";

export interface TooltipProps {
  /** Tooltip text. Supplementary only — see the note below. */
  content: string;
  /** The trigger. Must accept `aria-describedby`, `id`, and focus. */
  children: ReactElement<{
    // Explicitly `| undefined`: exactOptionalPropertyTypes distinguishes
    // "absent" from "present and undefined", and cloneElement passes the
    // latter when the tooltip is hidden.
    "aria-describedby"?: string | undefined;
    onFocus?: (event: React.FocusEvent) => void;
    onBlur?: (event: React.FocusEvent) => void;
    onPointerEnter?: (event: React.PointerEvent) => void;
    onPointerLeave?: (event: React.PointerEvent) => void;
  }>;
  /** Delay before showing on hover, in milliseconds. */
  delay?: number;
}

/**
 * A supplementary description attached to a control.
 *
 * Three rules this implementation follows, all from WCAG 2.2 SC 1.4.13
 * (Content on Hover or Focus), and each of which is routinely broken:
 *
 * - **Dismissible.** Escape hides it without moving focus, so it cannot
 *   permanently obscure content underneath.
 * - **Hoverable.** Moving the pointer onto the tooltip does not dismiss it, so
 *   a magnifier user can actually reach the text.
 * - **Persistent.** It stays until dismissed, focus moves, or the pointer
 *   leaves — never on a timeout.
 *
 * The tooltip is a *description*, never the accessible name. A control whose
 * only label is a tooltip is unusable by touch and by anyone who never hovers.
 * Use `aria-label` for the name and a tooltip for the extra detail.
 */
export function Tooltip({
  content,
  children,
  delay = 400,
}: TooltipProps): React.JSX.Element {
  const id = useId();
  const [visible, setVisible] = useState(false);
  const timerRef = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const clearTimer = (): void => {
    if (timerRef.current !== undefined) clearTimeout(timerRef.current);
    timerRef.current = undefined;
  };

  useEffect(() => clearTimer, []);

  useEffect(() => {
    if (!visible) return undefined;

    const onKeyDown = (event: KeyboardEvent): void => {
      // Listening on the document, not the trigger: focus may have moved into
      // the tooltip itself, and Escape must still work from there.
      if (event.key === "Escape") setVisible(false);
    };

    document.addEventListener("keydown", onKeyDown);
    return () => { document.removeEventListener("keydown", onKeyDown); };
  }, [visible]);

  const show = (immediate: boolean): void => {
    clearTimer();
    if (immediate) {
      setVisible(true);
      return;
    }
    timerRef.current = setTimeout(() => { setVisible(true); }, delay);
  };

  const hide = (): void => {
    clearTimer();
    setVisible(false);
  };

  /*
   * The trigger is cloned to carry aria-describedby, because that attribute
   * has to sit on the focusable control itself -- on a wrapper it describes
   * nothing. It points at the tooltip only while the tooltip exists; a
   * dangling reference to a removed node is announced as an empty description
   * by some screen readers, which is worse than none.
   *
   * A keyboard user still hears it, because focus shows the tooltip.
   */
  const describedTrigger = cloneElement(children, {
    "aria-describedby": visible ? id : undefined,
  });

  const trigger = (
    <span
      className={styles.trigger}
      onPointerEnter={() => { show(false); }}
      onPointerLeave={hide}
      // Focus shows it immediately: a keyboard user has already committed to
      // the control, and a delay would just look like lag.
      onFocusCapture={() => { show(true); }}
      onBlurCapture={hide}
    >
      {describedTrigger}
    </span>
  );

  return (
    <span className={styles.wrapper}>
      {trigger}
      {visible ? (
        <span
          role="tooltip"
          id={id}
          className={styles.tooltip}
          // Hoverable: the pointer can move onto the tooltip without it
          // vanishing, which SC 1.4.13 requires and a naive mouseleave breaks.
          onPointerEnter={() => { show(true); }}
          onPointerLeave={hide}
        >
          {content}
        </span>
      ) : null}
    </span>
  );
}
