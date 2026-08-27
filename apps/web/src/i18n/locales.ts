/**
 * The locales this build ships, and their layout consequences.
 *
 * Each entry drives `lang` and `dir` on `<html>`. Adding a locale is this file
 * plus a catalog; it is not a styling change, because component styles use
 * logical properties (see ADR-006 and scripts/check-css.sh).
 */

export const LOCALES = {
  en: { nativeName: "English", englishName: "English", dir: "ltr" },
  ar: { nativeName: "العربية", englishName: "Arabic", dir: "rtl" },
  de: { nativeName: "Deutsch", englishName: "German", dir: "ltr" },
} as const satisfies Record<string, LocaleMeta>;

export interface LocaleMeta {
  readonly nativeName: string;
  readonly englishName: string;
  readonly dir: "ltr" | "rtl";
}

export type Locale = keyof typeof LOCALES;

export const DEFAULT_LOCALE: Locale = "en";

export const LOCALE_CODES = Object.keys(LOCALES) as Locale[];

/** Storage key for an explicit user choice. */
export const LOCALE_STORAGE_KEY = "voxforge.locale";

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && Object.hasOwn(LOCALES, value);
}

export function directionOf(locale: Locale): "ltr" | "rtl" {
  return LOCALES[locale].dir;
}

/**
 * Narrow a BCP-47 tag to a locale we ship.
 *
 * Matches the language subtag, so `de-AT` and `ar-EG` resolve rather than
 * falling back to English. Region-specific catalogs are not a thing we have.
 */
export function matchLocale(tag: string | undefined): Locale | null {
  if (tag === undefined || tag === "") return null;

  const normalised = tag.toLowerCase();
  if (isLocale(normalised)) return normalised;

  const [language] = normalised.split("-");
  return isLocale(language) ? language : null;
}

/** Read the stored choice, tolerating storage being unavailable. */
export function readStoredLocale(): string | null {
  try {
    return localStorage.getItem(LOCALE_STORAGE_KEY);
  } catch {
    // Private mode or storage disabled. Not a reason to fail to render.
    return null;
  }
}

/** Persist a choice, tolerating storage being unavailable. */
export function storeLocale(locale: Locale): void {
  try {
    localStorage.setItem(LOCALE_STORAGE_KEY, locale);
  } catch {
    // A preference that cannot be persisted still applies for this session.
  }
}

/**
 * Resolve the locale to start in: explicit choice, then browser preferences,
 * then English.
 *
 * Written by hand rather than pulled in as a detector plugin -- there are two
 * sources, and a dependency to read two values is not a trade worth making.
 */
export function resolveInitialLocale(
  stored: string | null,
  browserLanguages: readonly string[] = [],
): Locale {
  const explicit = matchLocale(stored ?? undefined);
  if (explicit !== null) return explicit;

  for (const tag of browserLanguages) {
    const matched = matchLocale(tag);
    if (matched !== null) return matched;
  }

  return DEFAULT_LOCALE;
}

/**
 * Apply the locale to the document element.
 *
 * `lang` drives screen-reader pronunciation and hyphenation; `dir` is what
 * makes every logical property in the stylesheets resolve the other way round.
 * Both belong on `<html>` rather than a wrapper, so that portalled content --
 * dialogs, tooltips, menus -- inherits them despite rendering outside the
 * React tree.
 */
export function applyDocumentLocale(locale: Locale, root: HTMLElement): void {
  root.setAttribute("lang", locale);
  root.setAttribute("dir", directionOf(locale));
}
