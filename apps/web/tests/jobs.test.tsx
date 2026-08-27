/**
 * The job queue screen.
 *
 * EventSource does not exist in jsdom, so it is stubbed. That is not a
 * shortcut around the interesting part -- the interesting part is what the
 * component does with events, and a stub lets a test deliver them in an order
 * a real job would take minutes to produce.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { isTerminal, JOB_STATES, type JobState } from "@/api/jobs";
import { LocaleProvider } from "@/i18n/LocaleProvider";
import { Jobs } from "@/routes/Jobs";
import { ThemeProvider } from "@/theme/ThemeProvider";

const STAGES = [
  {
    position: 0,
    name: "plan",
    state: "succeeded",
    items_total: null,
    items_done: 0,
    fraction: 1,
    started_at: null,
    finished_at: null,
    error: null,
  },
  {
    position: 1,
    name: "render",
    state: "running",
    items_total: 3,
    items_done: 2,
    fraction: 2 / 3,
    started_at: null,
    finished_at: null,
    error: null,
  },
];

const JOB = {
  id: "job-1",
  kind: "synthesize",
  state: "running" as JobState,
  progress: 0.56,
  attempts: 1,
  error: null,
  result: null,
  created_at: "2026-08-27T10:00:00Z",
  started_at: "2026-08-27T10:00:01Z",
  finished_at: null,
  stages: STAGES,
};

/** The EventSource instances a test created, so it can push events. */
const sources: FakeEventSource[] = [];

class FakeEventSource {
  onmessage: ((event: MessageEvent<string>) => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;

  constructor(readonly url: string) {
    sources.push(this);
  }

  close(): void {
    this.closed = true;
  }

  /** Deliver one event, the way the server would. */
  emit(payload: unknown): void {
    this.onmessage?.(
      new MessageEvent("message", { data: JSON.stringify(payload) }),
    );
  }
}

function stubApi(routes: Record<string, unknown>): void {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.href
            : input.url;
      const key = Object.keys(routes)
        .filter((candidate) => url.includes(candidate))
        // Longest match wins, so "/v1/jobs/job-1" is not served by "/v1/jobs".
        .sort((a, b) => b.length - a.length)[0];
      const body = key === undefined ? [] : routes[key];
      void init;
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
}

function renderJobs(): void {
  const router = createMemoryRouter([{ path: "/", element: <Jobs /> }], {
    initialEntries: ["/"],
  });
  render(
    <ThemeProvider initialTheme="dark">
      <LocaleProvider initialLocale="en">
        <RouterProvider router={router} />
      </LocaleProvider>
    </ThemeProvider>,
  );
}

beforeEach(() => {
  sources.length = 0;
  vi.stubGlobal("EventSource", FakeEventSource);
});

describe("isTerminal", () => {
  /**
   * Mirrors voxforge_core.jobs.state.TERMINAL_JOB_STATES. Duplicated because
   * the UI decides whether to show a cancel button before asking anyone, so
   * it is worth asserting the two agree.
   */
  it.each([
    ["queued", false],
    ["running", false],
    ["cancelling", false],
    ["succeeded", true],
    ["failed", true],
    ["cancelled", true],
  ] as [JobState, boolean][])("%s is terminal: %s", (state, expected) => {
    expect(isTerminal(state)).toBe(expected);
  });

  it("covers every state the API can return", () => {
    expect(JOB_STATES).toHaveLength(6);
  });
});

describe("Jobs", () => {
  it("says so when the queue is empty", async () => {
    stubApi({ "/v1/jobs": [] });
    renderJobs();

    await waitFor(() => {
      expect(screen.getByText("No jobs yet.")).toBeInTheDocument();
    });
  });

  it("lists a job with its state and progress", async () => {
    stubApi({ "/v1/jobs": [JOB] });
    renderJobs();

    await waitFor(() => {
      expect(screen.getByText("Running")).toBeInTheDocument();
    });
    expect(screen.getByText("56%")).toBeInTheDocument();
  });

  it("asks for a selection before showing a timeline", async () => {
    stubApi({ "/v1/jobs": [JOB] });
    renderJobs();

    await waitFor(() => {
      expect(
        screen.getByText("Select a job to see its stages and timeline."),
      ).toBeInTheDocument();
    });
  });

  it("shows each stage and its item counter when one is selected", async () => {
    /**
     * The within-stage counter is the visible half of ADR-016's per-item
     * checkpointing. A progress bar that only moved between stages would make
     * a three-minute render look frozen.
     */
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    renderJobs();

    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));

    await waitFor(() => {
      expect(screen.getByText("2 / 3")).toBeInTheDocument();
    });
    expect(screen.getByText("plan")).toBeInTheDocument();
  });

