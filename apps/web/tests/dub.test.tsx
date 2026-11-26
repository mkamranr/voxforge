/**
 * The dubbing review screen.
 *
 * Two of these tests are about statements the interface is *required* to make.
 * ADR-020 accepted one voice for every speaker and separation off by default,
 * on the condition the UI says so before a render rather than leaving both to
 * be discovered in the output. A test is what keeps that condition true.
 */

import { render, screen } from "@testing-library/react";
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

  it("says every speaker becomes one voice, before anything is rendered", async () => {
    mockFetch({ ...SUMMARY, segments: [segment()] });
    renderDub();

    await userEvent.click(await screen.findByText("clip.mp4"));

    // ADR-020 accepted this limitation only on condition it is stated up front.
    expect(
      await screen.findByText(/one voice/i),
    ).toBeInTheDocument();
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
});
