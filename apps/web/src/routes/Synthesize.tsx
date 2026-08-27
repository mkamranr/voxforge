import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, takeAudioUrl, type Take, type VoiceProfile } from "@/api/voices";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Field } from "@/ui/Field";
import { Panel } from "@/ui/Panel";
import { Select } from "@/ui/Select";

import styles from "./Synthesize.module.css";

/**
 * Type text, pick a voice, hear it back.
 *
 * Takes are non-destructive (spec §3): generating again adds a row rather than
 * replacing one, and the list is the history. A/B comparison is selecting two
 * and switching between their players, which is why each take keeps its own
 * audio element rather than sharing one.
 */
export function Synthesize(): React.JSX.Element {
  const { t } = useTranslation();
  const [profiles, setProfiles] = useState<VoiceProfile[]>([]);
  const [profileId, setProfileId] = useState("");
  const [text, setText] = useState("");
  const [takes, setTakes] = useState<Take[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const refreshTakes = useCallback(async (): Promise<void> => {
    const result = await api.listTakes();
    if (result.ok) setTakes(result.value);
  }, []);

  useEffect(() => {
    void (async (): Promise<void> => {
      const result = await api.listVoices();
      if (result.ok) {
        setProfiles(result.value);
        setProfileId((current) => current || (result.value[0]?.id ?? ""));
      }
      await refreshTakes();
    })();
  }, [refreshTakes]);

  const generate = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    const result = await api.synthesize({ profile_id: profileId, text });
    setBusy(false);

    if (result.ok) await refreshTakes();
    else setError(result.message);
  };

  const toggleStar = async (take: Take): Promise<void> => {
    const result = await api.starTake(take.id, !take.starred);
    if (result.ok) await refreshTakes();
  };

  if (profiles.length === 0) {
    return (
      <div className={styles.page}>
        <h1>{t("nav.synthesize")}</h1>
        <Panel>
          <p>{t("synthesize.needsVoice")}</p>
        </Panel>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <h1>{t("nav.synthesize")}</h1>

      <Panel title={t("synthesize.compose")}>
        <div className={styles.form}>
          <Field label={t("synthesize.voice")}>
            {(control) => (
              <Select
                {...control}
                block
                value={profileId}
                options={profiles.map((profile) => ({
                  value: profile.id,
                  label: profile.name,
                }))}
                onChange={(event) => {
                  setProfileId(event.target.value);
                }}
              />
            )}
          </Field>

          <Field label={t("synthesize.text")} description={t("synthesize.textHint")}>
            {(control) => (
              <textarea
                {...control}
                className={styles.textarea}
                rows={5}
                value={text}
                onChange={(event) => {
                  setText(event.target.value);
                }}
              />
            )}
          </Field>

          <div className={styles.actions}>
            <Button
              variant="primary"
              loading={busy}
              disabled={text.trim() === ""}
              onClick={() => {
                void generate();
              }}
            >
              {t("synthesize.generate")}
            </Button>
            {/*
              Stated in the UI, not only in the manifest. Spec §6.2 makes
              watermarking the default, and a user should know it is happening
              rather than discover it later.
            */}
            <span className={styles.note}>{t("synthesize.watermarkNote")}</span>
          </div>

          {error === null ? null : (
            <p role="alert" className={styles.error}>
              {error}
            </p>
          )}
        </div>
      </Panel>

      <Panel
        title={t("synthesize.takes")}
        actions={<Badge>{t("synthesize.takeCount", { count: takes.length })}</Badge>}
      >
        {takes.length === 0 ? (
          <p className={styles.note}>{t("synthesize.noTakes")}</p>
        ) : (
          <ul className={styles.takes}>
            {takes.map((take) => (
              <li key={take.id} className={styles.take}>
                <div className={styles.takeHeader}>
                  <span className={styles.takeText}>{take.text}</span>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-pressed={take.starred}
                    onClick={() => {
                      void toggleStar(take);
                    }}
                  >
                    {take.starred ? t("synthesize.starred") : t("synthesize.star")}
                  </Button>
                </div>

                <div className={styles.takeMeta}>
                  <span>{take.duration_seconds.toFixed(1)}s</span>
                  {take.watermark_scheme === null ? (
                    <Badge tone="warning">{t("synthesize.unmarked")}</Badge>
                  ) : (
                    <Badge tone="success">{t("synthesize.marked")}</Badge>
                  )}
                </div>

                {/* Native audio element: keyboard controls, and a real timeline. */}
                <audio
                  controls
                  preload="none"
                  src={takeAudioUrl(take.id)}
                  className={styles.player}
                >
                  <track kind="captions" />
                </audio>
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </div>
  );
}
