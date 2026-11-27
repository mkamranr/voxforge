import { useTranslation } from "react-i18next";

import type { DubSpeaker } from "@/api/dubs";
import type { VoiceProfile } from "@/api/voices";
import { Select } from "@/ui/Select";

import styles from "../Dub.module.css";

interface Props {
  readonly speakers: readonly DubSpeaker[];
  readonly voices: readonly VoiceProfile[];
  readonly onChange: (speaker: string, voiceProfileId: string | null) => void;
}

/** Sentinel for "this speaker uses the dub's own voice". */
const DUB_VOICE = "";

/**
 * A voice per speaker (ADR-020's M7 amendment).
 *
 * Speakers are labelled by hand until M8 detects them. Changing a voice here
 * re-dubs that speaker's lines and nobody else's.
 */
export function SpeakersPanel({ speakers, voices, onChange }: Props): React.JSX.Element {
  const { t } = useTranslation();
  const options = [
    { value: DUB_VOICE, label: t("dub.dubVoice") },
    ...voices.map((voice) => ({ value: voice.id, label: voice.name })),
  ];

  return (
    <div className={styles.speakers}>
      <span className={styles.columnHead}>{t("dub.speakers")}</span>
      {speakers.map((entry) => (
        <label key={entry.speaker} className={styles.speakerRow}>
          <span>
            {entry.speaker} · {t("dub.lineCount", { count: entry.line_count })}
          </span>
          <Select
            size="sm"
            options={options}
            value={entry.voice_profile_id ?? DUB_VOICE}
            aria-label={t("dub.speakerVoice", { speaker: entry.speaker })}
            onChange={(event) => {
              const value = event.target.value;
              onChange(entry.speaker, value === DUB_VOICE ? null : value);
            }}
          />
        </label>
      ))}
    </div>
  );
}
