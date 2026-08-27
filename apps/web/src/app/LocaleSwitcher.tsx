import { useTranslation } from "react-i18next";

import { useLocale } from "@/i18n/localeContext";
import { LOCALES, type Locale, isLocale } from "@/i18n/locales";
import { Field } from "@/ui/Field";
import { Select } from "@/ui/Select";

import { SWITCHABLE_LOCALES } from "./navigation";

export function LocaleSwitcher(): React.JSX.Element {
  const { t } = useTranslation();
  const { locale, setLocale } = useLocale();

  const options = SWITCHABLE_LOCALES.map((code) => ({
    value: code,
    // Native name, not the English one. Someone looking for their language
    // scans for "العربية", not for "Arabic" spelled in a script they may not
    // read -- and they may be switching *away* from a language they cannot use.
    label: LOCALES[code].nativeName,
  }));

  return (
    <Field label={t("locale.label")} labelHidden>
      {(control) => (
        <Select<Locale>
          {...control}
          options={options}
          value={locale}
          size="sm"
          onChange={(event) => {
            if (isLocale(event.target.value)) setLocale(event.target.value);
          }}
        />
      )}
    </Field>
  );
}
