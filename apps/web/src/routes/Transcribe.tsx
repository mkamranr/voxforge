import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  transcriptExportUrl,
  transcriptionApi,
  type Transcript,
} from "@/api/transcription";
import { useDictation } from "@/hooks/useDictation";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Panel } from "@/ui/Panel";

import styles from "./Transcribe.module.css";

/**
 * Dictation and stored transcripts.
 *
 * The dictation panel keeps committed and tentative text visually distinct,
 * because the backend's whole local-agreement design exists so that displayed
 * text stops changing — and rendering both the same way would throw that away.
 */
export function Transcribe(): React.JSX.Element {
  const { t } = useTranslation();
  const [transcripts, setTranscripts] = useState<Transcript[]>([]);
  const dictation = useDictation();

  useEffect(() => {
    // The fetch lives inside the effect and an AbortController guards the
    // setState, matching the Voices route. A `let cancelled` flag would be
    // narrowed to `false` by TypeScript, which cannot see the cleanup closure
    // mutate it, leaving the guard as dead code.
    const controller = new AbortController();

    void (async (): Promise<void> => {
      const result = await transcriptionApi.listTranscripts();
      if (controller.signal.aborted) return;
      if (result.ok) setTranscripts(result.value);
    })();

    return () => {
      controller.abort();
    };
  }, []);

  return (
    <div className={styles.page}>
      <h1>{t("nav.transcribe")}</h1>

      <Panel
        title={t("dictate.title")}
        actions={
          dictation.listening ? (
            /*
             * Always visible while the microphone is open. No rule requires
             * it; an application that can open a microphone from a global
             * shortcut should not be able to do so invisibly (ADR-013).
             */
            <Badge tone="danger" dot>
              {t("dictate.recording")}
            </Badge>
          ) : null
        }
      >
        <div className={styles.dictation}>
          <div className={styles.controls}>
            {dictation.listening || dictation.state === "stopping" ? (
              <Button
                variant="danger"
                loading={dictation.state === "stopping"}
                onClick={dictation.stop}
              >
                {t("dictate.stop")}
              </Button>
            ) : (
              <Button
                variant="primary"
                loading={dictation.state === "starting"}
                onClick={dictation.start}
              >
                {t("dictate.start")}
              </Button>
            )}

            {dictation.recordedSeconds > 0 ? (
              <span className={styles.elapsed}>
                {dictation.recordedSeconds.toFixed(1)}s
              </span>
            ) : null}

            {dictation.committed !== "" ? (
              <Button
                variant="ghost"
                onClick={() => {
                  void navigator.clipboard.writeText(dictation.committed);
                }}
              >
                {t("dictate.copy")}
              </Button>
            ) : null}
          </div>

          {dictation.error === null ? null : (
            <p role="alert" className={styles.error}>
              {dictation.error}
            </p>
          )}

          {/*
            aria-live is polite and the region holds only the settled text.
            Announcing the tentative tail would have a screen reader re-read
            the same half-sentence every second as the model revised it.
          */}
          <p className={styles.transcript}>
            <span aria-live="polite">{dictation.committed}</span>{" "}
            {dictation.tentative === "" ? null : (
              <span className={styles.tentative} aria-hidden="true">
                {dictation.tentative}
              </span>
            )}
          </p>

          {dictation.committed === "" && !dictation.listening ? (
            <p className={styles.hint}>{t("dictate.hint")}</p>
          ) : null}
        </div>
      </Panel>

      <Panel title={t("transcribe.saved")}>
        {transcripts.length === 0 ? (
          <p className={styles.hint}>{t("transcribe.none")}</p>
        ) : (
          <ul className={styles.list}>
            {transcripts.map((transcript) => (
              <li key={transcript.id} className={styles.item}>
                <div className={styles.itemHeader}>
                  <strong>{transcript.source_label}</strong>
                  <span className={styles.meta}>
                    {transcript.language} · {transcript.duration_seconds.toFixed(1)}s
                  </span>
                </div>

                <p className={styles.itemText}>
                  {transcript.cleaned_text ?? transcript.text}
                </p>

                {transcript.suspect_segments.length > 0 ? (
                  /*
                   * Surfaced, never silently removed. Whisper produces fluent
                   * text over non-speech, and dropping those segments would
                   * take real quiet speech with them.
                   */
                  <Badge tone="warning">
                    {t("transcribe.suspect", {
                      count: transcript.suspect_segments.length,
                    })}
                  </Badge>
                ) : null}

                <div className={styles.exports}>
                  {["txt", "srt", "vtt", "json"].map((format) => (
                    <a
                      key={format}
                      href={transcriptExportUrl(transcript.id, format)}
                      download
                      className={styles.exportLink}
                    >
                      {format.toUpperCase()}
                    </a>
                  ))}
                </div>

                <p className={styles.hint}>{t("transcribe.subtitleCaveat")}</p>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
