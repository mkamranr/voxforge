/**
 * Colour maths for WCAG contrast checking.
 *
 * Pure functions over hex strings. Used by the token contrast test, and
 * available at runtime for anywhere a user-chosen colour needs a legible
 * foreground picked for it.
 *
 * Reference: WCAG 2.2, Understanding SC 1.4.3 and 1.4.11.
 */

export interface Rgb {
  readonly r: number;
  readonly g: number;
  readonly b: number;
}

/** WCAG AA minimum for body text. */
export const AA_TEXT = 4.5;

/** WCAG AA minimum for large text (>=18.66px bold or >=24px). */
export const AA_LARGE_TEXT = 3;

/** WCAG AA minimum for UI components and graphical objects (SC 1.4.11). */
export const AA_NON_TEXT = 3;

const HEX_PATTERN = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

/**
 * Parse `#rgb` or `#rrggbb` into channel values.
 *
 * Returns `null` rather than throwing, so a caller checking many values can
 * report every bad one instead of dying on the first.
 */
export function parseHex(value: string): Rgb | null {
  const hex = value.trim();
  if (!HEX_PATTERN.test(hex)) return null;

  const body = hex.slice(1);
  const expanded =
    body.length === 3
      ? body
          .split("")
          .map((char) => char + char)
          .join("")
      : body;

  return {
    r: Number.parseInt(expanded.slice(0, 2), 16),
    g: Number.parseInt(expanded.slice(2, 4), 16),
    b: Number.parseInt(expanded.slice(4, 6), 16),
  };
}

/** Linearise one 0-255 sRGB channel. */
function linearise(channel: number): number {
  const normalised = channel / 255;
  return normalised <= 0.04045
    ? normalised / 12.92
    : ((normalised + 0.055) / 1.055) ** 2.4;
}

/** Relative luminance, 0 (black) to 1 (white). */
export function relativeLuminance({ r, g, b }: Rgb): number {
  return (
    0.2126 * linearise(r) + 0.7152 * linearise(g) + 0.0722 * linearise(b)
  );
}

/**
 * Contrast ratio between two hex colours, 1 to 21.
 *
 * Throws on unparseable input: a token that is not a colour is a bug in the
 * token file, and silently returning 1 would report it as a contrast failure
 * and send the reader looking in the wrong place.
 */
export function contrastRatio(foreground: string, background: string): number {
  const fg = parseHex(foreground);
  const bg = parseHex(background);
  if (fg === null) throw new Error(`not a hex colour: ${foreground}`);
  if (bg === null) throw new Error(`not a hex colour: ${background}`);

  const lighter = Math.max(relativeLuminance(fg), relativeLuminance(bg));
  const darker = Math.min(relativeLuminance(fg), relativeLuminance(bg));

  return (lighter + 0.05) / (darker + 0.05);
}

/** Whether a pair meets a given minimum, rounded the way reports quote it. */
export function meetsContrast(
  foreground: string,
  background: string,
  minimum: number,
): boolean {
  return Math.round(contrastRatio(foreground, background) * 100) / 100 >= minimum;
}
