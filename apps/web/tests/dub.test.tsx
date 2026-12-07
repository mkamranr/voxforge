/**
 * The dubbing review screen.
 *
 * Some of these tests are about statements the interface is *required* to
 * make. ADR-020 accepted separation off by default on the condition the UI
 * says so before a render, and ADR-025 asks the editor to check the speakers
 * diarization found. A test is what keeps those conditions true.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "@/i18n/LocaleProvider";
import { Dub } from "@/routes/Dub";
import { ThemeProvider } from "@/theme/ThemeProvider";

const SUMMARY = {
  id: "d1",
  source_label: "clip.mp4",
  source_language: "en",
  target_language: "de",
  duration_seconds: 600,
  separate: false,
  bed_level: 1,
  created_at: "2026-08-28T00:00:00Z",
  segment_count: 1,
};

function segment(overrides: Record<string, unknown> = {}): unknown {
  return {
    index: 0,
    start_seconds: 0,
    end_seconds: 2.5,
    source_text: "Hello there.",
    literal_text: "Hallo da.",
    critique: null,
    adapted_text: null,
    speaker: "speaker-1",
    edited: false,
    text: "Hallo da.",
    lines: ["Hallo da."],
    violations: [],
    ...overrides,
  };
}

function mockFetch(project: Record<string, unknown>): void {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url = input instanceof Request ? input.url : input.toString();
      const body = url.includes("/v1/dubs/") ? project : [SUMMARY];
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
}

function renderDub(): void {
  render(
    <ThemeProvider>
      <LocaleProvider>
        <Dub />
      </LocaleProvider>
    </ThemeProvider>,
  );
}

describe("the dubbing review screen", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("lists the dubs it was given", async () => {
    mockFetch({ ...SUMMARY, segments: [segment()] });
    renderDub();
    expect(await screen.findByText("clip.mp4")).toBeInTheDocument();
  });

  it("says how many speakers were found, and asks for a listen", async () => {
    mockFetch({
      ...SUMMARY,
      speakers_requested: "auto",
      speakers_found: 3,
      segments: [segment()],
    });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText(/3 speakers found/i)).toBeInTheDocument();
  });

  it("says how to split a dub made as one speaker", async () => {
    mockFetch({ ...SUMMARY, speakers_requested: "1", segments: [segment()] });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText(/dubbed as one speaker/i)).toBeInTheDocument();
  });

  it("warns that the original music is replaced when separation is off", async () => {
    mockFetch({ ...SUMMARY, separate: false, segments: [segment()] });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText(/replaced/i)).toBeInTheDocument();
  });

  it("does not warn about the music when separation is on", async () => {
    mockFetch({ ...SUMMARY, separate: true, segments: [segment()] });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));
    await screen.findByText("Hallo da.");

    expect(screen.queryByText(/replaced/i)).not.toBeInTheDocument();
  });

  it("shows the source and the literal translation side by side", async () => {
    mockFetch({ ...SUMMARY, segments: [segment()] });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText("Hello there.")).toBeInTheDocument();
    expect(screen.getByText("Hallo da.")).toBeInTheDocument();
  });

  it("says the critique pass did not run rather than showing it empty", async () => {
    // ADR-019: an empty critique claims the model had nothing to say; an
    // absent one says no endpoint was configured. The UI must not conflate them.
    mockFetch({ ...SUMMARY, segments: [segment({ critique: null })] });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText(/did not run/i)).toBeInTheDocument();
  });

  it("shows a critique when one exists", async () => {
    mockFetch({
      ...SUMMARY,
      segments: [segment({ critique: "Too literal." })],
    });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText("Too literal.")).toBeInTheDocument();
  });

  it("surfaces subtitle violations on the segment they belong to", async () => {
    mockFetch({
      ...SUMMARY,
      segments: [
        segment({
          violations: [
            { code: "reading_rate", detail: "24.0 characters per second, limit 17" },
          ],
        }),
      ],
    });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    expect(await screen.findByText(/24.0 characters per second/)).toBeInTheDocument();
  });

  describe("since M7: re-dubbing an edit", () => {
    type Handler = (url: string, init?: RequestInit) => unknown;

    function route(handler: Handler): ReturnType<typeof vi.fn> {
      const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = input instanceof Request ? input.url : input.toString();
        return Promise.resolve(
          new Response(JSON.stringify(handler(url, init)), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      });
      vi.stubGlobal("fetch", fetchMock);
      return fetchMock;
    }

    const VOICED = {
      ...SUMMARY,
      voice_profile_id: "v1",
      track_version: 1,
      export_stale: false,
      redub_pending: false,
      speakers: [{ speaker: "speaker-1", voice_profile_id: null, line_count: 1 }],
    };
    const VOICES = [{ id: "v2", name: "Second voice" }];

    it("says what a direction did, and what it could not do offline", async () => {
      route((url) =>
        url.includes("/v1/voices")
          ? VOICES
          : url.includes("/v1/dubs/")
            ? {
                ...VOICED,
                segments: [
                  segment({
                    direction: "a bit slower, urgent, sarcastic",
                    direction_compiled: {
                      compiler: "rules",
                      rate: 1,
                      length_scale: 1.075,
                      noise_scale: 0.8,
                      tone: "urgent",
                      instruct: "a bit slower, urgent, sarcastic",
                      applied: ["a bit slower", "urgent"],
                      ignored: ["sarcastic"],
                    },
                  }),
                ],
              }
            : [SUMMARY],
      );
      renderDub();
      await userEvent.click(await screen.findByText("clip.mp4"));

      expect(await screen.findByText(/Applied: a bit slower, urgent/)).toBeInTheDocument();
      expect(screen.getByText(/Not understood: sarcastic/)).toBeInTheDocument();
      expect(screen.getByText(/only when a review endpoint/)).toBeInTheDocument();
    });

    it("shows a saved line as re-dubbing until the track version moves", async () => {
      let version = 1;
      route((url, init) => {
        if (url.includes("/v1/voices")) return VOICES;
        if (init?.method === "PATCH") {
          return segment({ adapted_text: "Neu.", edited: true, redub_job_id: "j1" });
        }
        if (url.includes("/v1/dubs/")) {
          return { ...VOICED, track_version: version, segments: [segment()] };
        }
        return [SUMMARY];
      });
      renderDub();
      await userEvent.click(await screen.findByText("clip.mp4"));

      await userEvent.click(await screen.findByRole("button", { name: /edit this line/i }));
      const text = screen.getByRole("textbox", { name: /adapted/i });
      await userEvent.clear(text);
      await userEvent.type(text, "Neu.");
      await userEvent.click(screen.getByRole("button", { name: /save/i }));

      expect(await screen.findByText(/re-dubbing/i)).toBeInTheDocument();
      version = 2;
      await waitFor(
        () => {
          expect(screen.queryByText(/re-dubbing/i)).not.toBeInTheDocument();
        },
        { timeout: 3000 },
      );
    });

    it("says when the download is behind the edits", async () => {
      route((url) =>
        url.includes("/v1/voices")
          ? VOICES
          : url.includes("/v1/dubs/")
            ? { ...VOICED, export_stale: true, segments: [segment()] }
            : [SUMMARY],
      );
      renderDub();
      await userEvent.click(await screen.findByText("clip.mp4"));

      expect(await screen.findByText(/latest edits/i)).toBeInTheDocument();
    });

    it("gives a speaker a voice", async () => {
      const fetchMock = route((url, init) => {
        if (url.includes("/v1/voices")) return VOICES;
        if (init?.method === "PUT") return { speaker: "speaker-1", redub_job_id: "j2" };
        if (url.includes("/v1/dubs/")) return { ...VOICED, segments: [segment()] };
        return [SUMMARY];
      });
      renderDub();
      await userEvent.click(await screen.findByText("clip.mp4"));

      await userEvent.selectOptions(
        await screen.findByRole("combobox", { name: /voice for speaker-1/i }),
        "v2",
      );

      await waitFor(() => {
        const put = fetchMock.mock.calls.find(
          ([, init]) => (init as RequestInit | undefined)?.method === "PUT",
        );
        expect(put).toBeDefined();
        expect(String(put?.[0])).toContain("/speakers/speaker-1");
        expect((put?.[1] as RequestInit).body).toContain("v2");
      });
    });

    const TWO = {
      ...VOICED,
      speakers: [
        {
          speaker: "speaker-1",
          voice_profile_id: null,
          line_count: 1,
          speech_seconds: 2.5,
          sample_start_seconds: 0,
          sample_end_seconds: 2.5,
        },
        {
          speaker: "speaker-2",
          voice_profile_id: null,
          line_count: 1,
          speech_seconds: 3,
          sample_start_seconds: 3,
          sample_end_seconds: 6,
        },
      ],
      segments: [
        segment(),
        segment({ index: 1, start_seconds: 3, end_seconds: 6, speaker: "speaker-2" }),
      ],
    };

    it("merges one speaker into another", async () => {
      const fetchMock = route((url, init) => {
        if (url.includes("/v1/voices")) return VOICES;
        if (init?.method === "POST")
          return { speaker: "speaker-1", lines_moved: 1, redub_job_id: "j3" };
        if (url.includes("/v1/dubs/")) return TWO;
        return [SUMMARY];
      });
      renderDub();
      await userEvent.click(await screen.findByText("clip.mp4"));

      await userEvent.selectOptions(
        await screen.findByRole("combobox", { name: /merge speaker-2/i }),
        "speaker-1",
      );

      await waitFor(() => {
        const post = fetchMock.mock.calls.find(
          ([, init]) => (init as RequestInit | undefined)?.method === "POST",
        );
        expect(post).toBeDefined();
        expect(String(post?.[0])).toContain("/speakers/speaker-2/merge");
        expect((post?.[1] as RequestInit).body).toContain("speaker-1");
      });
    });

    it("plays a speaker from the original audio", async () => {
      const play = vi
        .spyOn(HTMLMediaElement.prototype, "play")
        .mockImplementation(() => Promise.resolve());
      route((url) =>
        url.includes("/v1/voices") ? VOICES : url.includes("/v1/dubs/") ? TWO : [SUMMARY],
      );
      renderDub();
      await userEvent.click(await screen.findByText("clip.mp4"));

      await userEvent.click(
        await screen.findByRole("button", { name: /hear speaker-2 in the original/i }),
      );

      await waitFor(() => {
        expect(play).toHaveBeenCalled();
      });
      const sample = document.querySelector<HTMLAudioElement>("audio[preload='none']");
      expect(sample?.src).toContain("/speakers/speaker-2/sample");
    });
  });
});
