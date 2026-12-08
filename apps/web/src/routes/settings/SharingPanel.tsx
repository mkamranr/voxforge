import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { sharingApi, type SharingState } from "@/api/interop";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Panel } from "@/ui/Panel";

import styles from "../Settings.module.css";

/**
 * Sharing: the share PIN (ADR-029).
 *
 * The PIN is shown once, when it is made, and never fetched again: the
 * backend keeps it in memory and has no route that reads it back. What it
 * reaches is said beside it -- speaking, listening and reading, not models,
 * voices or settings -- because a PIN handed to someone is a decision about
 * what they can do.
 */
export function SharingPanel(): React.JSX.Element {
  const { t } = useTranslation();
  const [state, setState] = useState<SharingState | null>(null);
  const [pin, setPin] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Bumped after a change, to read the state again.
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const result = await sharingApi.get();
      if (controller.signal.aborted) return;
      if (result.ok) setState(result.value);
      else setError(result.message);
    })();
    return () => {
      controller.abort();
    };
  }, [version]);

  const enable = async (): Promise<void> => {
    setError(null);
    setCopied(false);
    const result = await sharingApi.enable();
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setPin(result.value.pin);
    setVersion((current) => current + 1);
  };

  const disable = async (): Promise<void> => {
    setError(null);
    const result = await sharingApi.disable();
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setPin(null);
    setVersion((current) => current + 1);
  };

  const copy = async (): Promise<void> => {
    if (pin === null) return;
    try {
      await navigator.clipboard.writeText(pin);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <Panel
      title={t("sharing.title")}
      actions={
        state === null ? null : (
          <Badge tone={state.exposed ? "warning" : "neutral"}>
            {state.exposed ? t("sharing.exposed") : t("sharing.loopback")}
          </Badge>
        )
      }
    >
      <div className={styles.stack}>
        <p className={styles.note}>
          {state?.exposed ? t("sharing.exposedNote") : t("sharing.loopbackNote")}
        </p>
        <p className={styles.note}>{t("sharing.reach")}</p>

        {pin === null ? null : (
          <div className={styles.pin}>
            <span className={styles.pinLabel}>{t("sharing.pin")}</span>
            <code className={styles.pinValue} data-testid="share-pin">
              {pin}
            </code>
            <Button size="sm" onClick={() => void copy()}>
              {t("sharing.copy")}
            </Button>
            <p className={styles.note}>{t("sharing.shownOnce")}</p>
          </div>
        )}

        <div className={styles.row}>
          {state?.enabled ? (
            <>
              <Button onClick={() => void enable()}>{t("sharing.newPin")}</Button>
              <Button variant="danger" onClick={() => void disable()}>
                {t("sharing.turnOff")}
              </Button>
            </>
          ) : (
            <Button variant="primary" onClick={() => void enable()}>
              {t("sharing.turnOn")}
            </Button>
          )}
        </div>

        <div role="status" aria-live="polite">
          {copied ? <p className={styles.note}>{t("sharing.copied")}</p> : null}
          {error === null ? null : <p className={styles.error}>{error}</p>}
        </div>
      </div>
    </Panel>
  );
}
