import { useTranslation } from "react-i18next";

import { useTheme } from "@/theme/themeContext";
import type { ThemePreference } from "@/theme/theme";
import { Segmented } from "@/ui/Segmented";

export function ThemeToggle(): React.JSX.Element {
  const { t } = useTranslation();
  const { theme, setTheme } = useTheme();

  const options: readonly { value: ThemePreference; label: string }[] = [
    { value: "system", label: t("theme.system") },
    { value: "light", label: t("theme.light") },
    { value: "dark", label: t("theme.dark") },
  ];

  return (
    <Segmented
      label={t("theme.label")}
      options={options}
      value={theme}
      onChange={setTheme}
      size="sm"
    />
  );
}
