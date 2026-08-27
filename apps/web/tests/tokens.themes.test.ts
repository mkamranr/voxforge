/**
 * Structural invariants of the token files.
 *
 * The contrast test checks whether the colours are legible. This one checks
 * whether the theme system is coherent: that both themes define the same
 * vocabulary, and that the two places light has to be written stay identical.
 */

import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { describe, expect, it } from "vitest";

import { findBlock, parseStyleBlocks, resolveToken } from "@/tokens/cssVars";

const STYLES = join(dirname(fileURLToPath(import.meta.url)), "..", "src", "styles");

const primitiveBlocks = parseStyleBlocks(
  readFileSync(join(STYLES, "tokens.css"), "utf8"),
);
const themeBlocks = parseStyleBlocks(readFileSync(join(STYLES, "themes.css"), "utf8"));

const primitives = findBlock(primitiveBlocks, ":root").declarations;
const dark = findBlock(themeBlocks, ":root").declarations;
const lightAttribute = findBlock(themeBlocks, '[data-theme="light"]').declarations;
const lightMedia = findBlock(
  themeBlocks,
  ':root:not([data-theme="dark"])',
  "(prefers-color-scheme: light)",
).declarations;

describe("light theme is written twice and must stay identical", () => {
  /**
   * Plain CSS cannot share one declaration block between an attribute selector
   * and a media query, so the light theme is written in both places: the
   * attribute for an explicit choice, the media query for the system default.
   * Defining light in only one of them would leave a theme that works until the
   * user does the other thing. This test is what keeps the copies honest.
   */
  it("declares the same tokens in both places", () => {
    expect([...lightAttribute.keys()].sort()).toEqual([...lightMedia.keys()].sort());
  });

  it("declares the same values in both places", () => {
    for (const [token, value] of lightAttribute) {
      expect(lightMedia.get(token), `--${token} differs between the light blocks`).toBe(
        value,
      );
    }
  });
});

describe("themes define the same vocabulary", () => {
  it("light overrides every colour token dark defines", () => {
    // color-scheme is a mode switch, not a token; shadows are re-tuned for
    // light and are allowed to differ in count only if present in both.
    const darkTokens = [...dark.keys()].filter((token) => token !== "color-scheme");
    const missing = darkTokens.filter((token) => !lightAttribute.has(token));

    expect(
      missing,
      "tokens defined in dark but not light would fall through to the dark value",
    ).toEqual([]);
  });

  it("light adds nothing dark does not define", () => {
    const extra = [...lightAttribute.keys()].filter(
      (token) => token !== "color-scheme" && !dark.has(token),
    );

    expect(
      extra,
      "tokens defined only in light are undefined in the default theme",
    ).toEqual([]);
  });
});

describe("token references", () => {
  it("every semantic token resolves against the primitive layer", () => {
    for (const theme of [dark, lightAttribute]) {
      for (const token of theme.keys()) {
        if (token === "color-scheme") continue;
        expect(() => resolveToken(token, [theme, primitives]), `--${token}`).not.toThrow();
      }
    }
  });

  it("has no cyclic references", () => {
    // resolveToken throws on a cycle; asserting explicitly documents intent.
    for (const token of dark.keys()) {
      if (token === "color-scheme") continue;
      expect(() => resolveToken(token, [dark, primitives])).not.toThrow(/cyclic/);
    }
  });

  it("declares no primitive that no theme uses", () => {
    const referenced = new Set<string>();
    for (const theme of [dark, lightAttribute]) {
      for (const value of theme.values()) {
        for (const match of value.matchAll(/var\(\s*--([\w-]+)\s*\)/g)) {
          if (match[1] !== undefined) referenced.add(match[1]);
        }
      }
    }

    // Scale tokens are consumed by components rather than by themes, so only
    // the colour ramps are expected to be reachable from the theme layer.
    const colorRamp = /^(neutral|blue|red|green|amber)-\d+$/;
    const unusedColors = [...primitives.keys()].filter(
      (token) => colorRamp.test(token) && !referenced.has(token),
    );

    expect(unusedColors, "dead colours in the ramp; delete or use them").toEqual([]);
  });
});
