/**
 * Join class names, dropping anything absent.
 *
 * CSS Module lookups are `string | undefined` under `noUncheckedIndexedAccess`,
 * which is correct -- a typo'd class name really does resolve to undefined --
 * so interpolating one straight into a template literal would print
 * "undefined" as a class. This makes the absence disappear instead.
 */
export function cx(
  ...values: readonly (string | false | null | undefined)[]
): string {
  return values
    .filter((value): value is string => typeof value === "string" && value !== "")
    .join(" ");
}
