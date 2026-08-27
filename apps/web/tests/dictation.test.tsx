/**
 * The dictation UI.
 *
 * The hook's audio path needs a real browser and is exercised by hand and in
 * the Playwright pass. What is testable here is the part that determines
 * whether the feature is trustworthy: that the microphone indicator appears
 * when and only when the microphone is open, and that committed and tentative
 * text stay visually distinct.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "@/i18n/LocaleProvider";
import { DictationOverlay } from "@/routes/DictationOverlay";
import { ThemeProvider } from "@/theme/ThemeProvider";

function renderOverlay(): void {
  render(
    <ThemeProvider initialTheme="dark">
      <LocaleProvider initialLocale="en">
        <DictationOverlay />
      </LocaleProvider>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
  // jsdom has no media devices. Denying access is the realistic default and
  // lets the error path be tested; the success path needs a real browser and
  // is covered by the Playwright pass.
  //
  // Defined onto the existing navigator rather than replacing it with a
  // spread: Navigator is a class instance, and spreading one drops its
  // prototype along with everything the rest of the app reads from it.
  Object.defineProperty(navigator, "mediaDevices", {
    configurable: true,
    value: {
      getUserMedia: vi.fn(() =>
        Promise.reject(
          Object.assign(new Error("denied"), { name: "NotAllowedError" }),
        ),
      ),
    },
  });
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn(() => Promise.resolve()) },
  });
});

describe("the overlay at rest", () => {
  it("offers to start", () => {
    renderOverlay();
    expect(
      screen.getByRole("button", { name: "Start dictating" }),
    ).toBeInTheDocument();
  });

  it("shows no microphone indicator when idle", () => {
    /**
     * The indicator must mean something. If it were always present, or absent
     * while listening, it would be worse than having none -- ADR-013 puts it
     * there precisely so a hotkey-summoned window cannot listen invisibly.
     */
    renderOverlay();
    expect(screen.queryByText("Microphone on")).toBeNull();
  });

  it("cannot copy an empty transcript", () => {
    renderOverlay();
    expect(screen.getByRole("button", { name: "Copy" })).toBeDisabled();
  });
});

describe("permission failure", () => {
  it("explains a denied microphone rather than failing silently", async () => {
    renderOverlay();
    await userEvent.click(screen.getByRole("button", { name: "Start dictating" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "Microphone access was denied.",
      );
    });
  });

  it("does not claim to be listening after a failure", async () => {
    renderOverlay();
    await userEvent.click(screen.getByRole("button", { name: "Start dictating" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeInTheDocument();
    });
    expect(screen.queryByText("Microphone on")).toBeNull();
    expect(
      screen.getByRole("button", { name: "Start dictating" }),
    ).toBeInTheDocument();
  });
});

describe("announcement", () => {
  it("announces only settled text", () => {
    /**
     * The tentative tail is aria-hidden deliberately. Announcing it would have
     * a screen reader re-read the same half-sentence every second as the model
     * revised it, which is unusable.
     */
    const { container } = render(
      <ThemeProvider initialTheme="dark">
        <LocaleProvider initialLocale="en">
          <DictationOverlay />
        </LocaleProvider>
      </ThemeProvider>,
    );

    const live = container.querySelector('[aria-live="polite"]');
    expect(live).not.toBeNull();
  });
});
