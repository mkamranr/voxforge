import { useTranslation } from "react-i18next";

import type { Book } from "@/api/books";
import type { VoiceProfile } from "@/api/voices";
import { Badge } from "@/ui/Badge";
import { Select } from "@/ui/Select";

import styles from "../Narrate.module.css";

/** The select's value for a speaker with no voice yet. */
const UNCAST = "";

interface Props {
  readonly book: Book;
  readonly voices: readonly VoiceProfile[];
  readonly onChange: (speaker: string, voiceProfileId: string | null) => void;
}

/**
 * Who speaks each part: one row per speaker the script names.
 *
 * A speaker without a voice is marked, because a render is refused until
 * every speaker has one, and the refusal is better seen here than after
 * pressing the button.
 */
export function CastTable({ book, voices, onChange }: Props): React.JSX.Element {
  const { t } = useTranslation();
  const options = [
    { value: UNCAST, label: t("narrate.noVoice") },
    ...voices.map((voice) => ({ value: voice.id, label: voice.name })),
  ];
  const missing = new Set(book.missing_cast);

  return (
    <div className={styles.cast}>
      <span className={styles.columnHead}>{t("narrate.cast")}</span>
      {voices.length === 0 ? <p className={styles.muted}>{t("narrate.noVoices")}</p> : null}
      <table className={styles.castTable}>
        <thead>
          <tr>
            <th scope="col">{t("narrate.speaker")}</th>
            <th scope="col">{t("narrate.voice")}</th>
          </tr>
        </thead>
        <tbody>
          {book.speakers.map((speaker) => (
            <tr key={speaker}>
              <th scope="row">
                <span className={styles.speakerName}>
                  {speaker === "narrator" ? t("narrate.narrator") : speaker}
                  {missing.has(speaker) ? (
                    <Badge tone="warning">{t("narrate.needsVoice")}</Badge>
                  ) : null}
                </span>
              </th>
              <td>
                <Select
                  size="sm"
                  options={options}
                  value={book.cast[speaker] ?? UNCAST}
                  aria-label={t("narrate.voiceFor", { speaker })}
                  onChange={(event) => {
                    const value = event.target.value;
                    onChange(speaker, value === UNCAST ? null : value);
                  }}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
