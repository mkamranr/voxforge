/**
 * The M2 screens.
 *
 * Fetch is stubbed rather than hitting a backend: these test what the UI does
 * with each answer, and a suite that needs a running server is a suite that
 * does not run in CI.
 */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { RouterProvider, createMemoryRouter } from "react-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { requiresReference, type ConsentClass } from "@/api/voices";
import { LocaleProvider } from "@/i18n/LocaleProvider";
import { Settings } from "@/routes/Settings";
import { Synthesize } from "@/routes/Synthesize";
import { Voices } from "@/routes/Voices";
import { ThemeProvider } from "@/theme/ThemeProvider";

const MODEL = {
  engine_id: "piper",
  key: "en_US-lessac-medium",
  display_name: "Lessac (US English, medium)",
  languages: ["en-US"],
  license: "Blizzard Challenge 2011 (research and personal use)",
  size_bytes: 63_201_294,
  installed: true,
};

const PROFILE = {
  id: "p1",
  name: "Narrator",
  engine_id: "piper",
  engine_voice_id: "en_US-lessac-medium",
  consent_class: "licensed" as const,
  consent_reference: "Blizzard Challenge 2011 corpus",
  settings: {},
  created_at: "2026-03-04T10:00:00Z",
  updated_at: "2026-03-04T10:00:00Z",
};

