import { useId, type ReactNode } from "react";

import styles from "./Field.module.css";

/**
 * Props a control must spread onto itself to be correctly described.
 *
 * Handing these to the control explicitly, rather than having Field clone its
 * child or reach through context, means the wiring is visible at the call site
 * and type-checked. A control that forgets to spread them fails to compile.
 */
export interface FieldControlProps {
  readonly id: string;
  readonly "aria-describedby": string | undefined;
  readonly "aria-invalid": true | undefined;
  readonly "aria-required": true | undefined;
}

export interface FieldProps {
  label: string;
  /** Help text. Announced as part of the control's description. */
  description?: string;
  /** Error text. Announced immediately, and marks the control invalid. */
  error?: string;
  required?: boolean;
  /** Hides the label visually while keeping it for assistive technology. */
  labelHidden?: boolean;
  children: (control: FieldControlProps) => ReactNode;
}

/**
 * Label, description, and error wiring for a single form control.
 *
 * This exists so that no other component has to get `aria-describedby` right.
 * Getting it wrong is easy and invisible: the field looks correct and simply
 * never announces its help text or its error.
 */
export function Field({
  label,
  description,
  error,
  required = false,
  labelHidden = false,
  children,
}: FieldProps): React.JSX.Element {
  const id = useId();
  const descriptionId = `${id}-description`;
  const errorId = `${id}-error`;

  /*
   * Both ids when both are present, in reading order. A common bug is to
   * replace the description with the error, which silently drops the help text
   * exactly when the user most needs it.
   */
  const describedBy =
    [description === undefined ? null : descriptionId, error === undefined ? null : errorId]
      .filter((value): value is string => value !== null)
      .join(" ") || undefined;

  return (
    <div className={styles.field}>
      <label
        htmlFor={id}
        className={labelHidden ? "visually-hidden" : styles.label}
      >
        {label}
        {required ? (
          <span className={styles.required} aria-hidden="true">
            *
          </span>
        ) : null}
      </label>

      {children({
        id,
        "aria-describedby": describedBy,
        "aria-invalid": error === undefined ? undefined : true,
        "aria-required": required ? true : undefined,
      })}

      {description === undefined ? null : (
        <p id={descriptionId} className={styles.description}>
          {description}
        </p>
      )}

      {error === undefined ? null : (
        /*
         * role="alert" so a validation failure is announced when it appears,
         * rather than only when the user happens to navigate back to the field.
         */
        <p id={errorId} role="alert" className={styles.error}>
          {error}
        </p>
      )}
    </div>
  );
}
