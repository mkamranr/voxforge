import { useState } from "react";
import { useTranslation } from "react-i18next";

import { dubsApi, type DubSegment } from "@/api/dubs";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Input } from "@/ui/Input";

import styles from "../Dub.module.css";

import { timecode } from "./timecode";

interface Props {
  readonly dubId: string;
  readonly segment: DubSegment;
  readonly onSaved: (segment: DubSegment) => void;
}

/**
 * One line of a dub, across all three columns.
 *
 * The critique column distinguishes *unavailable* from *empty*, which ADR-018
 * requires: an empty critique claims the model had nothing to say, while an
 * absent one says the pass never ran. Conflating them would misrepresent the
 * output of a machine the user may not have configured.
 */
export function SegmentRow({ dubId, segment, onSaved }: Props): React.JSX.Element {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const save = async (): Promise<void> => {
    if (draft === null || draft.trim() === "") return;
    setSaving(true);
    const result = await dubsApi.editSegment(dubId, segment.index, draft);
    setSaving(false);
    if (result.ok) {
      onSaved(result.value);
      setDraft(null);
    }
  };

  return (
    <div className={styles.segment}>
      <div className={styles.cell}>
        <span className={styles.timing}>
          {timecode(segment.start_seconds)} – {timecode(segment.end_seconds)}
        </span>
        <span className={styles.text}>{segment.source_text}</span>
        {segment.violations.length === 0 ? null : (
          <div className={styles.violations}>
            {segment.violations.map((violation) => (
              <Badge key={violation.code} tone="warning">
                {violation.detail}
              </Badge>
            ))}
          </div>
        )}
      </div>

      <div className={styles.cell}>
        {segment.literal_text === null ? (
          <span className={styles.muted}>{t("dub.noTranslation")}</span>
        ) : (
          <span className={styles.text}>{segment.literal_text}</span>
        )}
      </div>

      <div className={styles.cell}>
        {segment.critique === null ? (
          <span className={styles.critique}>{t("dub.critiqueUnavailable")}</span>
        ) : (
          <span className={styles.critique}>{segment.critique}</span>
        )}

        {draft === null ? (
          <>
            {segment.adapted_text === null ? (
              <span className={styles.muted}>{t("dub.noTranslation")}</span>
            ) : (
              <span className={styles.text}>{segment.adapted_text}</span>
            )}
            <div>
              {segment.edited ? <Badge tone="neutral">{t("dub.edited")}</Badge> : null}
              <Button
                variant="ghost"
                onClick={() => {
                  setDraft(segment.adapted_text ?? segment.text);
                }}
              >
                {t("dub.editSegment")}
              </Button>
            </div>
          </>
        ) : (
          <div className={styles.editor}>
            <Input
              value={draft}
              aria-label={t("dub.adapted")}
              onChange={(event) => {
                setDraft(event.target.value);
              }}
            />
            <Button
              onClick={() => {
                void save();
              }}
              loading={saving}
              disabled={draft.trim() === ""}
            >
              {t("dub.saveSegment")}
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
