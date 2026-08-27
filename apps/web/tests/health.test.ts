import { describe, expect, it, vi } from "vitest";

import { EXPECTED_BACKEND_VERSION, fetchHealth } from "@/api/health";

const VALID_BODY = {
  status: "ok",
  version: EXPECTED_BACKEND_VERSION,
  uptime_seconds: 12.5,
  python_version: "3.12.14",
  platform: "darwin-x86_64",
  data_dir: "/Users/example/.voxforge",
};

function stubFetch(impl: () => Promise<Response> | never): void {
  vi.stubGlobal("fetch", vi.fn(impl));
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("fetchHealth", () => {
  it("reports ok for a valid, version-matched response", async () => {
    stubFetch(() => Promise.resolve(jsonResponse(VALID_BODY)));

    const result = await fetchHealth();

    expect(result.state).toBe("ok");
    if (result.state !== "ok") throw new Error("unreachable");
    expect(result.info.python_version).toBe("3.12.14");
  });

  it("names the cause when a 200 comes back as HTML", async () => {
    /**
     * The packaged app's failure signature. The tauri:// asset protocol
     * answers an unknown path with index.html and a 200, so response.ok is
     * true and JSON.parse throws. "malformed JSON" sent a real debugging
     * session hunting the backend, which was fine; the message now points at
     * the request never having left the app.
     */
    stubFetch(() =>
      Promise.resolve(
        new Response("<!doctype html><html></html>", {
          status: 200,
          headers: { "Content-Type": "text/html" },
        }),
      ),
    );

    const result = await fetchHealth();

    expect(result.state).toBe("unreachable");
    if (result.state !== "unreachable") throw new Error("unreachable");
    expect(result.reason).toContain("text/html");
    expect(result.reason).toContain("may not have reached the backend");
  });

  it("reports unreachable when the network call rejects", async () => {
    stubFetch(() => Promise.reject(new TypeError("Failed to fetch")));

    const result = await fetchHealth();

    expect(result.state).toBe("unreachable");
    if (result.state !== "unreachable") throw new Error("unreachable");
    expect(result.reason).toContain("Failed to fetch");
  });

  it("reports unreachable on a non-2xx status", async () => {
    stubFetch(() => Promise.resolve(jsonResponse({}, 503)));

    const result = await fetchHealth();

    expect(result.state).toBe("unreachable");
    if (result.state !== "unreachable") throw new Error("unreachable");
    expect(result.reason).toContain("503");
  });

  it("reports unreachable on malformed JSON", async () => {
    stubFetch(() =>
      Promise.resolve(
        new Response("not json", {
          status: 200,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );

    const result = await fetchHealth();

    expect(result.state).toBe("unreachable");
    if (result.state !== "unreachable") throw new Error("unreachable");
    // A body that claims to be JSON and is not. The message names the type it
    // was promised, which is the useful half when the promise was a lie.
    expect(result.reason).toContain("expected JSON");
    expect(result.reason).toContain("application/json");
  });

  it("rejects a response that does not match the health contract", async () => {
    // The contract guard is what protects against a future backend silently
    // dropping a field the UI depends on.
    const withoutPythonVersion: Record<string, unknown> = { ...VALID_BODY };
    delete withoutPythonVersion["python_version"];
    stubFetch(() => Promise.resolve(jsonResponse(withoutPythonVersion)));

    const result = await fetchHealth();

    expect(result.state).toBe("unreachable");
    if (result.state !== "unreachable") throw new Error("unreachable");
    expect(result.reason).toContain("contract");
  });

  it("rejects a response with a wrongly typed field", async () => {
    stubFetch(() =>
      Promise.resolve(jsonResponse({ ...VALID_BODY, uptime_seconds: "12.5" })),
    );

    expect((await fetchHealth()).state).toBe("unreachable");
  });

  it("reports incompatible when the backend version differs", async () => {
    stubFetch(() =>
      Promise.resolve(jsonResponse({ ...VALID_BODY, version: "9.9.9" })),
    );

    const result = await fetchHealth();

    expect(result.state).toBe("incompatible");
    if (result.state !== "incompatible") throw new Error("unreachable");
    expect(result.info.version).toBe("9.9.9");
    expect(result.expected).toBe(EXPECTED_BACKEND_VERSION);
  });

  it("never throws, whatever fetch does", async () => {
    stubFetch(() => {
      throw new Error("synchronous explosion");
    });

    await expect(fetchHealth()).resolves.toMatchObject({
      state: "unreachable",
    });
  });
});
