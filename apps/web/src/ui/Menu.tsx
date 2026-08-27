import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from "react";

import { cx } from "./cx";
import { moveToEnabled } from "./keyboard";
import styles from "./Menu.module.css";

export interface MenuItem {
  readonly id: string;
  readonly label: string;
  readonly onSelect: () => void;
  readonly disabled?: boolean;
  /** Renders as a destructive action. Still labelled, never colour alone. */
  readonly destructive?: boolean;
}

export interface MenuProps {
  /** Accessible name for the trigger button. */
  label: string;
  items: readonly MenuItem[];
  /** Trigger content. The button element itself is supplied by Menu. */
  children: ReactNode;
}

/**
 * A button that opens a menu.
 *
 * Focus management is the whole job here, and it is what makes the difference
 * between a menu and a div that looks like one:
 *
 * - Opening with the keyboard moves focus into the menu; opening with a pointer
 *   does not steal it.
 * - Escape closes and returns focus to the trigger, so the user is not dropped
 *   at the top of the document.
 * - Selecting an item closes and returns focus for the same reason.
 * - Tab closes the menu rather than trapping: a menu is not a dialog, and
 *   trapping focus in one is a common and unpleasant bug.
 */
export function Menu({ label, items, children }: MenuProps): React.JSX.Element {
  const menuId = useId();
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState(0);

  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  const disabled = items.map((item) => item.disabled === true);

  const close = useCallback((returnFocus: boolean) => {
    setOpen(false);
    if (returnFocus) triggerRef.current?.focus();
  }, []);

  const openAt = useCallback((index: number) => {
    setActiveIndex(index);
    setOpen(true);
  }, []);

  // Focus the active item whenever it changes while open. In an effect rather
  // than inline, because the element does not exist until after the render
  // that opens the menu.
  useEffect(() => {
    if (!open) return;
    const menuItems =
      menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]');
    menuItems?.[activeIndex]?.focus();
  }, [open, activeIndex]);

  useEffect(() => {
    if (!open) return undefined;

    const onPointerDown = (event: PointerEvent): void => {
      const target = event.target as Node;
      if (
        menuRef.current?.contains(target) === true ||
        triggerRef.current?.contains(target) === true
      ) {
        return;
      }
      // No focus return: the user is already interacting somewhere else, and
      // yanking focus back to the trigger would fight them.
      setOpen(false);
    };

    document.addEventListener("pointerdown", onPointerDown);
    return () => { document.removeEventListener("pointerdown", onPointerDown); };
  }, [open]);

  const handleTriggerKeyDown = (event: React.KeyboardEvent): void => {
    if (event.key === "ArrowDown" || event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      openAt(firstEnabled(disabled));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      openAt(lastEnabled(disabled));
    }
  };

  const handleMenuKeyDown = (event: React.KeyboardEvent): void => {
    if (event.key === "Escape") {
      event.preventDefault();
      close(true);
      return;
    }
    if (event.key === "Tab") {
      // Close and let the browser move on. A menu is not a dialog; trapping
      // focus in one strands keyboard users.
      setOpen(false);
      return;
    }

    const next = moveToEnabled(event.key, activeIndex, disabled, {
      orientation: "vertical",
      dir: "ltr",
    });
    if (next !== null) {
      event.preventDefault();
      setActiveIndex(next);
    }
  };

  return (
    <div className={styles.wrapper}>
      <button
        ref={triggerRef}
        type="button"
        aria-label={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? menuId : undefined}
        className={styles.trigger}
        onClick={() => {
          if (open) close(false);
          else openAt(firstEnabled(disabled));
        }}
        onKeyDown={handleTriggerKeyDown}
      >
        {children}
      </button>

      {open ? (
        <div
          ref={menuRef}
          id={menuId}
          role="menu"
          aria-label={label}
          className={styles.menu}
          onKeyDown={handleMenuKeyDown}
        >
          {items.map((item, index) => (
            <button
              key={item.id}
              type="button"
              role="menuitem"
              disabled={item.disabled}
              tabIndex={index === activeIndex ? 0 : -1}
              className={cx(styles.item, item.destructive === true && styles.destructive)}
              onClick={() => {
                item.onSelect();
                close(true);
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}

function firstEnabled(disabled: readonly boolean[]): number {
  const index = disabled.findIndex((value) => !value);
  return index === -1 ? 0 : index;
}

function lastEnabled(disabled: readonly boolean[]): number {
  for (let index = disabled.length - 1; index >= 0; index -= 1) {
    if (disabled[index] !== true) return index;
  }
  return 0;
}
