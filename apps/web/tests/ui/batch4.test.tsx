/**
 * Batch 4 primitives: Dialog and Tooltip.
 *
 * Almost all of this is focus and announcement behaviour, because that is what
 * separates an accessible overlay from a div that looks like one.
 */

import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Button } from "@/ui/Button";
import { Dialog } from "@/ui/Dialog";
import { Tooltip } from "@/ui/Tooltip";
import { containTabFocus, focusableWithin } from "@/ui/focus";

function DialogHarness({
  description,
}: {
  description?: string;
}): React.JSX.Element {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => { setOpen(true); }}>
        open dialog
      </button>
      <button type="button">outside</button>
      <Dialog
        open={open}
        onClose={() => { setOpen(false); }}
        title="Delete voice"
        {...(description === undefined ? {} : { description })}
        footer={
          <>
            <Button onClick={() => { setOpen(false); }}>Cancel</Button>
            <Button variant="danger">Delete</Button>
          </>
        }
      >
        <p>This cannot be undone.</p>
      </Dialog>
    </>
  );
}

describe("Dialog", () => {
  it("renders nothing when closed", () => {
    render(<DialogHarness />);
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("exposes itself as a modal dialog with a name", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));

    const dialog = screen.getByRole("dialog", { name: "Delete voice" });
    expect(dialog).toHaveAttribute("aria-modal", "true");
  });

  it("announces the description when given one", async () => {
    render(<DialogHarness description="Removes the profile and its takes." />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));

    expect(screen.getByRole("dialog")).toHaveAccessibleDescription(
      "Removes the profile and its takes.",
    );
  });

  it("moves focus into the dialog on open", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));

    const dialog = screen.getByRole("dialog");
    await waitFor(() => {
      expect(dialog.contains(document.activeElement)).toBe(true);
    });
  });

  it("returns focus to the opener on close", async () => {
    /**
     * Without this the user lands at the top of the document and has to tab
     * back to where they were. It is a slower kind of keyboard trap.
     */
    render(<DialogHarness />);
    const opener = screen.getByRole("button", { name: "open dialog" });

    await userEvent.click(opener);
    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(opener).toHaveFocus();
    });
  });

  it("closes on Escape", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes via the close button", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));
    await userEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("closes when the backdrop is clicked", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));

    const backdrop = document.querySelector('[aria-hidden="true"]');
    expect(backdrop).not.toBeNull();
    await userEvent.click(backdrop as Element);

    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("makes the rest of the document inert while open", async () => {
    /**
     * inert, not aria-hidden. aria-hidden alone silences the background for a
     * screen reader but leaves it reachable by Tab, which is the version of
     * this bug that ships most often.
     */
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));

    const outside = screen.getByRole("button", { name: "outside" });
    await waitFor(() => {
      expect(outside.closest("[inert]")).not.toBeNull();
    });
  });

  it("lifts inertness again on close", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));
    await userEvent.keyboard("{Escape}");

    await waitFor(() => {
      expect(
        screen.getByRole("button", { name: "outside" }).closest("[inert]"),
      ).toBeNull();
    });
  });

  it("cycles focus rather than escaping to the page behind", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));
    const dialog = screen.getByRole("dialog");

    // Enough presses to have left a three-control dialog several times over.
    for (let press = 0; press < 8; press += 1) {
      await userEvent.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
  });

  it("cycles backwards too", async () => {
    render(<DialogHarness />);
    await userEvent.click(screen.getByRole("button", { name: "open dialog" }));
    const dialog = screen.getByRole("dialog");

    for (let press = 0; press < 8; press += 1) {
      await userEvent.tab({ shift: true });
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
  });
});

describe("focus utilities", () => {
  it("finds focusable descendants in order", () => {
    const { container } = render(
      <div>
        <button type="button">one</button>
        <a href="/x">two</a>
        <input aria-label="three" />
        <button type="button" disabled>
          skipped
        </button>
        <span tabIndex={-1}>skipped</span>
      </div>,
    );
    const found = focusableWithin(container.firstElementChild as HTMLElement);
    expect(found.map((element) => element.tagName)).toEqual([
      "BUTTON",
      "A",
      "INPUT",
    ]);
  });

  it("ignores keys other than Tab", () => {
    const { container } = render(<button type="button">one</button>);
    const event = { key: "Enter", shiftKey: false } as KeyboardEvent;
    expect(containTabFocus(event, container)).toBe(false);
  });

  it("holds focus when there is nothing focusable inside", () => {
    const { container } = render(<p>text only</p>);
    const event = { key: "Tab", shiftKey: false } as KeyboardEvent;
    expect(containTabFocus(event, container)).toBe(true);
  });
});

