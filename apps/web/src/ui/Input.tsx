import type { InputHTMLAttributes, Ref } from "react";

import { cx } from "./cx";
import styles from "./Input.module.css";

export interface InputProps
  extends Omit<InputHTMLAttributes<HTMLInputElement>, "className" | "size"> {
  size?: "sm" | "md" | "lg";
  /** Renders full width. Inputs are inline-sized by default. */
  block?: boolean;
  ref?: Ref<HTMLInputElement>;
}

export function Input({
  size = "md",
  block = false,
  type = "text",
  ...rest
}: InputProps): React.JSX.Element {
  return (
    <input
      type={type}
      className={cx(styles.input, styles[size], block && styles.block)}
      {...rest}
    />
  );
}
