import { useRef } from "react";
import { useTranslation } from "react-i18next";

import type { DubSpeaker } from "@/api/dubs";
import type { VoiceProfile } from "@/api/voices";
import { Button } from "@/ui/Button";
import { Select } from "@/ui/Select";

import styles from "../Dub.module.css";
import { timecode } from "./timecode";

interface Props {
  readonly speakers: readonly DubSpeaker[];
  readonly voices: readonly VoiceProfile[];
  readonly onChange: (speaker: string, voiceProfileId: string | null) => void;
  /** Relabel every line of ``speaker`` as ``into``. */
  readonly onMerge: (speaker: string, into: string) => void;
  /** Where a speaker's sample of the original audio is served from. */
  readonly sampleUrl: (speaker: string) => Promise<string>;
}

/** Sentinel for "this speaker uses the dub's own voice". */
const DUB_VOICE = "";
/** Sentinel for "no merge chosen". */
const NO_MERGE = "";

/**
 * The speakers found, a voice for each, and the tools to fix what was found
 * (ADR-025).
 *
 * Each speaker can be heard from the original audio, because "speaker-3"
 * means nothing until you hear who it is. Merging is there because finding
 * one person as two is diarization's commonest mistake. Changing a voice or
 * merging re-dubs only the lines whose voice changes.
 */
export function SpeakersPanel({
  speakers,
  voices,
  onChange,
  onMerge,
  sampleUrl,
}: Props): React.JSX.Element {
  const { t } = useTranslation();
  const sample = useRef<HTMLAudioElement>(null);
  const options = [
    { value: DUB_VOICE, label: t("dub.dubVoice") },
    ...voices.map((voice) => ({ value: voice.id, label: voice.name })),
  ];

  const hear = async (speaker: string): Promise<void> => {
    const element = sample.current;
    if (element === null) return;
    element.src = await sampleUrl(speaker);
    await element.play().catch(() => undefined);
  };

  return (
    <div className={styles.speakers}>
      <span className={styles.columnHead}>{t("dub.speakers")}</span>
      {/* One shared, hidden player: a sample is a few seconds, heard once. */}
      <audio ref={sample} preload="none" className={styles.samplePlayer} />
      {speakers.map((entry) => {
        const others = speakers.filter(
          (other) => other.speaker !== entry.speaker && other.line_count > 0,
        );
        return (
          <div key={entry.speaker} className={styles.speakerRow}>
            <span>
              {entry.speaker} · {t("dub.lineCount", { count: entry.line_count })}
              {entry.speech_seconds ? ` · ${timecode(entry.speech_seconds)}` : null}
            </span>
            <div className={styles.speakerActions}>
              {entry.sample_start_seconds == null ? null : (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={t("dub.hearSpeaker", { speaker: entry.speaker })}
                  onClick={() => void hear(entry.speaker)}
                >
                  {t("dub.hear")}
                </Button>
              )}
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
              {others.length === 0 || entry.line_count === 0 ? null : (
                <Select
                  size="sm"
                  options={[
                    { value: NO_MERGE, label: t("dub.mergeInto") },
                    ...others.map((other) => ({
                      value: other.speaker,
                      label: other.speaker,
                    })),
                  ]}
                  value={NO_MERGE}
                  aria-label={t("dub.mergeSpeaker", { speaker: entry.speaker })}
                  onChange={(event) => {
                    const into = event.target.value;
                    if (into !== NO_MERGE) onMerge(entry.speaker, into);
                  }}
                />
              )}
            </div>
          </div>
        );
      })}
    </div>
  );
}
