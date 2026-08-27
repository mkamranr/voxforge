import { expect, test } from "@playwright/test";

import { visit } from "./support";

/**
 * Keyboard behaviour that needs a real browser.
 *
 * Everything here was either untestable in jsdom or was passing there for the
 * wrong reason. Range-input stepping is unimplemented in jsdom entirely; focus
 * containment depends on real layout and on the browser's own tab order rather
 * than on a synthesised approximation of it.
 */

test("the skip link jumps focus to the main landmark", async ({ page }) => {
  await visit(page, "/voices");

  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: "Skip to content" })).toBeFocused();

  await page.keyboard.press("Enter");

  // Focus must land on <main>, not merely scroll to it. Without tabIndex={-1}
  // on the target the browser scrolls and leaves focus behind, and the next
  // Tab continues from the navigation.
  await expect(page.getByRole("main")).toBeFocused();
});

test("every interactive element in the gallery is reachable by Tab", async ({ page }) => {
  await visit(page, "/gallery");

  const reached = new Set<string>();
  for (let press = 0; press < 60; press += 1) {
    await page.keyboard.press("Tab");
    const describe = await page.evaluate(() => {
      const element = document.activeElement;
      if (element === null || element === document.body) return null;
      const label = element.getAttribute("aria-label");
      const text = element.textContent.trim().slice(0, 24);
      return `${element.tagName}:${label ?? text}`;
    });
    if (describe !== null) reached.add(describe);
  }

  // A rough but meaningful floor: the gallery has well over twenty controls,
  // and a trap or an unreachable region shows up immediately as a low count.
  expect(reached.size).toBeGreaterThan(20);
});

test("the slider steps with arrow keys", async ({ page }) => {
  // jsdom answers a key press on a range input with "Not implemented", so this
  // assertion can only exist here.
  await visit(page, "/gallery");

  const slider = page.getByRole("slider", { name: "Speech rate" });
  await slider.focus();
  const before = await slider.inputValue();

  await page.keyboard.press("ArrowRight");
  const after = await slider.inputValue();

  expect(Number(after)).toBeGreaterThan(Number(before));

  await page.keyboard.press("Home");
  expect(Number(await slider.inputValue())).toBe(50);

  await page.keyboard.press("End");
  expect(Number(await slider.inputValue())).toBe(200);
});

test("the dialog contains focus and returns it on close", async ({ page }) => {
  await visit(page, "/gallery");

  const opener = page.getByRole("button", { name: "Open dialog" });
  await opener.click();
  await page.getByRole("dialog").waitFor();

  for (let press = 0; press < 10; press += 1) {
    await page.keyboard.press("Tab");
    const inside = await page.evaluate(() => {
      const dialog = document.querySelector('[role="dialog"]');
      if (dialog === null) return false;
      return dialog.contains(document.activeElement);
    });
    expect(inside, `focus escaped the dialog after ${String(press + 1)} presses`).toBe(true);
  }

  await page.keyboard.press("Escape");
  await expect(opener).toBeFocused();
});

test("tabs move with arrow keys and the panel follows", async ({ page }) => {
  await visit(page, "/gallery");

  await page.getByRole("tab", { name: "Source" }).focus();
  await page.keyboard.press("ArrowRight");

  await expect(page.getByRole("tab", { name: "Literal" })).toBeFocused();
  await expect(page.getByRole("tabpanel")).toContainText("literal");
});

test("arrow keys follow reading order in Arabic", async ({ page }) => {
  /**
   * ArrowRight moves to the *previous* tab in RTL, because WAI-ARIA specifies
   * horizontal arrows as following reading direction. Verified in a real
   * browser with a real RTL layout, not only in the unit test's simulation.
   */
  await visit(page, "/gallery", { locale: "ar" });

  await expect(page.locator("html")).toHaveAttribute("dir", "rtl");

  await page.getByRole("tab", { name: "Source" }).focus();
  await page.keyboard.press("ArrowRight");

  /*
   * Wrapping backwards from the first tab reaches the last one -- which is
   * disabled -- so focus continues past it to "Adapted". Two behaviours in one
   * assertion: reading-order arrows, and skipping disabled options.
   */
  await expect(page.getByRole("tab", { name: "Adapted" })).toBeFocused();
});
