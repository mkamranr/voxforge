import { useState } from "react";
import { useTranslation } from "react-i18next";

import { dubsApi, type DubSegment, type SegmentEdit } from "@/api/dubs";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Input } from "@/ui/Input";

import styles from "../Dub.module.css";

import { DirectionSummary } from "./DirectionSummary";
import { timecode } from "./timecode";

interface Props {
  readonly dubId: string;
  readonly segment: DubSegment;
  /** Saved, and waiting for the re-dub that applies it (ADR-023). */
  readonly pending: boolean;
  /** Whether there is a voice track to play this line from. */
  readonly playable: boolean;
  readonly onSaved: (segment: DubSegment) => void;
  readonly onPlay: (segment: DubSegment) => void;
}

interface Draft {
  readonly text: string;
  readonly direction: string;
  readonly speaker: string;
}

/** Only what changed is sent, so a direction edit does not mark the text edited. */
function changes(segment: DubSegment, draft: Draft): SegmentEdit {
  const current = segment.adapted_text ?? segment.text;
  return {
    ...(draft.text.trim() !== "" && draft.text !== current ? { adapted_text: draft.text } : {}),
    ...(draft.direction.trim() !== (segment.direction ?? "")
      ? { direction: draft.direction.trim() }
      : {}),
    ...(draft.speaker.trim() !== "" && draft.speaker.trim() !== segment.speaker
      ? { speaker: draft.speaker.trim() }
      : {}),
  };
}

/**
 * One line of a dub, across all three columns.
 *
 * The critique column distinguishes *unavailable* from *empty*, which ADR-019
 * requires: an empty critique claims the model had nothing to say, while an
 * absent one says the pass never ran. Conflating them would misrepresent the
 * output of a machine the user may not have configured.
 */
export function SegmentRow({
  dubId,
  segment,
  pending,
  playable,
  onSaved,
  onPlay,
}: Props): React.JSX.Element {
  const { t } = useTranslation();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [saving, setSaving] = useState(false);

  const edit = draft === null ? {} : changes(segment, draft);
  const dirty = Object.keys(edit).length > 0;

  const save = async (): Promise<void> => {
    if (!dirty) return;
    setSaving(true);
    const result = await dubsApi.editSegment(dubId, segment.index, edit);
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
        <span className={styles.speaker}>{segment.speaker}</span>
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
            {segment.direction ? (
              <DirectionSummary
                note={segment.direction}
                compiled={segment.direction_compiled ?? null}
              />
            ) : null}
            <div className={styles.rowActions}>
              {segment.edited ? <Badge tone="neutral">{t("dub.edited")}</Badge> : null}
              {pending ? (
                <span aria-live="polite">
                  <Badge tone="accent" dot>
                    {t("dub.redubbing")}
                  </Badge>
                </span>
              ) : null}
              {playable ? (
                <Button
                  variant="ghost"
                  onClick={() => {
                    onPlay(segment);
                  }}
                >
                  {t("dub.play")}
                </Button>
              ) : null}
              <Button
                variant="ghost"
                onClick={() => {
                  setDraft({
                    text: segment.adapted_text ?? segment.text,
                    direction: segment.direction ?? "",
                    speaker: segment.speaker,
                  });
                }}
              >
                {t("dub.editSegment")}
              </Button>
            </div>
          </>
        ) : (
          <div className={styles.editor}>
            <Input
              value={draft.text}
              aria-label={t("dub.adapted")}
              onChange={(event) => {
                setDraft({ ...draft, text: event.target.value });
              }}
            />
            <Input
              value={draft.direction}
              aria-label={t("dub.direction")}
              placeholder={t("dub.directionPlaceholder")}
              onChange={(event) => {
                setDraft({ ...draft, direction: event.target.value });
              }}
            />
            <Input
              value={draft.speaker}
              aria-label={t("dub.speaker")}
              onChange={(event) => {
                setDraft({ ...draft, speaker: event.target.value });
              }}
            />
            <div className={styles.rowActions}>
              <Button
                onClick={() => {
                  void save();
                }}
                loading={saving}
                disabled={!dirty}
              >
                {t("dub.saveSegment")}
              </Button>
              <Button
                variant="ghost"
                onClick={() => {
                  setDraft(null);
                }}
              >
                {t("action.cancel")}
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
