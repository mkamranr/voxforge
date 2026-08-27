import { useRef, type ReactNode } from "react";

import { useLocale } from "@/i18n/localeContext";

import { cx } from "./cx";
import { moveToEnabled } from "./keyboard";
import styles from "./Tabs.module.css";

export interface TabDescriptor {
  readonly id: string;
  readonly label: string;
  readonly disabled?: boolean;
}

export interface TabsProps {
  /** Accessible name for the tab list. */
  label: string;
  tabs: readonly TabDescriptor[];
  activeId: string;
  onChange: (id: string) => void;
  children: ReactNode;
}

/**
 * WAI-ARIA tabs, with automatic activation.
 *
 * Automatic activation -- selecting as focus moves -- is the right choice when
 * switching panels is cheap and has no side effects, which is true of
 * everything in this app. If a tab ever triggers a fetch, that one should move
 * to manual activation, where Enter confirms; otherwise arrowing past it fires
 * work the user did not ask for.
 */
export function Tabs({
  label,
  tabs,
  activeId,
  onChange,
  children,
}: TabsProps): React.JSX.Element {
  const { dir } = useLocale();
  const listRef = useRef<HTMLDivElement>(null);

  const activeIndex = tabs.findIndex((tab) => tab.id === activeId);
  const disabled = tabs.map((tab) => tab.disabled === true);

  const handleKeyDown = (event: React.KeyboardEvent<HTMLDivElement>): void => {
    const next = moveToEnabled(event.key, activeIndex, disabled, {
      orientation: "horizontal",
      dir,
    });
    if (next === null || next === activeIndex) return;

    event.preventDefault();
    const target = tabs[next];
    if (target === undefined) return;

    onChange(target.id);
    // Focus follows selection; without this the roving tabindex moves but the
    // user's focus does not, and the next arrow press starts from the old spot.
    const tabButtons = listRef.current?.querySelectorAll<HTMLButtonElement>('[role="tab"]');
    tabButtons?.[next]?.focus();
  };

  return (
    <div className={styles.tabs}>
      <div
        ref={listRef}
        role="tablist"
        aria-label={label}
        aria-orientation="horizontal"
        className={styles.list}
        onKeyDown={handleKeyDown}
      >
        {tabs.map((tab) => {
          const selected = tab.id === activeId;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              id={`tab-${tab.id}`}
              aria-selected={selected}
              aria-controls={`panel-${tab.id}`}
              disabled={tab.disabled}
              // Roving tabindex: one stop for the whole widget, so Tab moves
              // past the tab list rather than through every tab in it.
              tabIndex={selected ? 0 : -1}
              className={cx(styles.tab, selected && styles.selected)}
              onClick={() => { onChange(tab.id); }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      <div
        role="tabpanel"
        id={`panel-${activeId}`}
        aria-labelledby={`tab-${activeId}`}
        // Focusable so keyboard users can reach panel content that contains no
        // focusable elements of its own.
        tabIndex={0}
        className={styles.panel}
      >
        {children}
      </div>
    </div>
  );
}
