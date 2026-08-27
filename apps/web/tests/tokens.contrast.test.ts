/**
 * Every semantic colour pair, in both themes, against WCAG 2.2 AA.
 *
 * This exists because axe cannot do it. axe inspects what a rendered route
 * actually produces, so a token pair that is only used on a route nobody wrote
 * yet -- or only in a state nobody triggered -- is invisible to it. The token
 * table is finite and knowable now, so it is checked now.
 *
 * A failure here is a token bug, not a test bug. Fix the value in themes.css.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { AA_NON_TEXT, AA_TEXT, contrastRatio, parseHex } from "@/tokens/color";
import { findBlock, parseStyleBlocks, resolveToken } from "@/tokens/cssVars";

const STYLES = join(dirname(fileURLToPath(import.meta.url)), "..", "src", "styles");

const primitives = findBlock(
  parseStyleBlocks(readFileSync(join(STYLES, "tokens.css"), "utf8")),
  ":root",
).declarations;

const themeBlocks = parseStyleBlocks(readFileSync(join(STYLES, "themes.css"), "utf8"));

const THEMES = {
  dark: findBlock(themeBlocks, ":root").declarations,
  light: findBlock(themeBlocks, '[data-theme="light"]').declarations,
} as const;

function value(token: string, theme: keyof typeof THEMES): string {
  return resolveToken(token, [THEMES[theme], primitives]);
}

/** Surfaces that arbitrary body text can sit on. */
const TEXT_SURFACES = [
  "surface-sunken",
  "surface-base",
  "surface-raised",
  "surface-overlay",
  "surface-inset",
  "surface-hover",
  "surface-active",
] as const;

/** Foregrounds that must be legible on any of the above. */
const TEXT_COLORS = [
  "text-primary",
  "text-secondary",
  "text-muted",
  "accent-text",
  "danger-text",
  "success-text",
  "warning-text",
  "info-text",
] as const;

/** Filled controls: the label colour must be legible on its own fill. */
const FILLED_PAIRS = [
  ["on-accent", "accent"],
  ["on-danger", "danger"],
  ["on-success", "success"],
  ["on-warning", "warning"],
] as const;

/** Tinted backgrounds that carry primary text. */
const TINTED_SURFACES = [
  "surface-selected",
  "accent-subtle",
  "danger-subtle",
  "success-subtle",
  "warning-subtle",
  "control-bg",
  "control-bg-hover",
  "control-bg-active",
] as const;

/**
 * Non-text pairs, SC 1.4.11. Boundaries and indicators must be perceivable
 * even though they contain no glyphs.
 */
const NON_TEXT_PAIRS = [
  ["border-strong", "surface-base"],
  ["border-strong", "surface-raised"],
  ["control-border", "surface-raised"],
  ["focus-ring", "surface-base"],
  ["focus-ring", "surface-raised"],
  ["focus-ring", "surface-overlay"],
  ["focus-ring", "control-bg"],
  ["accent", "surface-base"],
  ["accent", "surface-raised"],
  ["danger", "surface-raised"],
  ["success", "surface-raised"],
  ["warning", "surface-raised"],
  // The waveform is a data visualisation: its marks carry meaning, so they are
  // graphical objects under 1.4.11 rather than decoration.
  ["wave-peak", "surface-raised"],
  ["wave-peak-muted", "surface-raised"],
  ["wave-playhead", "surface-raised"],
] as const;

/**
 * Exempt, with the reason recorded.
 *
 * WCAG 1.4.3 excludes text in inactive controls, and 1.4.11 excludes purely
 * decorative boundaries. Listing them here rather than omitting them keeps the
 * exemption a decision someone made rather than an oversight.
 */
const EXEMPT = {
  "text-disabled": "SC 1.4.3 exempts text in inactive components",
  "border-subtle": "decorative hairline; identifies no component",
  "border-default":
    "structural divider between regions. SC 1.4.11 covers information required " +
    "to identify a component; a region divider is not that. Controls use " +
    "--control-border, which is held to 3:1 and tested.",
  "wave-axis": "decorative gridline; the data is carried by --wave-peak",
} as const;

describe.each(["dark", "light"] as const)("%s theme", (theme) => {
  describe("body text on every surface it can appear on", () => {
    const cases = TEXT_COLORS.flatMap((fg) =>
      TEXT_SURFACES.map((bg) => [fg, bg] as const),
    );

    it.each(cases)("%s on %s meets AA (4.5:1)", (fg, bg) => {
      const ratio = contrastRatio(value(fg, theme), value(bg, theme));
      expect(
        Math.round(ratio * 100) / 100,
        `--${fg} (${value(fg, theme)}) on --${bg} (${value(bg, theme)})`,
      ).toBeGreaterThanOrEqual(AA_TEXT);
    });
  });

  describe("labels on filled controls", () => {
    it.each(FILLED_PAIRS)("%s on %s meets AA (4.5:1)", (fg, bg) => {
      const ratio = contrastRatio(value(fg, theme), value(bg, theme));
      expect(
        Math.round(ratio * 100) / 100,
        `--${fg} (${value(fg, theme)}) on --${bg} (${value(bg, theme)})`,
      ).toBeGreaterThanOrEqual(AA_TEXT);
    });
  });

  describe("primary text on tinted backgrounds", () => {
    it.each(TINTED_SURFACES)("text-primary on %s meets AA (4.5:1)", (bg) => {
      const ratio = contrastRatio(value("text-primary", theme), value(bg, theme));
      expect(
        Math.round(ratio * 100) / 100,
        `--text-primary (${value("text-primary", theme)}) on --${bg} (${value(bg, theme)})`,
      ).toBeGreaterThanOrEqual(AA_TEXT);
    });
  });

  describe("non-text contrast, SC 1.4.11", () => {
    it.each(NON_TEXT_PAIRS)("%s against %s meets 3:1", (fg, bg) => {
      const ratio = contrastRatio(value(fg, theme), value(bg, theme));
      expect(
        Math.round(ratio * 100) / 100,
        `--${fg} (${value(fg, theme)}) on --${bg} (${value(bg, theme)})`,
      ).toBeGreaterThanOrEqual(AA_NON_TEXT);
    });
  });

  it("resolves every semantic token to a value", () => {
    for (const token of THEMES[theme].keys()) {
      expect(() => value(token, theme), `--${token}`).not.toThrow();
    }
  });

  it("resolves every colour token to a parseable hex value", () => {
    for (const token of THEMES[theme].keys()) {
      const resolved = value(token, theme);
      // Shadows and color-scheme are not colours; skip anything non-hex by shape.
      if (!resolved.startsWith("#")) continue;
      expect(parseHex(resolved), `--${token} = ${resolved}`).not.toBeNull();
    }
  });
});

describe("exemptions", () => {
  it("documents why each exempt token is exempt", () => {
    for (const [token, reason] of Object.entries(EXEMPT)) {
      expect(reason.length, token).toBeGreaterThan(10);
      expect(THEMES.dark.has(token) || THEMES.light.has(token), token).toBe(true);
    }
  });

  it("does not exempt anything that is actually checked", () => {
    const checked = new Set<string>([
      ...TEXT_COLORS,
      ...TEXT_SURFACES,
      ...TINTED_SURFACES,
      ...FILLED_PAIRS.flat(),
      ...NON_TEXT_PAIRS.flat(),
    ]);
    for (const token of Object.keys(EXEMPT)) {
      expect(checked.has(token), `--${token} is both exempt and checked`).toBe(false);
    }
  });
});
