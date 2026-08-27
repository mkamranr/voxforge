/**
 * Client for the job queue, including the event stream.
 *
 * Same posture as the other clients: nothing throws. The stream is the one
 * addition — it is a long-lived subscription rather than a request, so it
 * returns an unsubscribe function instead of a result.
 */

import { call, type ApiResult } from "@/api/http";
import { backendOrigin } from "@/api/base";

export const JOB_STATES = [
  "queued",
  "running",
  "cancelling",
  "succeeded",
  "failed",
  "cancelled",
] as const;

export type JobState = (typeof JOB_STATES)[number];

/** States after which nothing further will happen. */
export const TERMINAL_STATES: readonly JobState[] = [
  "succeeded",
  "failed",
  "cancelled",
];

export function isTerminal(state: JobState): boolean {
  return TERMINAL_STATES.includes(state);
}

export interface JobStage {
  readonly position: number;
  readonly name: string;
  readonly state: string;
  readonly items_total: number | null;
  readonly items_done: number;
  readonly fraction: number;
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly error: string | null;
}

export interface Job {
  readonly id: string;
  readonly kind: string;
  readonly state: JobState;
  readonly progress: number;
  readonly attempts: number;
  readonly error: string | null;
  readonly result: Record<string, unknown> | null;
  readonly created_at: string;
  readonly started_at: string | null;
  readonly finished_at: string | null;
  readonly stages: readonly JobStage[];
}

export interface JobEvent {
  readonly seq: number;
  readonly type: string;
  readonly payload: Record<string, unknown>;
}

export const api = {
  list: (state?: JobState): Promise<ApiResult<Job[]>> =>
    call<Job[]>(`/v1/jobs${state === undefined ? "" : `?state=${state}`}`),

  get: (id: string): Promise<ApiResult<Job>> => call<Job>(`/v1/jobs/${id}`),

  cancel: (id: string): Promise<ApiResult<Job>> =>
    call<Job>(`/v1/jobs/${id}/cancel`, { method: "POST" }),
};

export interface StreamHandlers {
  onEvent: (event: JobEvent) => void;
  /** Called when the stream ends because the job reached a terminal state. */
  onClose?: () => void;
}

/**
 * Subscribe to a job's events, resuming from `afterSeq`.
 *
 * `EventSource` rather than a polling loop, so the browser handles
 * reconnection and sends `Last-Event-ID` for us — which is the whole reason
 * the server puts the durable sequence number in the SSE `id:` field.
 *
 * Returns an unsubscribe function. Calling it is not optional: an EventSource
 * left open keeps reconnecting forever, and a component that unmounts without
 * closing one leaks a connection per visit.
 */
export function streamJob(
  id: string,
  handlers: StreamHandlers,
  afterSeq = -1,
): () => void {
  let source: EventSource | null = null;
  // An AbortController rather than a boolean: TypeScript narrows a
  // `let closed = false` to the literal `false`, because it cannot see the
  // cleanup closure mutating it, and the guard below then reads as dead code.
  // The same reason Voices.tsx uses one.
  const controller = new AbortController();

  void (async () => {
    const origin = await backendOrigin();
    // The component may have unmounted while we were resolving the origin.
    if (controller.signal.aborted) return;

    source = new EventSource(
      `${origin}/v1/jobs/${id}/stream?after_seq=${String(afterSeq)}`,
    );

    source.onmessage = (message: MessageEvent<string>) => {
      try {
        handlers.onEvent(JSON.parse(message.data) as JobEvent);
      } catch {
        // A frame we cannot parse is not worth tearing the stream down for.
        // The next one will very likely be fine, and the job's state is
        // readable from the API regardless.
      }
    };

    source.onerror = () => {
      // EventSource retries on its own. The server closes the stream when the
      // job is terminal, which surfaces here as an error rather than as a
      // clean end — so this is where the subscription actually finishes, and
      // the handler must not treat it as a failure.
      source?.close();
      handlers.onClose?.();
    };
  })();

  return () => {
    controller.abort();
    source?.close();
  };
}
