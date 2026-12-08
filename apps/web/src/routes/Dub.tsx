import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  dubsApi,
  outputUrl,
  speakerSampleUrl,
  subtitlesUrl,
  type Dub as DubProject,
  type DubSegment,
  type DubSummary,
} from "@/api/dubs";
import { api as voicesApi, type VoiceProfile } from "@/api/voices";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Panel } from "@/ui/Panel";
import { cx } from "@/ui/cx";

import styles from "./Dub.module.css";
import { PreviewPlayer, type PreviewHandle } from "./dub/PreviewPlayer";
import { SegmentRow } from "./dub/SegmentRow";
import { SpeakersPanel } from "./dub/SpeakersPanel";
import { speakerNotice } from "./dub/speakerNotice";
import { ExportProject, OpenProject } from "./projects/ProjectFile";

/** How often a project is re-read while a re-dub is applying an edit. */
const POLL_MS = 1000;

/**
 * Dubbing projects and the three-column review.
 *
 * The two notices above the table are requirements rather than decoration.
 * ADR-020 accepted two real limitations -- speakers not detected (until M8),
 * and separation off by default -- on the condition that the interface says so
 * *before* a render rather than leaving them to be discovered in the output.
 *
 * Since M7 a saved edit is re-dubbed in the background (ADR-023). The line
 * shows as re-dubbing until the track version moves, then the preview
 * fetches the patched track.
 */
export function Dub(): React.JSX.Element {
  const { t } = useTranslation();
  const [dubs, setDubs] = useState<DubSummary[]>([]);
  const [selected, setSelected] = useState<DubProject | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [pending, setPending] = useState<ReadonlySet<number>>(new Set());
  const [voices, setVoices] = useState<VoiceProfile[]>([]);
  const player = useRef<PreviewHandle>(null);
  const version = selected?.track_version ?? 0;
  const versionSeen = useRef(version);
  useEffect(() => {
    versionSeen.current = version;
  }, [version]);

  useEffect(() => {
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const [result, listed] = await Promise.all([dubsApi.list(), voicesApi.listVoices()]);
      if (controller.signal.aborted) return;
      if (result.ok) setDubs(result.value);
      if (listed.ok) setVoices(listed.value);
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
      setPending(new Set());
    })();
    return () => {
      controller.abort();
    };
  }, [selectedId]);

  // While an edit waits for its re-dub, re-read the project. A new track
  // version means the re-dub landed: every waiting line is now on the track.
  const waiting = pending.size > 0 || selected?.redub_pending === true;
  useEffect(() => {
    if (selectedId === null || !waiting) return;
    const timer = window.setInterval(() => {
      void (async (): Promise<void> => {
        const result = await dubsApi.get(selectedId);
        if (!result.ok) return;
        if ((result.value.track_version ?? 0) > versionSeen.current) {
          setPending(new Set());
        }
        setSelected(result.value);
      })();
    }, POLL_MS);
    return () => {
      window.clearInterval(timer);
    };
  }, [selectedId, waiting]);

  const onSegmentSaved = useCallback((updated: DubSegment): void => {
    if (updated.redub_job_id) {
      setPending((current) => new Set([...current, updated.index]));
    }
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

  const onSpeakerVoice = useCallback(
    async (speaker: string, voiceProfileId: string | null): Promise<void> => {
      if (selected === null) return;
      const result = await dubsApi.setSpeakerVoice(selected.id, speaker, voiceProfileId);
      if (!result.ok) return;
      const refreshed = await dubsApi.get(selected.id);
      if (refreshed.ok) setSelected(refreshed.value);
      if (result.value.redub_job_id) {
        const lines = selected.segments.filter((s) => s.speaker === speaker);
        setPending((current) => new Set([...current, ...lines.map((s) => s.index)]));
      }
    },
    [selected],
  );

  const onMerge = useCallback(
    async (speaker: string, into: string): Promise<void> => {
      if (selected === null) return;
      const result = await dubsApi.mergeSpeaker(selected.id, speaker, into);
      if (!result.ok) return;
      const moved = selected.segments.filter((s) => s.speaker === speaker);
      const refreshed = await dubsApi.get(selected.id);
      if (refreshed.ok) setSelected(refreshed.value);
      if (result.value.redub_job_id) {
        setPending((current) => new Set([...current, ...moved.map((s) => s.index)]));
      }
    },
    [selected],
  );

  const onPlay = useCallback((segment: DubSegment): void => {
    player.current?.playRange(segment.start_seconds, segment.end_seconds + 1);
  }, []);

  const openOutput = useCallback(async (): Promise<void> => {
    if (selectedId === null) return;
    window.open(await outputUrl(selectedId), "_blank");
  }, [selectedId]);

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
          <OpenProject
            onOpened={(opened) => {
              void dubsApi.list().then((result) => {
                if (result.ok) setDubs(result.value);
              });
              if (opened.kind === "dub") setSelectedId(opened.id);
            }}
          />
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
                {selected.output_path ? (
                  <Button variant="secondary" onClick={() => void openOutput()}>
                    {t("dub.download")}
                  </Button>
                ) : null}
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
                <ExportProject kind="dub" id={selected.id} />
              </div>
            }
          >
            <div className={styles.review}>
              {/*
                Stated before anyone listens. ADR-020 accepted separation off
                by default on that condition, and ADR-025 asks the editor to
                check the speakers it found.
              */}
              <div className={styles.notices}>
                <Badge tone={speakerNotice(selected).tone}>
                  {t(speakerNotice(selected).key, { count: selected.speakers_found ?? 0 })}
                </Badge>
                {selected.separate ? null : (
                  <Badge tone="warning">{t("dub.separationOff")}</Badge>
                )}
                {selected.export_stale ? (
                  <Badge tone="neutral">{t("dub.exportStale")}</Badge>
                ) : null}
              </div>

              {version > 0 ? (
                <PreviewPlayer ref={player} dubId={selected.id} version={version} />
              ) : null}

              {(selected.speakers ?? []).length > 0 && selected.voice_profile_id ? (
                <SpeakersPanel
                  speakers={selected.speakers ?? []}
                  voices={voices}
                  onChange={(speaker, voice) => void onSpeakerVoice(speaker, voice)}
                  onMerge={(speaker, into) => void onMerge(speaker, into)}
                  sampleUrl={(speaker) => speakerSampleUrl(selected.id, speaker)}
                />
              ) : null}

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
                      pending={pending.has(segment.index)}
                      playable={version > 0}
                      onSaved={onSegmentSaved}
                      onPlay={onPlay}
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
