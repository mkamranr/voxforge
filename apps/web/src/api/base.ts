import { invoke, isTauri } from "@tauri-apps/api/core";

/**
 * Where the backend lives, from the UI's point of view.
 *
 * This is not the same answer in the two places the UI runs, and assuming it
 * was is the bug this module exists to fix.
 *
 * - **In a browser against the Vite dev server**, `/healthz` and `/v1/...` are
 *   proxied to the backend (see vite.config.ts). A relative URL is correct and
 *   a prefix would be wrong: the backend is loopback-only, so an absolute URL
 *   would be a cross-origin request the dev server was configured to avoid.
 * - **In the packaged desktop app**, the page is served from `tauri://` by an
 *   asset protocol that knows only about bundled files. There is no proxy. A
 *   relative `/healthz` reaches the asset handler, which answers with
 *   `index.html` and a 200 — so the UI parsed HTML as JSON and reported
 *   "backend returned malformed JSON" while the backend was running fine.
 *
 * So: absolute inside Tauri, relative outside it. The port comes from the
 * shell's `backend_port` command rather than being hardcoded, because
 * `VOXFORGE_PORT` can move it and a hardcoded 8756 would fail silently in
 * exactly the setup that changed it.
 */

/** Resolved once. The port cannot change while the app is running. */
let cached: Promise<string> | null = null;

/**
 * The origin to prefix API paths with. Empty string outside Tauri.
 *
 * Never rejects. A failure to reach the shell falls back to the relative form,
 * which produces the *previous* behaviour rather than an unhandled rejection
 * during startup — a worse first run than a health check that reports a
 * problem.
 */
export function backendOrigin(): Promise<string> {
  cached ??= resolve();
  return cached;
}

async function resolve(): Promise<string> {
  if (!isTauri()) return "";
  try {
    const port = await invoke<number>("backend_port");
    return `http://127.0.0.1:${String(port)}`;
  } catch {
    return "";
  }
}

/** Absolute URL for an API path such as `/healthz` or `/v1/voices`. */
export async function apiUrl(path: string): Promise<string> {
  return (await backendOrigin()) + path;
}

/** Testing seam: drop the memoised origin. */
export function resetBackendOrigin(): void {
  cached = null;
}
