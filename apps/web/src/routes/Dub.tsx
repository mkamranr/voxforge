import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  dubsApi,
  subtitlesUrl,
  type Dub as DubProject,
  type DubSegment,
  type DubSummary,
} from "@/api/dubs";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Panel } from "@/ui/Panel";
import { cx } from "@/ui/cx";

import styles from "./Dub.module.css";
import { SegmentRow } from "./dub/SegmentRow";

/**
 * Dubbing projects and the three-column review.
 *
 * The two notices above the table are requirements rather than decoration.
 * ADR-020 accepted two real limitations for M6 -- one voice for every speaker,
 * and separation off by default -- on the condition that the interface says so
 * *before* a render rather than leaving them to be discovered in the output.
 */
export function Dub(): React.JSX.Element {
  const { t } = useTranslation();
  const [dubs, setDubs] = useState<DubSummary[]>([]);
  const [selected, setSelected] = useState<DubProject | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const result = await dubsApi.list();
      if (controller.signal.aborted) return;
      if (result.ok) setDubs(result.value);
    })();
    return () => {
      controller.abort();
    };
  }, []);

  useEffect(() => {
    if (selectedId === null) return;
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const result = await dubsApi.get(selectedId);
      if (controller.signal.aborted) return;
      if (result.ok) setSelected(result.value);
    })();
    return () => {
      controller.abort();
    };
  }, [selectedId]);

  const onSegmentSaved = useCallback((updated: DubSegment): void => {
    setSelected((current) =>
      current === null
        ? current
        : {
            ...current,
            segments: current.segments.map((segment) =>
              segment.index === updated.index ? updated : segment,
            ),
          },
    );
  }, []);

  const openSubtitles = useCallback(
    async (format: "srt" | "vtt", dual: boolean): Promise<void> => {
      if (selectedId === null) return;
      window.open(await subtitlesUrl(selectedId, format, dual), "_blank");
    },
    [selectedId],
  );

  return (
    <div className={styles.page}>
      <h1>{t("dub.title")}</h1>

      <div className={styles.layout}>
        <Panel title={t("dub.title")}>
          {dubs.length === 0 ? (
            <p className={styles.muted}>{t("dub.empty")}</p>
          ) : (
            <div className={styles.list}>
              {dubs.map((dub) => (
                <button
                  key={dub.id}
                  type="button"
                  className={cx(
                    styles.listItem,
                    dub.id === selectedId && styles.listItemSelected,
                  )}
                  aria-current={dub.id === selectedId}
                  onClick={() => {
                    setSelectedId(dub.id);
                  }}
                >
                  <span className={styles.listLabel}>{dub.source_label}</span>
                  <span className={styles.listMeta}>
                    {dub.source_language ?? "?"} → {dub.target_language} ·{" "}
                    {dub.segment_count} {t("dub.segments").toLowerCase()}
                  </span>
                </button>
              ))}
            </div>
          )}
        </Panel>

        {selected === null ? (
          <Panel title={t("dub.segments")}>
            <p className={styles.muted}>{t("dub.selectOne")}</p>
          </Panel>
        ) : (
          <Panel
            title={selected.source_label}
            actions={
              <div className={styles.exports}>
                <Button
                  variant="secondary"
                  onClick={() => void openSubtitles("srt", false)}
                >
                  {t("dub.exportSrt")}
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => void openSubtitles("vtt", false)}
                >
                  {t("dub.exportVtt")}
                </Button>
                <Button
                  variant="secondary"
                  onClick={() => void openSubtitles("srt", true)}
                >
                  {t("dub.exportDual")}
                </Button>
              </div>
            }
          >
            <div className={styles.review}>
              {/*
                Stated before the render, not after. ADR-020 accepted both of
                these limitations on exactly that condition.
              */}
              <div className={styles.notices}>
                <Badge tone="warning">{t("dub.singleSpeakerNotice")}</Badge>
                {selected.separate ? null : (
                  <Badge tone="warning">{t("dub.separationOff")}</Badge>
                )}
              </div>

              {selected.segments.length === 0 ? (
                <p className={styles.muted}>{t("dub.noTranslation")}</p>
              ) : (
                <>
                  <div className={styles.columns}>
                    <span className={styles.columnHead}>{t("dub.source")}</span>
                    <span className={styles.columnHead}>{t("dub.literal")}</span>
                    <span className={styles.columnHead}>{t("dub.adapted")}</span>
                  </div>
                  {selected.segments.map((segment) => (
                    <SegmentRow
                      key={segment.index}
                      dubId={selected.id}
                      segment={segment}
                      onSaved={onSegmentSaved}
                    />
                  ))}
                </>
              )}
            </div>
          </Panel>
        )}
      </div>
    </div>
  );
}
