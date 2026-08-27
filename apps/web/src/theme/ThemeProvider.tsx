import { useCallback, useEffect, useState } from "react";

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

  useEffect(() => {
    applyDocumentTheme(theme, document.documentElement);
  }, [theme]);

  const setTheme = useCallback((next: ThemePreference) => {
    setThemeState(next);
    storeTheme(next);
  }, []);

  return <ThemeContext value={{ theme, setTheme }}>{children}</ThemeContext>;
}
