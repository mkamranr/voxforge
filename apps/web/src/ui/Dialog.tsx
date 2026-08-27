import { useCallback, useEffect, useId, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";

import { Button } from "./Button";
import styles from "./Dialog.module.css";
import { containTabFocus, focusableWithin, inertSiblings } from "./focus";

export interface DialogProps {
  open: boolean;
  onClose: () => void;
  title: string;
  /** Rendered under the title, and announced as the dialog's description. */
  description?: string;
  /** Footer content, typically buttons. */
  footer?: ReactNode;
  children?: ReactNode;
}

export function Dialog({
  open,
  onClose,
  title,
  description,
  footer,
  children,
}: DialogProps): React.JSX.Element | null {
  const { t } = useTranslation();
  const id = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const returnFocusRef = useRef<HTMLElement | null>(null);

  const handleKeyDown = useCallback(
    (event: React.KeyboardEvent<HTMLDivElement>) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      if (panelRef.current !== null && containTabFocus(event, panelRef.current)) {
        event.preventDefault();
      }
    },
    [onClose],
  );

  useEffect(() => {
    if (!open) return undefined;

    // Remembered before focus moves, so it can be handed back on close. A
    // dialog that returns the user to the top of the document instead of to
    // the control they opened it from is a keyboard trap of a slower kind.
    returnFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;

    const panel = panelRef.current;
    if (panel !== null) {
      const focusable = focusableWithin(panel);
      // The panel itself is focusable as a fallback, so a dialog whose content
      // is purely text still receives focus and gets announced.
      (focusable[0] ?? panel).focus();
    }

    const restoreInert = panelRef.current?.parentElement
      ? inertSiblings(panelRef.current.parentElement)
      : () => undefined;

    return () => {
      restoreInert();
      returnFocusRef.current?.focus();
    };
  }, [open]);

  if (!open) return null;

  return createPortal(
    <div className={styles.layer}>
      {/*
        The backdrop is not a button and carries no role: it duplicates the
        close action, which is already reachable by Escape and by the close
        button. Announcing it would add a control that says nothing.
      */}
      <div className={styles.backdrop} onClick={onClose} aria-hidden="true" />

      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={`${id}-title`}
        aria-describedby={description === undefined ? undefined : `${id}-description`}
        tabIndex={-1}
        className={styles.panel}
        onKeyDown={handleKeyDown}
      >
        <header className={styles.header}>
          <div>
            <h2 id={`${id}-title`} className={styles.title}>
              {title}
            </h2>
            {description === undefined ? null : (
              <p id={`${id}-description`} className={styles.description}>
                {description}
              </p>
            )}
          </div>
          <Button
            variant="ghost"
            size="sm"
            iconOnly
            aria-label={t("action.close")}
            onClick={onClose}
          >
            <span aria-hidden="true">✕</span>
          </Button>
        </header>

        {children === undefined ? null : (
          <div className={styles.body}>{children}</div>
        )}

        {footer === undefined ? null : (
          <footer className={styles.footer}>{footer}</footer>
        )}
      </div>
    </div>,
    document.body,
  );
}
