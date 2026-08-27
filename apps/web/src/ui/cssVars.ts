import type { CSSProperties } from "react";

/**
 * The one sanctioned way to get runtime data into CSS.
 *
 * Spec §4 bans inline styles in feature components, and the lint rule enforces
 * it by rejecting object literals on a `style` attribute. That rule is aimed at
 * visual *decisions* -- a colour or a spacing value chosen in JSX, outside the
 * token system. Data-driven geometry is a different thing: a progress bar's
 * fill or a waveform's playhead position is a value, not a design choice, and
 * it cannot be expressed as a static class.
 *
 * Routing it through a custom property keeps the decision in CSS, where the
 * component's stylesheet decides what the number *means*, while JSX supplies
 * only the number. Passing this function's result is permitted by the rule;
 * an object literal is not.
 */
export function cssVars(
  variables: Readonly<Record<`--${string}`, string | number>>,
): CSSProperties {
  return variables;
}
