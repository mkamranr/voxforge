/**
 * M10's screens: Sharing, Agents, and Open and Export project.
 *
 * What is tested is what each screen promises: the PIN is shown once and
 * what it reaches is said; an agent is bound by picking a voice; an opened
 * project says what came with it; and an imported voice says so.
 */

import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { LocaleProvider } from "@/i18n/LocaleProvider";
import { OpenProject } from "@/routes/projects/ProjectFile";
import { AgentsPanel } from "@/routes/settings/AgentsPanel";
import { SharingPanel } from "@/routes/settings/SharingPanel";
import { Voices } from "@/routes/Voices";
import { ThemeProvider } from "@/theme/ThemeProvider";

const VOICES = [
  {
    id: "v1",
    name: "Lessac",
    engine_id: "piper",
    engine_voice_id: "en_US-lessac-medium",
    consent_class: "licensed",
    consent_reference: "Blizzard 2011",
    settings: {},
    imported_from: "talk.voxproj (project d1)",
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
  },
];

type Reply = [number, unknown];
const calls: { url: string; method: string; body: unknown }[] = [];

function mockFetch(answer: (url: string, method: string) => Reply | undefined): void {
  calls.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = input instanceof Request ? input.url : input.toString();
      const method = init?.method ?? "GET";
      const body: unknown =
        typeof init?.body === "string" ? (JSON.parse(init.body) as unknown) : init?.body;
      calls.push({ url, method, body });
      const reply = answer(url, method) ?? [200, []];
      if (reply[0] === 204) return Promise.resolve(new Response(null, { status: 204 }));
      return Promise.resolve(
        new Response(JSON.stringify(reply[1]), {
          status: reply[0],
          headers: { "Content-Type": "application/json" },
        }),
      );
    }),
  );
}

function renderIn(element: React.JSX.Element): void {
  render(
    <ThemeProvider>
      <LocaleProvider>{element}</LocaleProvider>
    </ThemeProvider>,
  );
}

describe("Sharing", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows a new PIN once and says what it reaches", async () => {
    let enabled = false;
    mockFetch((url, method) => {
      if (!url.includes("/v1/sharing")) return undefined;
      if (method === "POST") {
        enabled = true;
        return [201, { pin: "482913" }];
      }
      return [200, { exposed: true, enabled }];
    });
    renderIn(<SharingPanel />);

    expect(await screen.findByText("Shared on the network")).toBeInTheDocument();
    expect(screen.getByText(/cannot change models, voices or settings/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Turn on sharing" }));

    expect(await screen.findByTestId("share-pin")).toHaveTextContent("482913");
    expect(screen.getByText(/Shown once/)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Turn off sharing" })).toBeInTheDocument();
  });

  it("turning it off forgets the PIN on screen", async () => {
    mockFetch((url, method) => {
      if (!url.includes("/v1/sharing")) return undefined;
      if (method === "DELETE") return [204, null];
      return [200, { exposed: false, enabled: true }];
    });
    renderIn(<SharingPanel />);
    expect(await screen.findByText("This computer only")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Turn off sharing" }));
    await waitFor(() => {
      expect(calls.some((call) => call.method === "DELETE")).toBe(true);
    });
    expect(screen.queryByTestId("share-pin")).toBeNull();
  });
});

describe("Agents", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("binds a seen agent by picking a voice, and unbinds by picking none", async () => {
    mockFetch((url) => {
      if (url.includes("/v1/voices")) return [200, VOICES];
      if (url.endsWith("/v1/agents"))
        return [
          200,
          [
            {
              client_name: "claude-code",
              profile_id: null,
              profile_name: null,
              last_seen_at: "2026-12-08T09:00:00Z",
            },
          ],
        ];
      return [200, {}];
    });
    renderIn(<AgentsPanel />);

    const select = await screen.findByLabelText("Voice for claude-code");
    await waitFor(() => {
      expect(screen.getAllByRole("option", { name: "Lessac" }).length).toBeGreaterThan(0);
    });
    await userEvent.selectOptions(select, "v1");
    await waitFor(() => {
      const put = calls.find((call) => call.method === "PUT");
      expect(put?.url).toContain("/v1/agents/claude-code");
      expect(put?.body).toEqual({ voice: "v1" });
    });
  });

  it("binds a name that has not connected yet", async () => {
    mockFetch((url) => {
      if (url.includes("/v1/voices")) return [200, VOICES];
      if (url.endsWith("/v1/agents")) return [200, []];
      return [200, {}];
    });
    renderIn(<AgentsPanel />);

    expect(await screen.findByText("No agent has connected yet.")).toBeInTheDocument();
    const bind = screen.getByRole("button", { name: "Bind" });
    expect(bind).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Agent name"), "cursor");
    await waitFor(() => {
      expect(screen.getAllByRole("option", { name: "Lessac" }).length).toBeGreaterThan(0);
    });
    await userEvent.selectOptions(screen.getByLabelText("Voice"), "v1");
    await userEvent.click(bind);
    await waitFor(() => {
      expect(calls.find((call) => call.method === "PUT")?.url).toContain("/v1/agents/cursor");
    });
  });
});

describe("projects", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("opening a file says what came with it", async () => {
    mockFetch((url) =>
      url.includes("/v1/projects/import")
        ? [
            201,
            { kind: "dub", id: "d9", voices_created: 1, voices_reused: 2, audio_files: 40 },
          ]
        : undefined,
    );
    const opened = vi.fn();
    renderIn(<OpenProject onOpened={opened} />);

    const file = new File([new Uint8Array([80, 75])], "talk.voxproj");
    await userEvent.upload(screen.getByLabelText("Open project"), file);

    expect(
      await screen.findByText("Opened. Voices added: 1, reused: 2. Rendered pieces: 40."),
    ).toBeInTheDocument();
    expect(opened).toHaveBeenCalledWith(expect.objectContaining({ kind: "dub", id: "d9" }));
  });

  it("a refused file says why", async () => {
    mockFetch((url) =>
      url.includes("/v1/projects/import")
        ? [422, { detail: "talk.voxproj is not a valid zip" }]
        : undefined,
    );
    renderIn(<OpenProject onOpened={vi.fn()} />);
    await userEvent.upload(
      screen.getByLabelText("Open project"),
      new File(["x"], "talk.voxproj"),
    );
    expect(await screen.findByText("talk.voxproj is not a valid zip")).toBeInTheDocument();
  });

  it("an imported voice says where it came from beside its consent", async () => {
    mockFetch((url) => (url.includes("/v1/voices") ? [200, VOICES] : undefined));
    renderIn(<Voices />);
    expect(await screen.findByText("Imported: talk.voxproj (project d1)")).toBeInTheDocument();
  });
});
