import { useCallback, useLayoutEffect, useState } from "react";

import {
  type ThemePreference,
  applyDocumentTheme,
  readStoredTheme,
  storeTheme,
} from "@/theme/theme";
import { ThemeContext } from "@/theme/themeContext";

export function ThemeProvider({
  children,
  initialTheme,
}: {
  children: React.ReactNode;
  initialTheme?: ThemePreference;
}): React.JSX.Element {
  const [theme, setThemeState] = useState<ThemePreference>(
    () => initialTheme ?? readStoredTheme(),
  );

  // Before paint, so the first frame is already in the chosen theme: a dark
  // preference never flashes light, and nothing can read the page between.
  useLayoutEffect(() => {
    applyDocumentTheme(theme, document.documentElement);
  }, [theme]);

  const setTheme = useCallback((next: ThemePreference) => {
    setThemeState(next);
    storeTheme(next);
  }, []);

  return <ThemeContext value={{ theme, setTheme }}>{children}</ThemeContext>;
}
