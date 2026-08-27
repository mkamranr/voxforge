/**
 * i18next setup.
 *
 * See docs/decisions/ADR-007-i18n-react-i18next.md. The short version: plural
 * selection is delegated to Intl.PluralRules, which is what makes Arabic's six
 * categories work without the library guessing.
 */

import i18next from "i18next";
import { initReactI18next } from "react-i18next";

import ar from "@/locales/ar/common.json";
import de from "@/locales/de/common.json";
import en from "@/locales/en/common.json";
import { DEFAULT_LOCALE, type Locale } from "@/i18n/locales";

export const DEFAULT_NS = "common";

export const resources = {
  en: { common: en },
  ar: { common: ar },
  de: { common: de },
} as const;

/**
 * Key typing.
 *
 * This is how the runtime-extraction weakness noted in ADR-007 is partly
 * recovered: a mistyped key is a compile error rather than a string that
 * renders as itself at runtime.
 */
declare module "i18next" {
  interface CustomTypeOptions {
    defaultNS: typeof DEFAULT_NS;
    resources: { common: typeof en };
  }
}

export async function initI18n(locale: Locale = DEFAULT_LOCALE): Promise<void> {
  if (i18next.isInitialized) {
    await i18next.changeLanguage(locale);
    return;
  }

  await i18next
    .use(initReactI18next)
    .init({
      resources,
      lng: locale,
      fallbackLng: DEFAULT_LOCALE,
      defaultNS: DEFAULT_NS,
      ns: [DEFAULT_NS],
      // Values are escaped by React already; escaping twice mangles them.
      interpolation: { escapeValue: false },
      returnNull: false,
    });
}

export { i18next };
