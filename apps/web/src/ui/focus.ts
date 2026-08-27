/**
 * Focus containment for modal surfaces.
 *
 * Written by hand rather than using the native `<dialog>` element. `<dialog>`
 * gives a real top layer and a browser-managed trap, which is genuinely
 * better -- but `showModal` is unimplemented in jsdom, so every behaviour below
 * would become untestable outside a browser, and WebKitGTK on the oldest Linux
 * target in the CI matrix (ADR-002) is the least reliable implementation of it.
 * Revisit once that floor moves.
 */

const FOCUSABLE = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  "[tabindex]:not([tabindex='-1'])",
  "audio[controls]",
  "video[controls]",
  "[contenteditable]:not([contenteditable='false'])",
].join(",");

/**
 * Focusable descendants in tab order.
 *
 * Filters on what the DOM states outright -- the `hidden` attribute and `inert`
 * ancestors -- rather than on rendered geometry.
 *
 * The tempting check is `offsetParent !== null`, which is how most focus traps
 * detect invisibility. It is wrong here twice over: it reports null for
 * `position: fixed` elements, which are perfectly visible, and it reports null
 * for *everything* in an environment without a layout engine. Under jsdom that
 * silently empties the list, and a trap whose list is empty still behaves
 * correctly by accident -- so the bug survives a green test suite and only
 * appears in a real browser.
 *
 * Elements hidden purely by layout are not filtered. Inside an open dialog that
 * is a rare case, and including a stray one costs a wasted Tab press; excluding
 * a real one costs an unreachable control.
 */
export function focusableWithin(container: HTMLElement): HTMLElement[] {
  return [...container.querySelectorAll<HTMLElement>(FOCUSABLE)].filter(
    (element) =>
      element.closest("[hidden]") === null && element.closest("[inert]") === null,
  );
}

/**
 * Handle a Tab press so focus cycles inside `container`.
 *
 * Returns true if the event was handled and should be prevented.
 */
export function containTabFocus(
  event: KeyboardEvent | React.KeyboardEvent,
  container: HTMLElement,
): boolean {
  if (event.key !== "Tab") return false;

  const focusable = focusableWithin(container);
  if (focusable.length === 0) {
    // Nothing to focus: keep focus on the container rather than letting Tab
    // escape to the page behind.
    return true;
  }

  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const active = document.activeElement;

  if (first === undefined || last === undefined) return true;

  if (event.shiftKey && (active === first || !container.contains(active))) {
    last.focus();
    return true;
  }

  if (!event.shiftKey && active === last) {
    first.focus();
    return true;
  }

  return false;
}

/**
 * Hide everything except `exempt` from assistive technology.
 *
 * Uses `inert`, which removes the subtree from the tab order *and* the
 * accessibility tree in one attribute. Marking only `aria-hidden` would leave
 * the background reachable by Tab, which is the version of this bug that gets
 * shipped most often: the screen reader is silent about the background but the
 * keyboard still walks straight into it.
 *
 * Returns a function that restores the previous state.
 */
export function inertSiblings(exempt: HTMLElement): () => void {
  const siblings = [...document.body.children].filter(
    (child): child is HTMLElement => child instanceof HTMLElement && child !== exempt,
  );

  // The attribute, not the property. The property does not reflect to an
  // attribute in every environment, and `closest("[inert]")` -- which is how
  // focusableWithin and anything else inspecting the tree asks the question --
  // sees only the attribute.
  const previous = siblings.map((element) => element.hasAttribute("inert"));
  for (const element of siblings) element.setAttribute("inert", "");

  return () => {
    siblings.forEach((element, index) => {
      if (previous[index] === true) element.setAttribute("inert", "");
      else element.removeAttribute("inert");
    });
  };
}