  it("subscribes to the stream for the selected job only", async () => {
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    renderJobs();

    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));

    await waitFor(() => {
      expect(sources).toHaveLength(1);
    });
    expect(sources[0]?.url).toContain("/v1/jobs/job-1/stream");
  });

  it("resumes the stream from where it left off", async () => {
    /**
     * -1 rather than 0 on a first subscription: sequence numbers start at
     * zero, so "I have seen nothing" cannot be expressed as zero. Getting this
     * wrong drops the first event of every job.
     */
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    renderJobs();

    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));

    await waitFor(() => {
      expect(sources[0]?.url).toContain("after_seq=-1");
    });
  });

  it("appends arriving events to the timeline", async () => {
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    renderJobs();
    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));
    await waitFor(() => {
      expect(sources).toHaveLength(1);
    });

    sources[0]?.emit({
      seq: 5,
      type: "stage.progress",
      payload: { message: "sentence 3" },
    });

    await waitFor(() => {
      expect(screen.getByText("sentence 3")).toBeInTheDocument();
    });
  });

  it("survives an event it cannot parse", async () => {
    // A frame we cannot read is not worth tearing the stream down for.
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    renderJobs();
    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));
    await waitFor(() => {
      expect(sources).toHaveLength(1);
    });

    sources[0]?.onmessage?.(
      new MessageEvent("message", { data: "not json at all" }),
    );

    expect(screen.getByText("plan")).toBeInTheDocument();
  });

  it("offers cancel for a live job", async () => {
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    renderJobs();

    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Cancel" })).toBeInTheDocument();
    });
  });

  it("does not offer cancel for a finished job", async () => {
    const done = { ...JOB, state: "succeeded" as JobState, progress: 1 };
    stubApi({ "/v1/jobs/job-1": done, "/v1/jobs": [done] });
    renderJobs();

    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));

    await waitFor(() => {
      expect(screen.getAllByText("Succeeded").length).toBeGreaterThan(0);
    });
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  });

  it("shows a failure message where a screen reader will find it", async () => {
    const failed = {
      ...JOB,
      state: "failed" as JobState,
      error: "stage 1 (render) failed: engine died",
    };
    stubApi({ "/v1/jobs/job-1": failed, "/v1/jobs": [failed] });
    renderJobs();

    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent("engine died");
    });
  });

  it("closes the stream when the selection is dropped", async () => {
    // An EventSource left open reconnects forever; a component that unmounts
    // without closing one leaks a connection per visit.
    stubApi({ "/v1/jobs/job-1": JOB, "/v1/jobs": [JOB] });
    const { unmount } = renderRoute();
    await userEvent.click(await screen.findByRole("button", { name: "synthesize" }));
    await waitFor(() => {
      expect(sources).toHaveLength(1);
    });

    unmount();

    expect(sources[0]?.closed).toBe(true);
  });
});

function renderRoute(): { unmount: () => void } {
  const router = createMemoryRouter([{ path: "/", element: <Jobs /> }], {
    initialEntries: ["/"],
  });
  return render(
    <ThemeProvider initialTheme="dark">
      <LocaleProvider initialLocale="en">
        <RouterProvider router={router} />
      </LocaleProvider>
    </ThemeProvider>,
  );
}
