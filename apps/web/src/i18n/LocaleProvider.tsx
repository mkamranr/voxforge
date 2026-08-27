import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { LocaleContext } from "@/i18n/localeContext";
import {
  type Locale,
  applyDocumentLocale,
  directionOf,
  readStoredLocale,
  resolveInitialLocale,
  storeLocale,
} from "@/i18n/locales";

export function LocaleProvider({
  children,
  initialLocale,
}: {
  children: React.ReactNode;
  initialLocale?: Locale;
}): React.JSX.Element {
  const { i18n } = useTranslation();
  const [locale, setLocaleState] = useState<Locale>(
    () => initialLocale ?? resolveInitialLocale(readStoredLocale(), navigator.languages),
  );

  useEffect(() => {
    applyDocumentLocale(locale, document.documentElement);
    void i18n.changeLanguage(locale);
  }, [locale, i18n]);

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    storeLocale(next);
  }, []);

  return (
    <LocaleContext value={{ locale, dir: directionOf(locale), setLocale }}>
      {children}
    </LocaleContext>
  );
}
