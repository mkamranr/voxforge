import { useTranslation } from "react-i18next";

import { useDictation } from "@/hooks/useDictation";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";

import styles from "./DictationOverlay.module.css";

/**
 * The always-on-top dictation panel.
 *
 * Rendered in its own Tauri window, opened by a global shortcut. Deliberately
 * spare: it sits over whatever the user is actually working in, so everything
 * on it has to earn its space.
 *
 * ADR-013: text goes to the clipboard. Nothing here injects keystrokes into
 * another application, and no Accessibility permission is requested.
 */
export function DictationOverlay(): React.JSX.Element {
  const { t } = useTranslation();
  const dictation = useDictation();

  const copy = (): void => {
    void navigator.clipboard.writeText(dictation.committed);
  };

  return (
    <div className={styles.overlay}>
      <header className={styles.header}>
        <span className={styles.title}>{t("dictate.title")}</span>
        {dictation.listening ? (
          /*
           * Always visible while the microphone is open (ADR-013). The window
           * can be summoned by a hotkey from anywhere, so it must never be
           * ambiguous whether it is listening.
           */
          <Badge tone="danger" dot>
            {t("dictate.recording")}
          </Badge>
        ) : null}
      </header>

      <div className={styles.body}>
        {dictation.error === null ? null : (
          <p role="alert" className={styles.error}>
            {dictation.error}
          </p>
        )}

        <p className={styles.transcript}>
          <span aria-live="polite">{dictation.committed}</span>{" "}
          {dictation.tentative === "" ? null : (
            <span className={styles.tentative} aria-hidden="true">
              {dictation.tentative}
            </span>
          )}
        </p>
      </div>

      <footer className={styles.footer}>
        {dictation.listening || dictation.state === "stopping" ? (
          <Button
            size="sm"
            variant="danger"
            loading={dictation.state === "stopping"}
            onClick={dictation.stop}
          >
            {t("dictate.stop")}
          </Button>
        ) : (
          <Button
            size="sm"
            variant="primary"
            loading={dictation.state === "starting"}
            onClick={dictation.start}
          >
            {t("dictate.start")}
          </Button>
        )}

        <Button
          size="sm"
          variant="secondary"
          disabled={dictation.committed === ""}
          onClick={copy}
        >
          {t("dictate.copy")}
        </Button>

        {dictation.recordedSeconds > 0 ? (
          <span className={styles.elapsed}>
            {dictation.recordedSeconds.toFixed(1)}s
          </span>
        ) : null}
      </footer>
    </div>
  );
}
