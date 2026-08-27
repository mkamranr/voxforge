import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

import { AUDITED_PATHS } from "../src/app/navigation";

import { visit } from "./support";

/**
 * Gap G9: axe in CI on every route.
 *
 * Every route is audited in both themes and both writing directions, because
 * each combination can fail on its own: a contrast pair only reachable in
 * light, or an element that overflows only when the layout mirrors.
 *
 * This complements the token contrast test rather than duplicating it. That
 * test checks every declared token pair, including ones no route renders; this
 * one checks what the page actually composes, including things tokens cannot
 * know about -- a missing label, a heading level skipped, an ARIA attribute on
 * an element that cannot carry it.
 */

const WCAG_AA = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"];

const VARIANTS = [
  { theme: "dark", locale: "en", label: "dark / English" },
  { theme: "light", locale: "en", label: "light / English" },
  { theme: "dark", locale: "ar", label: "dark / Arabic (RTL)" },
  { theme: "light", locale: "de", label: "light / German" },
] as const;

for (const variant of VARIANTS) {
  test.describe(variant.label, () => {
    for (const path of AUDITED_PATHS) {
      test(`${path} has no accessibility violations`, async ({ page }) => {
        await visit(page, path, { theme: variant.theme, locale: variant.locale });

        const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();

        expect(
          results.violations.map((violation) => ({
            id: violation.id,
            impact: violation.impact,
            nodes: violation.nodes.map((node) => node.target.join(" ")),
          })),
        ).toEqual([]);
      });
    }
  });
}

test.describe("overlays are audited in their open state", () => {
  /**
   * A closed dialog renders nothing, so the route audit above never sees it.
   * Overlays are where focus and ARIA go wrong most often, which makes "the
   * page passed" a misleading result if they are never opened.
   */
  test("the dialog passes while open", async ({ page }) => {
    await visit(page, "/gallery");
    await page.getByRole("button", { name: "Open dialog" }).click();
    await page.getByRole("dialog").waitFor();

    const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();
    expect(results.violations.map((violation) => violation.id)).toEqual([]);
  });

  test("the menu passes while open", async ({ page }) => {
    await visit(page, "/gallery");
    await page.getByRole("button", { name: "Segment actions" }).click();
    await page.getByRole("menu").waitFor();

    const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();
    expect(results.violations.map((violation) => violation.id)).toEqual([]);
  });

  test("the tooltip passes while shown", async ({ page }) => {
    await visit(page, "/gallery");
    await page.getByRole("button", { name: "With tooltip" }).focus();
    await page.getByRole("tooltip").waitFor();

    const results = await new AxeBuilder({ page }).withTags(WCAG_AA).analyze();
    expect(results.violations.map((violation) => violation.id)).toEqual([]);
  });
});
