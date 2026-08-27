import { useTranslation } from "react-i18next";

import { Badge } from "@/ui/Badge";

import styles from "./EmptyState.module.css";

export interface EmptyStateProps {
  title: string;
  description: string;
  /** Milestone that fills this section, e.g. "M2". */
  milestone: string;
}

/**
 * A section that is planned but not built.
 *
 * Says which milestone fills it, for the same reason the placeholder package
 * READMEs do: an empty screen with no explanation reads as broken, and an
 * empty screen that names its arrival reads as planned.
 */
export function EmptyState({
  title,
  description,
  milestone,
}: EmptyStateProps): React.JSX.Element {
  const { t } = useTranslation();

  return (
    <div className={styles.empty}>
      <h1 className={styles.title}>{title}</h1>
      <p className={styles.description}>{description}</p>
      <Badge tone="neutral">{t("empty.comingIn", { milestone })}</Badge>
    </div>
  );
}
