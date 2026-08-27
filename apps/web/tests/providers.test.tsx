/**
 * Locale and theme providers.
 *
 * Both work by mutating `<html>` rather than by wrapping children in a styled
 * div. That is deliberate and worth testing: portalled content (dialogs,
 * tooltips, and everything in batch 4) renders outside the React tree but
 * inside the document, so only attributes on the root element reach it.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { LocaleProvider } from "@/i18n/LocaleProvider";
import { useLocale } from "@/i18n/localeContext";
import { LOCALE_STORAGE_KEY, applyDocumentLocale } from "@/i18n/locales";
import { ThemeProvider } from "@/theme/ThemeProvider";
import {
  THEME_STORAGE_KEY,
  applyDocumentTheme,
  isThemePreference,
} from "@/theme/theme";
import { useTheme } from "@/theme/themeContext";

beforeEach(() => {
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
  document.documentElement.removeAttribute("dir");
  document.documentElement.removeAttribute("lang");
});

describe("applyDocumentLocale", () => {
  it("sets lang and dir on the root element", () => {
    const root = document.createElement("html");
    applyDocumentLocale("ar", root);
    expect(root.getAttribute("lang")).toBe("ar");
    expect(root.getAttribute("dir")).toBe("rtl");
  });

  it("sets ltr for a left-to-right locale", () => {
    const root = document.createElement("html");
    applyDocumentLocale("de", root);
    expect(root.getAttribute("dir")).toBe("ltr");
  });
});

describe("applyDocumentTheme", () => {
  it("sets the attribute for an explicit theme", () => {
    const root = document.createElement("html");
    applyDocumentTheme("light", root);
    expect(root.getAttribute("data-theme")).toBe("light");
  });

  it("removes the attribute for system", () => {
    /**
     * The interesting case. "system" must *remove* the attribute rather than
     * resolve to a value, so the prefers-color-scheme query in themes.css stays
     * in charge and the app keeps following the OS if it changes while open.
     * Resolving once at startup would freeze it.
     */
    const root = document.createElement("html");
    root.setAttribute("data-theme", "dark");
    applyDocumentTheme("system", root);
    expect(root.hasAttribute("data-theme")).toBe(false);
  });
});

function LocaleProbe(): React.JSX.Element {
  const { locale, dir, setLocale } = useLocale();
  return (
    <div>
      <span data-testid="locale">{locale}</span>
      <span data-testid="dir">{dir}</span>
      <button type="button" onClick={() => { setLocale("ar"); }}>
        arabic
      </button>
    </div>
  );
}

describe("LocaleProvider", () => {
  it("applies the initial locale to the document", () => {
    render(
      <LocaleProvider initialLocale="de">
        <LocaleProbe />
      </LocaleProvider>,
    );
    expect(document.documentElement.getAttribute("lang")).toBe("de");
    expect(document.documentElement.getAttribute("dir")).toBe("ltr");
  });

  it("flips the document direction when switching to Arabic", async () => {
    render(
      <LocaleProvider initialLocale="en">
        <LocaleProbe />
      </LocaleProvider>,
    );
    expect(document.documentElement.getAttribute("dir")).toBe("ltr");

    await userEvent.click(screen.getByRole("button", { name: "arabic" }));

    expect(screen.getByTestId("locale")).toHaveTextContent("ar");
    expect(document.documentElement.getAttribute("dir")).toBe("rtl");
  });

  it("persists the choice", async () => {
    render(
      <LocaleProvider initialLocale="en">
        <LocaleProbe />
      </LocaleProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "arabic" }));
    expect(localStorage.getItem(LOCALE_STORAGE_KEY)).toBe("ar");
  });

  it("throws a useful error when used outside a provider", () => {
    expect(() => render(<LocaleProbe />)).toThrow(/LocaleProvider/);
  });
});

function ThemeProbe(): React.JSX.Element {
  const { theme, setTheme } = useTheme();
  return (
    <div>
      <span data-testid="theme">{theme}</span>
      <button type="button" onClick={() => { setTheme("light"); }}>
        light
      </button>
      <button type="button" onClick={() => { setTheme("system"); }}>
        system
      </button>
    </div>
  );
}

describe("ThemeProvider", () => {
  it("defaults to system", () => {
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("theme")).toHaveTextContent("system");
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  });

  it("applies and persists an explicit theme", async () => {
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    await userEvent.click(screen.getByRole("button", { name: "light" }));

    expect(document.documentElement.getAttribute("data-theme")).toBe("light");
    expect(localStorage.getItem(THEME_STORAGE_KEY)).toBe("light");
  });

  it("returns control to the OS when set back to system", async () => {
    render(
      <ThemeProvider initialTheme="dark">
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");

    await userEvent.click(screen.getByRole("button", { name: "system" }));

    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  });

  it("ignores a stored value that is not a theme", () => {
    localStorage.setItem(THEME_STORAGE_KEY, "chartreuse");
    render(
      <ThemeProvider>
        <ThemeProbe />
      </ThemeProvider>,
    );
    expect(screen.getByTestId("theme")).toHaveTextContent("system");
  });

  it.each(["system", "light", "dark"])("accepts %s as a preference", (value) => {
    expect(isThemePreference(value)).toBe(true);
  });

  it.each(["", "auto", "Dark", null, 3])("rejects %s", (value) => {
    expect(isThemePreference(value)).toBe(false);
  });

  it("throws a useful error when used outside a provider", () => {
    expect(() => render(<ThemeProbe />)).toThrow(/ThemeProvider/);
  });
});
