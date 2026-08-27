export const THEMES = ["system", "light", "dark"] as const;
export type ThemePreference = (typeof THEMES)[number];

export const THEME_STORAGE_KEY = "voxforge.theme";

export function isThemePreference(value: unknown): value is ThemePreference {
  return typeof value === "string" && (THEMES as readonly string[]).includes(value);
}

/**
 * Apply a theme preference to the document element.
 *
 * "system" *removes* the attribute rather than resolving it to a value. That
 * hands the decision back to the prefers-color-scheme query in themes.css, so
 * the app keeps tracking the OS if the user changes it while the app is open --
 * which resolving once at startup would not do.
 */
export function applyDocumentTheme(theme: ThemePreference, root: HTMLElement): void {
  if (theme === "system") {
    root.removeAttribute("data-theme");
  } else {
    root.setAttribute("data-theme", theme);
  }
}

export function readStoredTheme(): ThemePreference {
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return isThemePreference(stored) ? stored : "system";
  } catch {
    return "system";
  }
}

export function storeTheme(theme: ThemePreference): void {
  try {
    localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    // Unpersistable preferences still apply for this session.
  }
}
