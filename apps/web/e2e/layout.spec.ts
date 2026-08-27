import { expect, test } from "@playwright/test";

import { AUDITED_PATHS } from "../src/app/navigation";

import { visit } from "./support";

/**
 * Layout integrity under the two locales that stress it differently.
 *
 * German compounds run 30-50% longer than their English equivalents and
 * overflow controls sized by eye in English. Arabic mirrors the layout, which
 * breaks anything holding a physical offset that check-css.sh could not see --
 * an inline style, a transform, a canvas.
 *
 * Neither failure is visible to axe: an overflowing button is still labelled
 * and still contrasty. It is just unreadable.
 */

test.describe("German does not clip or overflow", () => {
  for (const path of AUDITED_PATHS) {
    test(`${path} fits its controls`, async ({ page }) => {
      await visit(page, path, { locale: "de" });

      const clipped = await page.evaluate(() => {
        const offenders: string[] = [];
        const candidates = document.querySelectorAll<HTMLElement>(
          "button, a, th, label, [role='tab'], [role='radio']",
        );

        for (const element of candidates) {
          // Visually-hidden labels are clipped to 1px on purpose -- that is
          // what makes them available to a screen reader without occupying
          // space. Measuring them as overflow is measuring the technique.
          if (element.classList.contains("visually-hidden")) continue;
          if (getComputedStyle(element).clipPath.startsWith("inset(50%")) continue;

          // Allow a pixel of sub-pixel rounding slack.
          if (element.scrollWidth > element.clientWidth + 1) {
            offenders.push(
              `${element.tagName}.${element.className}: ${String(element.scrollWidth)} > ${String(element.clientWidth)} — ${element.textContent.trim().slice(0, 40)}`,
            );
          }
        }
        return offenders;
      });

      expect(clipped).toEqual([]);
    });
  }
});

test.describe("the page never scrolls sideways", () => {
  for (const locale of ["en", "de", "ar"] as const) {
    test(`gallery has no horizontal overflow in ${locale}`, async ({ page }) => {
      await visit(page, "/gallery", { locale });

      const overflow = await page.evaluate(() => ({
        scroll: document.documentElement.scrollWidth,
        client: document.documentElement.clientWidth,
      }));

      expect(overflow.scroll).toBeLessThanOrEqual(overflow.client + 1);
    });
  }
});

test("the layout mirrors in Arabic", async ({ page }) => {
  await visit(page, "/gallery", { locale: "ar" });

  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");
  await expect(page.locator("html")).toHaveAttribute("lang", "ar");

  // The navigation rail moves to the right edge. If this fails, a physical
  // property survived somewhere check-css.sh does not look.
  const navBox = await page.getByRole("navigation").boundingBox();
  const viewport = page.viewportSize();
  expect(navBox).not.toBeNull();
  expect(viewport).not.toBeNull();
  expect(navBox?.x ?? 0).toBeGreaterThan((viewport?.width ?? 0) / 2);
});

test("both themes actually apply", async ({ browser }) => {
  /**
   * A fresh page per theme, not two visits on one page. addInitScript only
   * runs on navigation, and navigating to the same URL twice -- same hash
   * included -- does not reload, so the second theme never took effect and the
   * test compared light against light while looking like a real comparison.
   */
  const readBackground = async (theme: "light" | "dark"): Promise<string> => {
    const page = await browser.newPage();
    try {
      await visit(page, "/gallery", { theme });
      return await page.evaluate(
        () => getComputedStyle(document.body).backgroundColor,
      );
    } finally {
      await page.close();
    }
  };

  expect(await readBackground("light")).not.toBe(await readBackground("dark"));
});
