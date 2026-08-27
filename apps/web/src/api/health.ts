/**
 * Client for `GET /healthz`.
 *
 * `HealthInfo` mirrors the backend's `HealthResponse` compatibility contract:
 * fields may be added there but never removed or renamed, because an installed
 * desktop shell polls this during startup.
 */

import { apiUrl } from "./base";

/** Backend version this UI build was written against. */
export const EXPECTED_BACKEND_VERSION = "0.1.0";

export interface HealthInfo {
  readonly status: "ok";
  readonly version: string;
  readonly uptime_seconds: number;
  readonly python_version: string;
  readonly platform: string;
  readonly data_dir: string;
}

export type BackendHealth =
  | { readonly state: "checking" }
  | { readonly state: "ok"; readonly info: HealthInfo }
  | { readonly state: "unreachable"; readonly reason: string }
  | {
      readonly state: "incompatible";
      readonly info: HealthInfo;
      readonly expected: string;
    };

/** Narrow an unknown JSON body to `HealthInfo`. */
function isHealthInfo(value: unknown): value is HealthInfo {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Record<string, unknown>;
  return (
    candidate["status"] === "ok" &&
    typeof candidate["version"] === "string" &&
    typeof candidate["uptime_seconds"] === "number" &&
    typeof candidate["python_version"] === "string" &&
    typeof candidate["platform"] === "string" &&
    typeof candidate["data_dir"] === "string"
  );
}

/**
 * Fetch backend health.
 *
 * Never throws: every failure mode is returned as a `BackendHealth` value so
 * callers render a state rather than handling an exception. A backend that is
 * simply not up yet is the expected case during startup, not an error.
 */
export async function fetchHealth(
  signal?: AbortSignal,
): Promise<Exclude<BackendHealth, { state: "checking" }>> {
  let response: Response;
  try {
    response = await fetch(await apiUrl("/healthz"), {
      signal: signal ?? null,
      headers: { Accept: "application/json" },
    });
  } catch (error) {
    return {
      state: "unreachable",
      reason: error instanceof Error ? error.message : "network error",
    };
  }

  if (!response.ok) {
    return {
      state: "unreachable",
      reason: `backend returned HTTP ${String(response.status)}`,
    };
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    // A 200 that is not JSON almost always means the request never left the
    // app: something answered with the bundled index.html. Saying so turns a
    // baffling message into a pointer at the actual fault.
    const kind = response.headers.get("content-type") ?? "no content type";
    return {
      state: "unreachable",
      reason: `expected JSON from /healthz but got ${kind}; the request may not have reached the backend`,
    };
  }

  if (!isHealthInfo(body)) {
    return {
      state: "unreachable",
      reason: "backend response did not match the health contract",
    };
  }

  if (body.version !== EXPECTED_BACKEND_VERSION) {
    return {
      state: "incompatible",
      info: body,
      expected: EXPECTED_BACKEND_VERSION,
    };
  }

  return { state: "ok", info: body };
}
