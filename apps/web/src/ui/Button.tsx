import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";

import { cx } from "./cx";
import styles from "./Button.module.css";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";
export type ButtonSize = "sm" | "md" | "lg";

interface BaseProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "className"> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  /**
   * Shows a busy state. The button stays focusable and keeps its accessible
   * name; see the note on `aria-disabled` below.
   */
  loading?: boolean;
  children?: ReactNode;
  ref?: Ref<HTMLButtonElement>;
}

/**
 * An icon-only button has no text, so it must carry an explicit accessible
 * name. Expressed in the type rather than checked at runtime: a missing label
 * becomes a compile error instead of an audit finding.
 */
type IconOnlyProps =
  | { iconOnly: true; "aria-label": string }
  | { iconOnly?: false | undefined };

export type ButtonProps = BaseProps & IconOnlyProps;

export function Button({
  variant = "secondary",
  size = "md",
  loading = false,
  iconOnly = false,
  disabled = false,
  type = "button",
  children,
  onClick,
  ...rest
}: ButtonProps): React.JSX.Element {
  /*
   * `aria-disabled` rather than `disabled` while loading. A disabled element is
   * removed from the tab order, so a button that starts loading under the
   * user's focus would drop that focus to the document body -- and a screen
   * reader user loses their place with no announcement. Keeping it focusable
   * and suppressing the click preserves position and still prevents the action.
   */
  const busy = loading && !disabled;

  return (
    <button
      type={type}
      className={cx(
        styles.button,
        styles[variant],
        styles[size],
        iconOnly && styles.iconOnly,
      )}
      disabled={disabled}
      aria-disabled={busy || undefined}
      aria-busy={busy || undefined}
      onClick={
        busy
          ? (event) => {
              event.preventDefault();
            }
          : onClick
      }
      {...rest}
    >
      {children}
    </button>
  );
}
