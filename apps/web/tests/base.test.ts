/**
 * Where the UI thinks the backend is.
 *
 * This is the regression suite for a bug that survived four milestones: the
 * UI addressed the backend with relative URLs, which the Vite dev proxy made
 * work in development and which cannot work in the packaged app, where
 * `tauri://` serves bundled files and answers `/healthz` with index.html and a
 * 200. The visible symptom was "backend returned malformed JSON" while the
 * backend was running perfectly.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

// Typed rather than bare vi.fn(): an untyped mock returns `any`, which makes
// the forwarding wrapper below an unsafe return and hides real type errors in
// the cases these tests exist to pin down.
const invoke = vi.fn<(command: string) => Promise<number>>();
const isTauri = vi.fn<() => boolean>();

vi.mock("@tauri-apps/api/core", () => ({
  invoke: (command: string) => invoke(command),
  isTauri: () => isTauri(),
}));

async function freshModule(): Promise<typeof import("@/api/base")> {
  // The origin is memoised, so each case needs its own module instance.
  vi.resetModules();
  return import("@/api/base");
}

beforeEach(() => {
  invoke.mockReset();
  isTauri.mockReset();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("backendOrigin", () => {
  it("is empty in a browser, so the dev proxy still handles the request", async () => {
    isTauri.mockReturnValue(false);
    const { apiUrl } = await freshModule();

    expect(await apiUrl("/healthz")).toBe("/healthz");
    expect(invoke).not.toHaveBeenCalled();
  });

  it("is the backend's real address inside the packaged app", async () => {
    isTauri.mockReturnValue(true);
    invoke.mockResolvedValue(8756);
    const { apiUrl } = await freshModule();

    expect(await apiUrl("/v1/voices")).toBe("http://127.0.0.1:8756/v1/voices");
    expect(invoke).toHaveBeenCalledWith("backend_port");
  });

  it("asks the shell for the port rather than hardcoding it", async () => {
    // VOXFORGE_PORT can move the backend, and a hardcoded 8756 would fail in
    // exactly the setup that changed it.
    isTauri.mockReturnValue(true);
    invoke.mockResolvedValue(9001);
    const { apiUrl } = await freshModule();

    expect(await apiUrl("/healthz")).toBe("http://127.0.0.1:9001/healthz");
  });

  it("resolves once however many calls are made", async () => {
    isTauri.mockReturnValue(true);
    invoke.mockResolvedValue(8756);
    const { apiUrl } = await freshModule();

    await Promise.all([apiUrl("/a"), apiUrl("/b"), apiUrl("/c")]);

    expect(invoke).toHaveBeenCalledTimes(1);
  });

  it("falls back to a relative URL when the shell does not answer", async () => {
    // The previous behaviour, rather than an unhandled rejection during
    // startup -- a worse first run than a health check reporting a problem.
    isTauri.mockReturnValue(true);
    invoke.mockRejectedValue(new Error("no such command"));
    const { apiUrl } = await freshModule();

    expect(await apiUrl("/healthz")).toBe("/healthz");
  });

  it("can be reset, so a test never inherits another's origin", async () => {
    isTauri.mockReturnValue(true);
    invoke.mockResolvedValue(8756);
    const { apiUrl, resetBackendOrigin } = await freshModule();
    await apiUrl("/healthz");

    resetBackendOrigin();
    invoke.mockResolvedValue(9999);

    expect(await apiUrl("/healthz")).toBe("http://127.0.0.1:9999/healthz");
  });
});