function stubApi(routes: Record<string, unknown>): void {
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL) => {
      const url =
        typeof input === "string"
          ? input
          : input instanceof URL
            ? input.href
            : input.url;
      const match = Object.keys(routes).find((key) => url.startsWith(key));
      const body = match === undefined ? [] : routes[match];
      return Promise.resolve(
        new Response(JSON.stringify(body), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
}

function renderRoute(element: React.JSX.Element): void {
  const router = createMemoryRouter([{ path: "/", element }], {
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
  localStorage.clear();
});

describe("requiresReference", () => {
  /**
   * Mirrors voxforge_core.consent.requires_reference. Duplicated on purpose --
   * the UI needs the answer before a request is made -- so it is worth
   * asserting the two agree rather than assuming.
   */
  it.each([
    ["own_voice", false],
    ["synthetic", false],
    ["documented_consent", true],
    ["licensed", true],
  ] as [ConsentClass, boolean][])("%s requires a reference: %s", (value, expected) => {
    expect(requiresReference(value)).toBe(expected);
  });
});

describe("Voices", () => {
  it("shows the consent class for every profile", async () => {
    // Spec §6.1: shown on every card. A column is the table's version of that.
    stubApi({ "/v1/voices": [PROFILE], "/v1/models": [MODEL] });
    renderRoute(<Voices />);

    await waitFor(() => {
      expect(screen.getByText("Licensed")).toBeInTheDocument();
    });
    expect(screen.getByText("Blizzard Challenge 2011 corpus")).toBeInTheDocument();
  });

  it("says so when there are none", async () => {
    stubApi({ "/v1/voices": [], "/v1/models": [MODEL] });
    renderRoute(<Voices />);

    await waitFor(() => {
      expect(screen.getByText("No voices yet.")).toBeInTheDocument();
    });
  });

  it("asks for consent when creating a profile", async () => {
    stubApi({ "/v1/voices": [], "/v1/models": [MODEL] });
    renderRoute(<Voices />);

    await userEvent.click(screen.getByRole("button", { name: "New voice" }));

    await waitFor(() => {
      expect(screen.getByRole("dialog")).toBeInTheDocument();
    });
    expect(screen.getByLabelText(/Consent/)).toBeInTheDocument();
  });

  it("reveals the reference field only for external claims", async () => {
    stubApi({ "/v1/voices": [], "/v1/models": [MODEL] });
    renderRoute(<Voices />);
    await userEvent.click(screen.getByRole("button", { name: "New voice" }));
    await screen.findByRole("dialog");

    // Default is "synthetic", which is a claim about the user's own situation.
    expect(screen.queryByLabelText(/Reference/)).toBeNull();

    await userEvent.selectOptions(screen.getByLabelText(/Consent/), "licensed");

    expect(screen.getByLabelText(/Reference/)).toBeInTheDocument();
  });

  it("blocks saving a licensed profile with no reference", async () => {
    /**
     * The same rule the API and the database enforce, surfaced early enough
     * that the user is not told about it by a server error.
     */
    stubApi({ "/v1/voices": [], "/v1/models": [MODEL] });
    renderRoute(<Voices />);
    await userEvent.click(screen.getByRole("button", { name: "New voice" }));
    await screen.findByRole("dialog");

    await userEvent.type(screen.getByLabelText(/Name/), "Narrator");
    await userEvent.selectOptions(screen.getByLabelText(/Consent/), "licensed");

    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();

    await userEvent.type(screen.getByLabelText(/Reference/), "A licence");
    expect(screen.getByRole("button", { name: "Save" })).toBeEnabled();
  });
});

describe("Synthesize", () => {
  it("asks for a voice before anything else", async () => {
    stubApi({ "/v1/voices": [], "/v1/takes": [] });
    renderRoute(<Synthesize />);

    await waitFor(() => {
      expect(screen.getByText("Create a voice profile first.")).toBeInTheDocument();
    });
  });

  it("says that generated audio is watermarked", async () => {
    /**
     * Spec §6.2 makes watermarking the default. Saying so in the interface
     * rather than only in the manifest means the user knows it is happening
     * instead of discovering it later.
     */
    stubApi({ "/v1/voices": [PROFILE], "/v1/takes": [] });
    renderRoute(<Synthesize />);

    await waitFor(() => {
      expect(screen.getByText(/inaudible provenance watermark/)).toBeInTheDocument();
    });
  });

  it("cannot generate with empty text", async () => {
    stubApi({ "/v1/voices": [PROFILE], "/v1/takes": [] });
    renderRoute(<Synthesize />);

    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Generate" })).toBeDisabled();
    });
  });

  it("marks a take's watermark state visibly", async () => {
    const take = {
      id: "t1",
      profile_id: "p1",
      text: "Hello.",
      duration_seconds: 1.2,
      sample_rate: 22050,
      watermark_scheme: "voxforge-ss-v1",
      watermark_disabled_reason: null,
      starred: false,
      created_at: "2026-03-04T10:00:00Z",
    };
    stubApi({ "/v1/voices": [PROFILE], "/v1/takes": [take] });
    renderRoute(<Synthesize />);

    await waitFor(() => {
      expect(screen.getByText("Watermarked")).toBeInTheDocument();
    });
  });

  it("flags an unmarked take rather than staying silent", async () => {
    const take = {
      id: "t2",
      profile_id: "p1",
      text: "Hello.",
      duration_seconds: 1.2,
      sample_rate: 22050,
      watermark_scheme: null,
      watermark_disabled_reason: "user confirmed",
      starred: false,
      created_at: "2026-03-04T10:00:00Z",
    };
    stubApi({ "/v1/voices": [PROFILE], "/v1/takes": [take] });
    renderRoute(<Synthesize />);

    await waitFor(() => {
      expect(screen.getByText("Not watermarked")).toBeInTheDocument();
    });
  });
});

describe("Settings", () => {
  it("shows each model's own licence", async () => {
    // Spec §5: the model's licence, not the engine's.
    stubApi({ "/v1/models/disk": { per_engine: {}, total_bytes: 0 }, "/v1/models": [MODEL] });
    renderRoute(<Settings />);

    await waitFor(() => {
      expect(screen.getByText(/Blizzard Challenge 2011/)).toBeInTheDocument();
    });
  });

  it("offers the watermark detector", async () => {
    stubApi({ "/v1/models/disk": { per_engine: {}, total_bytes: 0 }, "/v1/models": [MODEL] });
    renderRoute(<Settings />);

    await waitFor(() => {
      expect(screen.getByLabelText("Audio file")).toBeInTheDocument();
    });
  });

  it("announces the detector result in a live region", async () => {
    // A result that appears silently is one a screen-reader user has to hunt
    // for.
    stubApi({ "/v1/models/disk": { per_engine: {}, total_bytes: 0 }, "/v1/models": [MODEL] });
    renderRoute(<Settings />);

    // Scoped to the detector: Sharing and Agents have live regions of their own.
    const detector = await screen.findByRole("region", { name: "Check a file" });
    expect(within(detector).getByRole("status")).toHaveAttribute("aria-live", "polite");
  });

  it("states that a missing watermark proves nothing", async () => {
    /**
     * ADR-009 is explicit that absence is not evidence. The interface has to
     * say so, or a "no watermark found" reads as "this is not synthetic".
     */
    stubApi({ "/v1/models/disk": { per_engine: {}, total_bytes: 0 }, "/v1/models": [MODEL] });
    renderRoute(<Settings />);

    await waitFor(() => {
      expect(
        screen.getByText(/absence does not prove audio was not generated/),
      ).toBeInTheDocument();
    });
  });
});
