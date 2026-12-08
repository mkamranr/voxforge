import type { Page } from "@playwright/test";

import type { Locale } from "../src/i18n/locales";
import type { ThemePreference } from "../src/theme/theme";

export const LOCALE_STORAGE_KEY = "voxforge.locale";
export const THEME_STORAGE_KEY = "voxforge.theme";

/**
 * Open a route with a theme and locale already chosen.
 *
 * Written to localStorage before the app boots rather than clicked through the
 * UI. Driving the controls would make every audit depend on the controls
 * working, so one broken Segmented would fail every accessibility test with a
 * misleading message.
 */
export async function visit(
  page: Page,
  path: string,
  { theme = "dark", locale = "en" }: { theme?: ThemePreference; locale?: Locale } = {},
): Promise<void> {
  await page.addInitScript(
    (entries: readonly (readonly [string, string])[]) => {
      for (const [key, value] of entries) window.localStorage.setItem(key, value);
    },
    [
      [THEME_STORAGE_KEY, theme],
      [LOCALE_STORAGE_KEY, locale],
    ] as const,
  );

  // Set on the page as well as in the config: a reused context can come back
  // without it, and a heading still fading in fails contrast at random.
  await page.emulateMedia({ reducedMotion: "reduce" });

  await page.goto(`/#${path}`);
  // The shell renders the main landmark on every route, so this is the
  // earliest point at which the page is meaningfully ready. The dictation
  // overlay lives outside the shell and has only its banner.
  const landmark = path === "/dictate" ? page.getByRole("banner") : page.getByRole("main");
  await landmark.first().waitFor();
  // Colours are only worth measuring once the requested theme is on the page.
  if (theme !== "system") {
    await page.locator(`html[data-theme="${theme}"]`).waitFor({ state: "attached" });
  }
  // And once a frame has been drawn: axe finds backgrounds by hit-testing,
  // and WebKit under load can answer before the first frame with nothing
  // behind the text, which axe reads as white.
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        requestAnimationFrame(() => {
          requestAnimationFrame(() => {
            resolve();
          });
        });
      }),
  );
}
