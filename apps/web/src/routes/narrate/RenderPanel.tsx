import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import { booksApi, exportUrl, type Book, type ChapterMark } from "@/api/books";
import { api as jobsApi, isTerminal, type Job } from "@/api/jobs";
import { Button } from "@/ui/Button";
import { Progress } from "@/ui/Progress";

import styles from "../Narrate.module.css";

/** How often a running render is re-read. */
const POLL_MS = 1000;

interface Props {
  readonly book: Book;
  /** Called when a render finishes, so the book is read again. */
  readonly onFinished: () => void;
}

interface Exported {
  readonly stamp: string;
  readonly url: string;
  readonly marks: readonly ChapterMark[];
}

function clock(seconds: number): string {
  const whole = Math.floor(seconds);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  const mm = String(m).padStart(2, "0");
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${String(h)}:${mm}:${ss}` : `${mm}:${ss}`;
}

/**
 * Render, follow the render stage by stage, and listen.
 *
 * The player plays the exported ``.m4b`` itself, and each chapter button
 * seeks to where that chapter starts in it: the marks come from the export's
 * manifest, so they match the file even after the script has changed.
 */
export function RenderPanel({ book, onFinished }: Props): React.JSX.Element {
  const { t } = useTranslation();
  const audio = useRef<HTMLAudioElement>(null);
  const [fetchedJob, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [queuing, setQueuing] = useState(false);
  const [exported, setExported] = useState<Exported | null>(null);
  const jobId = book.last_job_id;
  // Derived rather than reset in an effect: what was fetched for another
  // job or another export is simply not shown.
  const job = fetchedJob !== null && fetchedJob.id === jobId ? fetchedJob : null;
  const stamp = `${book.id}:${book.updated_at}`;
  const current = book.export_ready && exported?.stamp === stamp ? exported : null;
  const src = current?.url ?? null;
  const marks = current?.marks ?? [];
  const running = job !== null && !isTerminal(job.state);
  const finished = useRef(onFinished);
  useEffect(() => {
    finished.current = onFinished;
  }, [onFinished]);

  useEffect(() => {
    if (jobId === null) return;
    const controller = new AbortController();
    let timer: number | undefined;
    const read = async (): Promise<void> => {
      const result = await jobsApi.get(jobId);
      if (controller.signal.aborted || !result.ok) return;
      setJob(result.value);
      if (isTerminal(result.value.state)) {
        finished.current();
        return;
      }
      timer = window.setTimeout(() => void read(), POLL_MS);
    };
    void read();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [jobId]);

  useEffect(() => {
    if (!book.export_ready) return;
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const [url, listed] = await Promise.all([
        exportUrl(book.id, book.updated_at),
        booksApi.chapters(book.id),
      ]);
      if (controller.signal.aborted) return;
      setExported({ stamp, url, marks: listed.ok ? listed.value : [] });
    })();
    return () => {
      controller.abort();
    };
  }, [book.id, book.export_ready, book.updated_at, stamp]);

  const start = async (): Promise<void> => {
    setQueuing(true);
    const result = await booksApi.render(book.id);
    setQueuing(false);
    if (!result.ok) {
      setError(result.message);
      return;
    }
    setError(null);
    finished.current();
  };

  const seek = (seconds: number): void => {
    const element = audio.current;
    if (element === null) return;
    element.currentTime = seconds;
    void element.play().catch(() => undefined);
  };

  return (
    <div className={styles.render}>
      <span className={styles.columnHead}>{t("narrate.render")}</span>
      <div className={styles.row}>
        <Button
          disabled={book.missing_cast.length > 0 || running}
          loading={queuing}
          onClick={() => void start()}
        >
          {book.export_ready ? t("narrate.renderAgain") : t("narrate.renderBook")}
        </Button>
        {book.export_ready && src !== null ? (
          <a className={styles.link} href={src} download>
            {t("narrate.download")}
          </a>
        ) : null}
      </div>
      {book.missing_cast.length > 0 ? (
        <p className={styles.muted}>
          {t("narrate.castFirst", { speakers: book.missing_cast.join(", ") })}
        </p>
      ) : null}
      {book.watermark ? null : <p className={styles.muted}>{t("narrate.noWatermark")}</p>}

      <div role="status" aria-live="polite">
        {error === null ? null : <p className={styles.error}>{error}</p>}
        {job !== null && job.state === "failed" ? (
          <p className={styles.error}>{t("narrate.failed", { error: job.error ?? "" })}</p>
        ) : null}
        {running ? <p>{t("narrate.rendering")}</p> : null}
      </div>

      {running ? (
        <ul className={styles.stages}>
          {job.stages.map((stage) => (
            <li key={stage.name}>
              <Progress
                value={stage.fraction}
                showValue
                size="sm"
                label={t(`narrate.stage.${stage.name}`, { defaultValue: stage.name })}
              />
              <span className={styles.listMeta}>
                {t(`narrate.stage.${stage.name}`, { defaultValue: stage.name })}
                {stage.items_total === null
                  ? null
                  : ` · ${String(stage.items_done)}/${String(stage.items_total)}`}
              </span>
            </li>
          ))}
        </ul>
      ) : null}

      {src === null ? null : (
        <>
          <audio
            ref={audio}
            src={src}
            controls
            preload="metadata"
            aria-label={t("narrate.player", { title: book.title })}
          />
          {marks.length > 1 ? (
            <ol className={styles.marks} aria-label={t("narrate.chapterMarks")}>
              {marks.map((mark, index) => (
                <li key={`${String(index)}-${mark.title}`}>
                  <Button
                    size="sm"
                    variant="ghost"
                    aria-label={t("narrate.playChapter", { title: mark.title })}
                    onClick={() => {
                      seek(mark.start_seconds);
                    }}
                  >
                    <span className={styles.markTime}>{clock(mark.start_seconds)}</span>{" "}
                    {mark.title}
                  </Button>
                </li>
              ))}
            </ol>
          ) : null}
        </>
      )}
    </div>
  );
}
