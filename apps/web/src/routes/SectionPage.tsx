import { useTranslation } from "react-i18next";

import { EmptyState } from "@/app/EmptyState";
import type { Section } from "@/app/navigation";

/**
 * A section that has not been built yet.
 *
 * One component for all six, driven by the section table, so a new section
 * cannot accidentally ship without an empty state.
 */
export function SectionPage({ section }: { section: Section }): React.JSX.Element {
  const { t } = useTranslation();

  return (
    <EmptyState
      title={t(`nav.${section.labelKey}` as "nav.voices")}
      description={t(`empty.${section.descriptionKey}` as "empty.voices")}
      milestone={section.milestone}
    />
  );
}
