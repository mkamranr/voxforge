import { useTranslation } from "react-i18next";

import type { CompiledDirection } from "@/api/dubs";

import styles from "../Dub.module.css";

interface Props {
  readonly note: string;
  readonly compiled: CompiledDirection | null;
}

/**
 * A direction note, and what it actually did (ADR-024).
 *
 * The point is honesty about a partial effect. Offline, a tone changes no
 * translation, and nothing before M11 reads `instruct`; a note that only
 * produced those must say so rather than look as if it was obeyed.
 */
export function DirectionSummary({ note, compiled }: Props): React.JSX.Element {
  const { t } = useTranslation();
  const tonePending =
    compiled !== null && compiled.tone !== null && compiled.compiler === "rules";
  const nothingAudible =
    compiled !== null &&
    compiled.rate === null &&
    compiled.length_scale === null &&
    compiled.noise_scale === null &&
    (compiled.tone === null || compiled.compiler === "rules");

  return (
    <div className={styles.direction}>
      <span>
        <span className={styles.directionLabel}>{t("dub.direction")}:</span> {note}
      </span>
      {compiled === null ? null : (
        <>
          {compiled.applied.length > 0 ? (
            <span className={styles.directionDetail}>
              {t("dub.directionApplied", { words: compiled.applied.join(", ") })}
            </span>
          ) : null}
          {compiled.ignored.length > 0 ? (
            <span className={styles.directionDetail}>
              {t("dub.directionIgnored", { words: compiled.ignored.join(", ") })}
            </span>
          ) : null}
          {tonePending ? (
            <span className={styles.directionDetail}>{t("dub.directionToneNeedsEndpoint")}</span>
          ) : null}
          {nothingAudible ? (
            <span className={styles.directionDetail}>{t("dub.directionInstructLater")}</span>
          ) : null}
        </>
      )}
    </div>
  );
}
