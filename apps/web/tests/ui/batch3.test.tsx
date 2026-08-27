/**
 * Batch 3 primitives: Tabs, Segmented, Menu.
 *
 * These are the composite widgets, so the tests are mostly about keyboard
 * behaviour and focus. The arrow-key arithmetic itself is covered exhaustively
 * in keyboard.test.ts; here the question is whether each widget wires it up and
 * moves real focus.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "@/i18n/LocaleProvider";
import type { Locale } from "@/i18n/locales";
import { Menu } from "@/ui/Menu";
import { Segmented } from "@/ui/Segmented";
import { Tabs } from "@/ui/Tabs";

function withLocale(node: React.ReactNode, locale: Locale = "en"): React.JSX.Element {
  return <LocaleProvider initialLocale={locale}>{node}</LocaleProvider>;
}

const TABS = [
  { id: "source", label: "Source" },
  { id: "literal", label: "Literal" },
  { id: "adapted", label: "Adapted" },
];

function ControlledTabs({ locale = "en" as Locale }): React.JSX.Element {
  const [active, setActive] = useState("source");
  return withLocale(
    <Tabs label="Translation columns" tabs={TABS} activeId={active} onChange={setActive}>
      <p>{active} panel</p>
    </Tabs>,
    locale,
  );
}

describe("Tabs", () => {
  it("exposes a named tab list", () => {
    render(<ControlledTabs />);
    expect(
      screen.getByRole("tablist", { name: "Translation columns" }),
    ).toBeInTheDocument();
  });

  it("marks exactly one tab selected", () => {
    render(<ControlledTabs />);
    const selected = screen
      .getAllByRole("tab")
      .filter((tab) => tab.getAttribute("aria-selected") === "true");
    expect(selected).toHaveLength(1);
  });

  it("associates the panel with its tab", () => {
    render(<ControlledTabs />);
    const panel = screen.getByRole("tabpanel");
    expect(panel).toHaveAccessibleName("Source");
  });

  it("keeps only one tab in the tab order", () => {
    /**
     * Roving tabindex. Without it, Tab steps through every tab individually,
     * which for a ten-tab list means ten presses to get past the widget.
     */
    render(<ControlledTabs />);
    const tabbable = screen
      .getAllByRole("tab")
      .filter((tab) => tab.getAttribute("tabindex") === "0");
    expect(tabbable).toHaveLength(1);
  });

  it("switches on click", async () => {
    render(<ControlledTabs />);
    await userEvent.click(screen.getByRole("tab", { name: "Literal" }));
    expect(screen.getByRole("tab", { name: "Literal" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    expect(screen.getByRole("tabpanel")).toHaveTextContent("literal panel");
  });

  it("moves selection and focus with the arrow keys", async () => {
    render(<ControlledTabs />);
    screen.getByRole("tab", { name: "Source" }).focus();

    await userEvent.keyboard("{ArrowRight}");

    const literal = screen.getByRole("tab", { name: "Literal" });
    expect(literal).toHaveAttribute("aria-selected", "true");
    // Focus must follow, or the next arrow press starts from the old position.
    expect(literal).toHaveFocus();
  });

  it("wraps at the end", async () => {
    render(<ControlledTabs />);
    screen.getByRole("tab", { name: "Source" }).focus();
    await userEvent.keyboard("{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "Adapted" })).toHaveFocus();
  });

  it("jumps with Home and End", async () => {
    render(<ControlledTabs />);
    screen.getByRole("tab", { name: "Source" }).focus();

    await userEvent.keyboard("{End}");
    expect(screen.getByRole("tab", { name: "Adapted" })).toHaveFocus();

    await userEvent.keyboard("{Home}");
    expect(screen.getByRole("tab", { name: "Source" })).toHaveFocus();
  });

  it("reverses horizontal arrows in a right-to-left locale", async () => {
    /**
     * In Arabic, ArrowRight moves towards the previous tab, because horizontal
     * arrows follow reading order. This is the end-to-end check that the
     * direction actually reaches the widget from the locale provider.
     */
    render(<ControlledTabs locale="ar" />);
    screen.getByRole("tab", { name: "Source" }).focus();

    await userEvent.keyboard("{ArrowRight}");

    expect(screen.getByRole("tab", { name: "Adapted" })).toHaveFocus();
  });
});

const SEGMENTS = [
  { value: "system", label: "System" },
  { value: "light", label: "Light" },
  { value: "dark", label: "Dark" },
] as const;

function ControlledSegmented(): React.JSX.Element {
  const [value, setValue] = useState<"system" | "light" | "dark">("system");
  return withLocale(
    <Segmented label="Theme" options={SEGMENTS} value={value} onChange={setValue} />,
  );
}

describe("Segmented", () => {
  it("is a radio group, not a row of buttons", () => {
    /**
     * The options are mutually exclusive with exactly one always chosen, which
     * is what a radio group means. Screen readers then announce "2 of 3" and
     * arrow keys behave the way the user already expects, with no custom
     * instructions.
     */
    render(<ControlledSegmented />);
    expect(screen.getByRole("radiogroup", { name: "Theme" })).toBeInTheDocument();
    expect(screen.getAllByRole("radio")).toHaveLength(3);
  });

  it("checks exactly one option", () => {
    render(<ControlledSegmented />);
    const checked = screen
      .getAllByRole("radio")
      .filter((radio) => radio.getAttribute("aria-checked") === "true");
    expect(checked).toHaveLength(1);
  });

  it("selects on click", async () => {
    render(<ControlledSegmented />);
    await userEvent.click(screen.getByRole("radio", { name: "Dark" }));
    expect(screen.getByRole("radio", { name: "Dark" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });

  it("moves with the arrow keys", async () => {
    render(<ControlledSegmented />);
    screen.getByRole("radio", { name: "System" }).focus();
    await userEvent.keyboard("{ArrowRight}");
    expect(screen.getByRole("radio", { name: "Light" })).toHaveAttribute(
      "aria-checked",
      "true",
    );
  });

  it("keeps one stop in the tab order", () => {
    render(<ControlledSegmented />);
    const tabbable = screen
      .getAllByRole("radio")
      .filter((radio) => radio.getAttribute("tabindex") === "0");
    expect(tabbable).toHaveLength(1);
  });
});

function makeMenu(onEdit = vi.fn(), onDelete = vi.fn()): React.JSX.Element {
  return withLocale(
    <>
      <Menu
        label="More actions"
        items={[
          { id: "edit", label: "Edit", onSelect: onEdit },
          { id: "duplicate", label: "Duplicate", onSelect: vi.fn(), disabled: true },
          { id: "delete", label: "Delete", onSelect: onDelete, destructive: true },
        ]}
      >
        <span aria-hidden="true">⋯</span>
      </Menu>
      <button type="button">after</button>
    </>,
  );
}

describe("Menu", () => {
  it("is closed initially and says so", () => {
    render(makeMenu());
    const trigger = screen.getByRole("button", { name: "More actions" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(trigger).toHaveAttribute("aria-haspopup", "menu");
    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("opens on click", async () => {
    render(makeMenu());
    await userEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menu")).toBeInTheDocument();
    expect(screen.getAllByRole("menuitem")).toHaveLength(3);
  });

  it("opens with ArrowDown and focuses the first enabled item", async () => {
    render(makeMenu());
    screen.getByRole("button", { name: "More actions" }).focus();
    await userEvent.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Edit" })).toHaveFocus();
  });

  it("opens with ArrowUp and focuses the last enabled item", async () => {
    render(makeMenu());
    screen.getByRole("button", { name: "More actions" }).focus();
    await userEvent.keyboard("{ArrowUp}");
    expect(screen.getByRole("menuitem", { name: "Delete" })).toHaveFocus();
  });

  it("skips disabled items when arrowing", async () => {
    render(makeMenu());
    screen.getByRole("button", { name: "More actions" }).focus();
    await userEvent.keyboard("{ArrowDown}{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Delete" })).toHaveFocus();
  });

  it("returns focus to the trigger on Escape", async () => {
    /**
     * Without this the user is dropped at the top of the document, which for a
     * keyboard user means tabbing all the way back to where they were.
     */
    render(makeMenu());
    const trigger = screen.getByRole("button", { name: "More actions" });
    trigger.focus();
    await userEvent.keyboard("{ArrowDown}");
    await userEvent.keyboard("{Escape}");

    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("runs the action and returns focus on select", async () => {
    const onEdit = vi.fn();
    render(makeMenu(onEdit));
    const trigger = screen.getByRole("button", { name: "More actions" });

    await userEvent.click(trigger);
    await userEvent.click(screen.getByRole("menuitem", { name: "Edit" }));

    expect(onEdit).toHaveBeenCalledOnce();
    expect(screen.queryByRole("menu")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("closes rather than trapping focus on Tab", async () => {
    /**
     * A menu is not a dialog. Trapping focus in one strands keyboard users,
     * and is a common enough bug to be worth an explicit test.
     */
    render(makeMenu());
    screen.getByRole("button", { name: "More actions" }).focus();
    await userEvent.keyboard("{ArrowDown}");
    await userEvent.tab();

    expect(screen.queryByRole("menu")).toBeNull();
  });

  it("closes when clicking outside, without stealing focus back", async () => {
    render(makeMenu());
    await userEvent.click(screen.getByRole("button", { name: "More actions" }));
    await userEvent.click(screen.getByRole("button", { name: "after" }));

    expect(screen.queryByRole("menu")).toBeNull();
    expect(screen.getByRole("button", { name: "after" })).toHaveFocus();
  });

  it("does not select a disabled item", async () => {
    render(makeMenu());
    await userEvent.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Duplicate" })).toBeDisabled();
  });
});
