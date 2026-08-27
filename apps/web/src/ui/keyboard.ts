/**
 * Arrow-key navigation for composite widgets.
 *
 * A pure function rather than a hook, because the interesting part is a
 * calculation and calculations are worth testing exhaustively. Tabs, Segmented,
 * and Menu all share it.
 *
 * The part that is easy to get wrong: in a right-to-left layout, ArrowRight
 * moves towards the *previous* item. WAI-ARIA specifies horizontal arrow keys
 * as following the reading direction, not the physical screen direction, so an
 * Arabic user pressing ArrowRight expects to move the way their eye moves.
 * Getting this wrong is invisible to anyone testing only in English.
 */

export type Orientation = "horizontal" | "vertical";
export type Direction = "ltr" | "rtl";

export interface MoveOptions {
  readonly orientation: Orientation;
  readonly dir: Direction;
  /** Wrap around at the ends. Default true, per the WAI-ARIA patterns. */
  readonly loop?: boolean;
}

/**
 * Which way a key travels through the list: `1` forward, `-1` backward, `null`
 * if it is not a navigation key.
 *
 * Home and End have a direction too, and it is not the one you get by
 * comparing indices. End lands on the last item and, if that item is disabled,
 * must scan *backward* to find a usable one -- scanning forward from the end
 * wraps around to the beginning and lands on the wrong item entirely. Arrow
 * keys have the same problem whenever they wrap. Deriving direction from the
 * key rather than from the resulting index is what makes both correct.
 */
export function stepDirection(
  key: string,
  { orientation, dir }: Pick<MoveOptions, "orientation" | "dir">,
): 1 | -1 | null {
  const forwardKey = orientation === "vertical" ? "ArrowDown" : nextKey(dir);
  const backwardKey = orientation === "vertical" ? "ArrowUp" : previousKey(dir);

  if (key === forwardKey || key === "Home") return 1;
  if (key === backwardKey || key === "End") return -1;
  return null;
}

/**
 * The index a key press should move focus to, or `null` if the key is not a
 * navigation key and should be left alone.
 */
export function moveIndex(
  key: string,
  current: number,
  count: number,
  options: MoveOptions,
): number | null {
  if (count <= 0) return null;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;

  const direction = stepDirection(key, options);
  if (direction === null) return null;

  return step(current, direction, count, options.loop ?? true);
}

function nextKey(dir: Direction): string {
  return dir === "rtl" ? "ArrowLeft" : "ArrowRight";
}

function previousKey(dir: Direction): string {
  return dir === "rtl" ? "ArrowRight" : "ArrowLeft";
}

function step(current: number, delta: number, count: number, loop: boolean): number {
  const next = current + delta;
  if (next >= 0 && next < count) return next;
  if (!loop) return current;
  return (next + count) % count;
}

/**
 * Skip disabled entries when moving.
 *
 * Returns the first enabled index in the direction of travel, or the current
 * index if every other option is disabled. Wraps at most once, so a list where
 * everything is disabled terminates rather than spinning.
 */
export function moveToEnabled(
  key: string,
  current: number,
  disabled: readonly boolean[],
  options: MoveOptions,
): number | null {
  const count = disabled.length;
  const first = moveIndex(key, current, count, options);
  if (first === null) return null;

  const delta = stepDirection(key, options) ?? 1;

  let candidate = first;
  for (let attempts = 0; attempts < count; attempts += 1) {
    if (disabled[candidate] !== true) return candidate;
    candidate = (candidate + delta + count) % count;
  }

  return current;
}
