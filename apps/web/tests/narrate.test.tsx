/**
 * The Narrate screen (ADR-026).
 *
 * The statements tested here are the ones the screen exists to make before
 * hours of rendering: which speakers still need a voice, what the import had
 * to guess, and on which line a script does not parse.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { chapterLines } from "@/api/books";
import { LocaleProvider } from "@/i18n/LocaleProvider";
import { Narrate } from "@/routes/Narrate";
import { ThemeProvider } from "@/theme/ThemeProvider";

const SCRIPT = "---\ntitle: The Hall\nauthor: Ann\n---\n\n# One\n\nIt was dark.\n\n@bo: Hello?\n";

const SUMMARY = {
  id: "b1",
  title: "The Hall",
  author: "Ann",
  source_kind: "epub",
  source_label: "hall.epub",
  chapter_count: 1,
  paragraph_count: 2,
  speakers: ["narrator", "bo"],
  cast: { narrator: "v1" },
  missing_cast: ["bo"],
  notes: ["chapter 1 had no title; it was named from its first line"],
  has_cover: false,
  export_ready: false,
  watermark: true,
  last_job_id: null,
  created_at: "2026-12-01T00:00:00Z",
  updated_at: "2026-12-01T00:00:00Z",
};

const BOOK = {
  ...SUMMARY,
  script: SCRIPT,
  chapters: [{ title: "One", paragraphs: 2, speakers: ["bo", "narrator"] }],
};

const VOICES = [
  {
    id: "v1",
    name: "Lessac",
    engine_id: "piper",
    engine_voice_id: "en_US-lessac-medium",
    consent_class: "synthetic",
    consent_reference: null,
    settings: {},
    created_at: "2026-12-01T00:00:00Z",
  },
];

type Handler = (url: string, init: RequestInit | undefined) => [number, unknown] | undefined;

const calls: { url: string; method: string; body: unknown }[] = [];

function mockFetch(extra?: Handler): void {
  calls.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = input instanceof Request ? input.url : input.toString();
      const method = init?.method ?? "GET";
      const body: unknown =
        typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : init?.body;
      calls.push({ url, method, body });
      let reply: [number, unknown] | undefined = extra?.(url, init);
      if (reply === undefined) {
        if (url.includes("/v1/voices")) reply = [200, VOICES];
        else if (url.includes("/v1/books/b1")) reply = [200, BOOK];
        else reply = [200, [SUMMARY]];
      }
      return Promise.resolve(
        new Response(JSON.stringify(reply[1]), {
          status: reply[0],
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
}

function renderNarrate(): void {
  render(
    <ThemeProvider>
      <LocaleProvider>
        <Narrate />
      </LocaleProvider>
    </ThemeProvider>,
  );
}

async function openBook(): Promise<void> {
  await userEvent.click(await screen.findByRole("button", { name: /The Hall/ }));
  await screen.findByRole("heading", { name: "The Hall" });
}

describe("the Narrate screen", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("lists books and shows the import notes", async () => {
    mockFetch();
    renderNarrate();
    await openBook();
    expect(screen.getByText(/had no title/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /One/ })).toBeInTheDocument();
  });

  it("refuses to render until every speaker has a voice, and says who", async () => {
    mockFetch();
    renderNarrate();
    await openBook();
    expect(screen.getByRole("button", { name: "Render audiobook" })).toBeDisabled();
    expect(screen.getByText("Give a voice to bo before rendering.")).toBeInTheDocument();
    expect(screen.getByText("Needs a voice")).toBeInTheDocument();
  });

  it("sends the whole cast when one voice changes", async () => {
    mockFetch();
    renderNarrate();
    await openBook();
    await userEvent.selectOptions(screen.getByLabelText("Voice for bo"), "v1");
    await waitFor(() => {
      const put = calls.find((c) => c.url.endsWith("/cast") && c.method === "PUT");
      expect(put?.body).toEqual({ cast: { narrator: "v1", bo: "v1" } });
    });
  });

  it("points at the line a script fails on", async () => {
    mockFetch((url, init) =>
      url.endsWith("/script") && init?.method === "PUT"
        ? [422, { detail: "line 3: needs '@name:'", line: 3, message: "needs '@name:'" }]
        : undefined,
    );
    renderNarrate();
    await openBook();
    const editor = screen.getByLabelText("Script");
    await userEvent.type(editor, "x");
    await userEvent.click(screen.getByRole("button", { name: "Save script" }));
    expect(await screen.findByText("Line 3: needs '@name:'")).toBeInTheDocument();
    expect(editor).toHaveAttribute("aria-invalid", "true");
  });

  it("offers the audiobook and its chapter marks once exported", async () => {
    mockFetch((url) => {
      if (url.includes("/export/chapters")) {
        return [
          200,
          [
            { title: "One", start_seconds: 0 },
            { title: "Two", start_seconds: 75 },
          ],
        ];
      }
      if (url.includes("/v1/books/b1")) {
        return [200, { ...BOOK, missing_cast: [], export_ready: true }];
      }
      return undefined;
    });
    renderNarrate();
    await openBook();
    expect(await screen.findByLabelText("Audiobook: The Hall")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Play chapter Two" })).toBeInTheDocument();
    expect(screen.getByText("01:15")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Render again" })).toBeEnabled();
  });
});

describe("chapterLines", () => {
  it("finds each heading's line", () => {
    expect(chapterLines(SCRIPT)).toEqual([5]);
    expect(chapterLines("# A\n\nx\n\n# B\n\n#nope\n")).toEqual([0, 4]);
  });
});
