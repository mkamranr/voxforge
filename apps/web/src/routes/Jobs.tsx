import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  api,
  isTerminal,
  streamJob,
  type Job,
  type JobEvent,
  type JobStage,
} from "@/api/jobs";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Panel } from "@/ui/Panel";
import { Progress } from "@/ui/Progress";
import { Table, type TableColumn } from "@/ui/Table";
import { cx } from "@/ui/cx";

import styles from "./Jobs.module.css";

/**
 * The job queue and one job's timeline.
 *
 * The list polls; the selected job streams. That split is deliberate — a list
 * of twenty jobs would be twenty EventSource connections, and the list only
 * needs to know that states changed, not every event behind them.
 */
export function Jobs(): React.JSX.Element {
  const { t } = useTranslation();
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async (): Promise<void> => {
    const result = await api.list();
    if (result.ok) {
      setJobs(result.value);
      setError(null);
    } else {
      setError(result.message);
    }
  }, []);

  useEffect(() => {
    // Inside an async IIFE rather than called directly: the effect body must
    // not setState synchronously, and wrapping puts every update in a promise
    // callback where it belongs.
    void (async (): Promise<void> => {
      await refresh();
    })();

    const timer = setInterval(() => {
      void refresh();
    }, 2000);
    return () => {
      clearInterval(timer);
    };
  }, [refresh]);

  const columns: TableColumn<Job>[] = [
    {
      id: "kind",
      header: t("jobs.kind"),
      rowHeader: true,
      cell: (row) => (
        <button
          type="button"
          className={cx(styles.rowButton, row.id === selected && styles.selected)}
          onClick={() => {
            setSelected(row.id);
          }}
        >
          {row.kind}
        </button>
      ),
    },
    {
      id: "state",
      header: t("jobs.state"),
      // Never colour alone (gap G9): the badge carries the state as text.
      cell: (row) => (
        <Badge tone={toneFor(row.state)}>
          {t(`jobs.states.${row.state}` as "jobs.states.queued")}
        </Badge>
      ),
    },
    {
      id: "progress",
      header: t("jobs.progress"),
      cell: (row) => `${String(Math.round(row.progress * 100))}%`,
    },
  ];

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>{t("nav.jobs")}</h1>
      </header>

      {error === null ? null : (
        <Panel>
          <p role="alert">{error}</p>
        </Panel>
      )}

      <div className={styles.layout}>
        <Panel flush>
          <Table
            caption={t("jobs.caption")}
            columns={columns}
            rows={jobs ?? []}
            getRowId={(row) => row.id}
            emptyState={jobs === null ? t("common.loading") : t("jobs.empty")}
          />
        </Panel>

        {selected === null ? (
          <Panel>
            <p className={styles.empty}>{t("jobs.selectOne")}</p>
          </Panel>
        ) : (
          <JobDetail
            // Keyed, so selecting a different job remounts rather than
            // resetting three pieces of state by hand -- and so a stale
            // event from the previous job's stream cannot land in the new
            // one's timeline.
            key={selected}
            jobId={selected}
            onChanged={() => {
              void refresh();
            }}
          />
        )}
      </div>
    </div>
  );
}

function toneFor(state: Job["state"]): "accent" | "neutral" | "danger" {
  if (state === "failed") return "danger";
  if (state === "running" || state === "cancelling") return "accent";
  return "neutral";
}

function JobDetail({
  jobId,
  onChanged,
}: {
  jobId: string;
  onChanged: () => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const [job, setJob] = useState<Job | null>(null);
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [cancelling, setCancelling] = useState(false);

  /*
   * The highest sequence number seen, in a ref rather than state.
   *
   * The stream subscription must not restart every time an event arrives, and
   * putting the cursor in state and depending on it would do exactly that —
   * reconnecting per event, replaying from the new cursor, and looking like it
   * worked while doing many times the work.
   */
  const cursor = useRef(-1);

  useEffect(() => {
    const controller = new AbortController();

    void (async (): Promise<void> => {
      const result = await api.get(jobId);
      if (!controller.signal.aborted && result.ok) setJob(result.value);
    })();

    const stop = streamJob(
      jobId,
      {
        onEvent: (event) => {
          if (controller.signal.aborted) return;
          cursor.current = Math.max(cursor.current, event.seq);
          setEvents((current) => [...current, event]);
          // Every event means some state changed. Re-read rather than trying
          // to apply the payload: the store already computed the answer, and
          // reconstructing it here would be a second implementation to keep
          // in step.
          void api.get(jobId).then((result) => {
            if (!controller.signal.aborted && result.ok) setJob(result.value);
          });
        },
        onClose: () => {
          if (!controller.signal.aborted) onChanged();
        },
      },
      cursor.current,
    );

    return () => {
      controller.abort();
      stop();
    };
  }, [jobId, onChanged]);

  if (job === null) {
    return (
      <Panel>
        <p>{t("common.loading")}</p>
      </Panel>
    );
  }

  const cancellable = !isTerminal(job.state) && job.state !== "cancelling";

  return (
    <Panel>
      <div className={styles.detail}>
        <div className={styles.detailHeader}>
          <Badge tone={toneFor(job.state)}>
            {t(`jobs.states.${job.state}` as "jobs.states.queued")}
          </Badge>
          {cancellable ? (
            <Button
              loading={cancelling}
              onClick={() => {
                setCancelling(true);
                void api.cancel(job.id).then((result) => {
                  setCancelling(false);
                  if (result.ok) setJob(result.value);
                  onChanged();
                });
              }}
            >
              {t("action.cancel")}
            </Button>
          ) : null}
        </div>

        <Progress value={job.progress} label={t("jobs.overall")} showValue />

        {job.error === null ? null : (
          <p role="alert" className={styles.error}>
            {job.error}
          </p>
        )}

        <ol className={styles.stages}>
          {job.stages.map((stage) => (
            <StageRow key={stage.position} stage={stage} />
          ))}
        </ol>

        <ol className={styles.timeline}>
          {events.map((event) => (
            <li key={event.seq} className={styles.timelineRow}>
              <span className={styles.seq}>{event.seq}</span>
              <span>{event.type}</span>
              <span>{describe(event.payload)}</span>
            </li>
          ))}
        </ol>
      </div>
    </Panel>
  );
}

function StageRow({ stage }: { stage: JobStage }): React.JSX.Element {
  return (
    <li className={styles.stage}>
      <div className={styles.stageHead}>
        <span className={styles.stageName}>{stage.name}</span>
        <span className={styles.counter}>
          {stage.items_total === null
            ? stage.state
            : `${String(stage.items_done)} / ${String(stage.items_total)}`}
        </span>
      </div>
      <Progress value={stage.fraction} label={stage.name} size="sm" />
      {stage.error === null ? null : (
        <p className={styles.error}>{stage.error}</p>
      )}
    </li>
  );
}

/** The readable half of an event payload. */
function describe(payload: Record<string, unknown>): string {
  for (const key of ["error", "message", "reason", "name"]) {
    const value = payload[key];
    if (typeof value === "string" && value !== "") return value;
  }
  return "";
}
