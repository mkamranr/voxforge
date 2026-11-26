/**
 * A segment's position, as `m:ss.s`.
 *
 * Its own module rather than a helper inside the route: exporting a non-component
 * from a component file breaks fast refresh, and a pure function like this is
 * worth testing directly anyway.
 */
export function timecode(seconds: number): string {
  const whole = Math.max(0, seconds);
  const minutes = Math.floor(whole / 60);
  const rest = whole - minutes * 60;
  return `${String(minutes)}:${rest.toFixed(1).padStart(4, "0")}`;
}
