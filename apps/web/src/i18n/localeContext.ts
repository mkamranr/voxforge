import { createContext, use } from "react";

import type { Locale } from "@/i18n/locales";

export interface LocaleContextValue {
  readonly locale: Locale;
  readonly dir: "ltr" | "rtl";
  readonly setLocale: (locale: Locale) => void;
}

/**
 * Kept out of LocaleProvider.tsx so that file exports only a component.
 * Mixing components and non-components in one module breaks Fast Refresh,
 * which the lint rule enforces.
 */
export const LocaleContext = createContext<LocaleContextValue | null>(null);

export function useLocale(): LocaleContextValue {
  const value = use(LocaleContext);
  if (value === null) {
    throw new Error("useLocale must be used inside a LocaleProvider");
  }
  return value;
}
