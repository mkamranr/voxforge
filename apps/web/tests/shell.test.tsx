/**
 * The navigation shell.
 *
 * Rendered through the real router, because the interesting behaviours --
 * active state, the skip link, and route changes -- only exist in that context.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router";
import { beforeEach, describe, expect, it } from "vitest";

import { AppShell } from "@/app/AppShell";
import { AUDITED_PATHS, SECTIONS } from "@/app/navigation";
import { LocaleProvider } from "@/i18n/LocaleProvider";
import { Gallery } from "@/routes/Gallery";
import { SectionPage } from "@/routes/SectionPage";
import { ThemeProvider } from "@/theme/ThemeProvider";

function renderApp(initialPath = "/voices"): void {
  const router = createMemoryRouter(
    [
      {
        path: "/",
        element: <AppShell />,
        children: [
          ...SECTIONS.map((section) => ({
            path: section.path.slice(1),
            element: <SectionPage section={section} />,
          })),
          { path: "gallery", element: <Gallery /> },
        ],
      },
    ],
    { initialEntries: [initialPath] },
  );

  render(
    <ThemeProvider initialTheme="dark">
      <LocaleProvider initialLocale="en">
        <RouterProvider router={router} />
      </LocaleProvider>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  localStorage.clear();
});

describe("landmarks", () => {
  it("has one main and one named navigation", () => {
    renderApp();
    expect(screen.getByRole("main")).toBeInTheDocument();
    expect(
      screen.getByRole("navigation", { name: "Primary navigation" }),
    ).toBeInTheDocument();
  });

  it("lists every section", () => {
    renderApp();
    const nav = screen.getByRole("navigation", { name: "Primary navigation" });
    expect(nav.querySelectorAll("a")).toHaveLength(SECTIONS.length);
  });
});

describe("skip link", () => {
  it("is the first thing a keyboard user reaches", async () => {
    /**
     * WCAG 2.4.1. Without it, reaching the content means tabbing through the
     * entire navigation rail on every route.
     */
    renderApp();
    await userEvent.tab();
    expect(screen.getByRole("link", { name: "Skip to content" })).toHaveFocus();
  });

  it("points at the main landmark", () => {
    renderApp();
    const link = screen.getByRole("link", { name: "Skip to content" });
    const target = link.getAttribute("href")?.slice(1) ?? "";
    expect(screen.getByRole("main")).toHaveAttribute("id", target);
  });

  it("targets an element that can actually receive focus", () => {
    /**
     * The bug that makes most skip links useless: the browser scrolls to the
     * anchor but leaves focus behind, so the next Tab continues from the
     * navigation. A negative tabindex on the target is what fixes it.
     */
    expect(screen.queryByRole("main")).toBeNull();
    renderApp();
    expect(screen.getByRole("main")).toHaveAttribute("tabindex", "-1");
  });
});

describe("navigation", () => {
  it("marks the current section for assistive technology, not just visually", () => {
    renderApp("/dub");
    expect(screen.getByRole("link", { name: "Dub" })).toHaveAttribute(
      "aria-current",
      "page",
    );
  });

  it("marks exactly one link current", () => {
    renderApp("/dub");
    const current = screen
      .getAllByRole("link")
      .filter((link) => link.getAttribute("aria-current") === "page");
    expect(current).toHaveLength(1);
  });

  it("changes route on click", async () => {
    renderApp("/voices");
    await userEvent.click(screen.getByRole("link", { name: "Library" }));
    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Library" })).toBeInTheDocument();
    });
  });
});

describe("empty states", () => {
  it.each(SECTIONS.map((section) => [section.id, section.path, section.milestone]))(
    "%s explains itself and names its milestone",
    async (_id, path, milestone) => {
      /**
       * An empty screen with no explanation reads as broken. One that names the
       * milestone filling it reads as planned -- the same reasoning as the
       * placeholder package READMEs.
       */
      renderApp(path);
      await waitFor(() => {
        expect(screen.getByText(`Arriving in ${milestone}`)).toBeInTheDocument();
      });
    },
  );

  it("gives every section a heading", async () => {
    for (const section of SECTIONS) {
      renderApp(section.path);
      await waitFor(() => {
        expect(screen.getAllByRole("heading", { level: 1 }).length).toBeGreaterThan(0);
      });
      screen.getByRole("main").remove();
    }
  });
});

describe("shell controls", () => {
  it("offers a theme control", () => {
    renderApp();
    expect(screen.getByRole("radiogroup", { name: "Theme" })).toBeInTheDocument();
  });

  it("switches the document theme", async () => {
    renderApp();
    await userEvent.click(screen.getByRole("radio", { name: "Light" }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
  });

  it("offers a language control listing native names", () => {
    /**
     * Native names, not English ones. Someone looking for their language scans
     * for "العربية" -- and may be switching away from a language they cannot
     * read, which is precisely when an English label is useless.
     */
    renderApp();
    const select = screen.getByLabelText("Language");
    expect(select).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "العربية" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "Deutsch" })).toBeInTheDocument();
  });

  it("switches document direction when Arabic is chosen", async () => {
    renderApp();
    await userEvent.selectOptions(screen.getByLabelText("Language"), "ar");
    await waitFor(() => {
      expect(document.documentElement.getAttribute("dir")).toBe("rtl");
    });
  });
});

describe("audited route list", () => {
  it("covers every section plus the gallery", () => {
    // The Playwright audit iterates this list. If a section is added to
    // SECTIONS and this drifts, a route ships unaudited.
    expect(AUDITED_PATHS).toEqual([
      ...SECTIONS.map((s) => s.path),
      "/gallery",
      // Renders outside the shell in its own window, so without this entry it
      // would be the one screen nothing audits -- and the one that opens a
      // microphone.
      "/dictate",
    ]);
  });
});
