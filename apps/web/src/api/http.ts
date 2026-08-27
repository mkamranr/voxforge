/**
 * The shared fetch wrapper.
 *
 * Extracted when a second client appeared. One implementation means one place
 * where FastAPI's two error shapes -- a string `detail` for HTTPException, an
 * array of field errors for validation -- get flattened, so no component ever
 * has to know which it received.
 *
 * It is also the one place that knows the backend is not necessarily at the
 * page's own origin. See `./base` for why that is not the same answer in the
 * dev server and in the packaged app.
 */

import { apiUrl } from "./base";

export type ApiResult<T> =
  | { readonly ok: true; readonly value: T }
  | { readonly ok: false; readonly message: string; readonly status: number };

export async function call<T>(path: string, init?: RequestInit): Promise<ApiResult<T>> {
  // Headers, not an object spread: HeadersInit can be an array of pairs or a
  // Headers instance, and spreading either of those into an object produces
  // indices rather than header names.
  const headers = new Headers(init?.headers);
  headers.set("Accept", "application/json");

  let response: Response;
  try {
    response = await fetch(await apiUrl(path), { ...init, headers });
  } catch (error) {
    return {
      ok: false,
      status: 0,
      message: error instanceof Error ? error.message : "network error",
    };
  }

  if (response.status === 204) {
    return { ok: true, value: undefined as T };
  }

  let body: unknown;
  try {
    body = await response.json();
  } catch {
    return { ok: false, status: response.status, message: "malformed response" };
  }

  if (!response.ok) {
    // FastAPI puts a string in `detail` for HTTPException and an array of
    // field errors for validation failures. Both are flattened here so a
    // component never has to know which shape it received.
    return {
      ok: false,
      status: response.status,
      message: describeError(body),
    };
  }

  return { ok: true, value: body as T };
}

function describeError(body: unknown): string {
  if (typeof body !== "object" || body === null) return "request failed";
  const detail = (body as { detail?: unknown }).detail;

  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((entry) => {
        if (typeof entry !== "object" || entry === null) return String(entry);
        const message = (entry as { msg?: unknown }).msg;
        return typeof message === "string" ? message : "invalid value";
      })
      .join("; ");
  }
  return "request failed";
}

export function jsonBody(payload: unknown): RequestInit {
  return {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  };
}
