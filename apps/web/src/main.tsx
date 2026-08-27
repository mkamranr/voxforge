import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { App } from "@/App";
import { initI18n } from "@/i18n";
import { LocaleProvider } from "@/i18n/LocaleProvider";
import {
  applyDocumentLocale,
  readStoredLocale,
  resolveInitialLocale,
} from "@/i18n/locales";
import { ThemeProvider } from "@/theme/ThemeProvider";
import "@/styles/global.css";

const container = document.getElementById("root");
if (container === null) {
  throw new Error("#root is missing from index.html");
}

// Resolved and applied before the first render rather than in an effect, so the
// document never paints left-to-right and then flips.
const locale = resolveInitialLocale(readStoredLocale(), navigator.languages);
applyDocumentLocale(locale, document.documentElement);
await initI18n(locale);

createRoot(container).render(
  <StrictMode>
    <ThemeProvider>
      <LocaleProvider initialLocale={locale}>
        <App />
      </LocaleProvider>
    </ThemeProvider>
  </StrictMode>,
);
