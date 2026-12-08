import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  projectExportUrl,
  projectsApi,
  type ProjectKind,
  type ProjectOpened,
} from "@/api/interop";
import { Button } from "@/ui/Button";
import { Field } from "@/ui/Field";

import styles from "./ProjectFile.module.css";

interface ExportProps {
  readonly kind: ProjectKind;
  readonly id: string;
}

/**
 * Export project: the whole project, or without its rendered audio (ADR-030).
 *
 * The lean file is the one to send: the audio is regenerable on the other
 * side, and it is most of the size. Both are plain downloads.
 */
export function ExportProject({ kind, id }: ExportProps): React.JSX.Element {
  const { t } = useTranslation();
  const download = async (lean: boolean): Promise<void> => {
    window.open(await projectExportUrl(kind, id, lean), "_blank");
  };
  return (
    <>
      <Button variant="secondary" onClick={() => void download(false)}>
        {t("project.export")}
      </Button>
      <Button variant="secondary" onClick={() => void download(true)}>
        {t("project.exportLean")}
      </Button>
    </>
  );
}

interface OpenProps {
  /** Called with what was opened, so the page can list and select it. */
  readonly onOpened: (opened: ProjectOpened) => void;
}

/**
 * Open project: a `.voxproj` from another machine.
 *
 * Says what came with it, voices especially: an imported voice keeps the
 * consent record it was exported with, and is marked imported on its card.
 */
export function OpenProject({ onOpened }: OpenProps): React.JSX.Element {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const open = async (file: File): Promise<void> => {
    setBusy(true);
    setMessage(null);
    setError(null);
    const result = await projectsApi.open(file);
    setBusy(false);
    if (!result.ok) {
      setError(result.message);
      return;
    }
    const opened = result.value;
    setMessage(
      t("project.opened", {
        created: opened.voices_created,
        reused: opened.voices_reused,
        pieces: opened.audio_files,
      }),
    );
    onOpened(opened);
  };

  return (
    <div className={styles.open}>
      <Field label={t("project.open")} description={t("project.openHint")}>
        {(control) => (
          <input
            {...control}
            type="file"
            accept=".voxproj"
            disabled={busy}
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file !== undefined) void open(file);
              event.target.value = "";
            }}
          />
        )}
      </Field>
      <div role="status" aria-live="polite">
        {busy ? <p className={styles.note}>{t("project.opening")}</p> : null}
        {message === null ? null : <p className={styles.note}>{message}</p>}
        {error === null ? null : <p className={styles.error}>{error}</p>}
      </div>
    </div>
  );
}