describe("Tooltip", () => {
  it("is not rendered until triggered", () => {
    render(
      <Tooltip content="Regenerate this segment only">
        <button type="button">Re-render</button>
      </Tooltip>,
    );
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("shows immediately on focus", async () => {
    /**
     * No delay on focus: a keyboard user has already committed to the control,
     * so a delay reads as lag rather than as restraint.
     */
    render(
      <Tooltip content="Regenerate this segment only">
        <button type="button">Re-render</button>
      </Tooltip>,
    );
    await userEvent.tab();
    expect(screen.getByRole("tooltip")).toHaveTextContent(
      "Regenerate this segment only",
    );
  });

  it("describes the control while shown", async () => {
    render(
      <Tooltip content="Regenerate this segment only">
        <button type="button">Re-render</button>
      </Tooltip>,
    );
    await userEvent.tab();
    expect(screen.getByRole("button")).toHaveAccessibleDescription(
      "Regenerate this segment only",
    );
  });

  it("leaves no dangling aria-describedby when hidden", () => {
    // A reference to a removed node is announced as an empty description by
    // some screen readers, which is worse than no description.
    render(
      <Tooltip content="Regenerate this segment only">
        <button type="button">Re-render</button>
      </Tooltip>,
    );
    expect(screen.getByRole("button")).not.toHaveAttribute("aria-describedby");
  });

  it("hides on blur", async () => {
    render(
      <>
        <Tooltip content="Help">
          <button type="button">Re-render</button>
        </Tooltip>
        <button type="button">next</button>
      </>,
    );
    await userEvent.tab();
    expect(screen.getByRole("tooltip")).toBeInTheDocument();

    await userEvent.tab();
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("is dismissible with Escape without moving focus", async () => {
    /**
     * WCAG 2.2 SC 1.4.13. A tooltip that cannot be dismissed can permanently
     * obscure content underneath it.
     */
    render(
      <Tooltip content="Help">
        <button type="button">Re-render</button>
      </Tooltip>,
    );
    await userEvent.tab();
    const trigger = screen.getByRole("button");

    await userEvent.keyboard("{Escape}");

    expect(screen.queryByRole("tooltip")).toBeNull();
    expect(trigger).toHaveFocus();
  });

  it("waits for the delay before showing on hover", async () => {
    /**
     * Hover is delayed and focus is not, deliberately: a pointer crossing a
     * control is not yet an intent to read about it, whereas focusing one is.
     *
     * Driven with fireEvent and the timer API rather than userEvent, whose
     * fake-timer bridge deadlocks on pointer events here.
     */
    vi.useFakeTimers();
    try {
      render(
        <Tooltip content="Help" delay={200}>
          <button type="button">Re-render</button>
        </Tooltip>,
      );
      const trigger = screen.getByRole("button");

      fireEvent.pointerEnter(trigger.parentElement as Element);
      expect(screen.queryByRole("tooltip")).toBeNull();

      await act(async () => {
        await vi.advanceTimersByTimeAsync(250);
      });

      expect(screen.getByRole("tooltip")).toBeInTheDocument();
    } finally {
      vi.useRealTimers();
    }
  });

  it("cancels a pending hover if the pointer leaves first", async () => {
    vi.useFakeTimers();
    try {
      render(
        <Tooltip content="Help" delay={200}>
          <button type="button">Re-render</button>
        </Tooltip>,
      );
      const wrapper = screen.getByRole("button").parentElement as Element;

      fireEvent.pointerEnter(wrapper);
      fireEvent.pointerLeave(wrapper);

      await act(async () => {
        await vi.advanceTimersByTimeAsync(500);
      });

      expect(screen.queryByRole("tooltip")).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
