import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { previewUrl } from "@/api/dubs";

import styles from "../Dub.module.css";

export interface PreviewHandle {
  /** Play from ``start`` to ``end`` seconds. */
  playRange: (start: number, end: number) => void;
}

interface Props {
  readonly dubId: string;
  /** The track version. A new one makes the player fetch the patched track. */
  readonly version: number;
}

/**
 * The dub's voice track as the last re-dub left it (ADR-023).
 *
 * The voice alone, never the mixed export: an edit becomes hearable as soon
 * as the track is patched, without waiting minutes for a re-encode.
 */
export const PreviewPlayer = forwardRef<PreviewHandle, Props>(function PreviewPlayer(
  { dubId, version },
  ref,
) {
  const { t } = useTranslation();
  const audio = useRef<HTMLAudioElement>(null);
  const stopAt = useRef<number | null>(null);
  const [src, setSrc] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    void previewUrl(dubId, version).then((url) => {
      if (live) setSrc(url);
    });
    return () => {
      live = false;
    };
  }, [dubId, version]);

  useImperativeHandle(ref, () => ({
    playRange(start: number, end: number): void {
      const element = audio.current;
      if (element === null) return;
      stopAt.current = end;
      element.currentTime = start;
      void element.play().catch(() => undefined);
    },
  }));

  return (
    <div className={styles.preview}>
      <span className={styles.columnHead}>{t("dub.preview")}</span>
      {src === null ? null : (
        <audio
          ref={audio}
          src={src}
          controls
          preload="metadata"
          aria-label={t("dub.preview")}
          onTimeUpdate={(event) => {
            const limit = stopAt.current;
            if (limit !== null && event.currentTarget.currentTime >= limit) {
              event.currentTarget.pause();
              stopAt.current = null;
            }
          }}
        />
      )}
    </div>
  );
});
