import { invoke, isTauri } from "@tauri-apps/api/core";

/**
 * What the desktop shell knows about the backend (ADR-018).
 *
 * The backend runs in Docker, and the shell starts it. When it is unreachable
 * the health check alone can only say "unreachable"; the shell can say *why* —
 * Docker missing, Docker stopped, still building images — which is the
 * difference between an error and an instruction. Mirrors `backend::Startup`
 * in the Rust shell.
 */
export type ShellStartup =
  | {
      readonly state:
        | "not-checked"
        | "already-running"
        | "starting"
        | "started"
        | "docker-missing"
        | "docker-stopped"
        | "no-compose-file";
    }
  | { readonly state: "failed"; readonly detail: string };

/**
 * The shell's startup state, or `null` outside the desktop app.
 *
 * Never rejects: a browser has no shell to ask, and an older shell without the
 * command is the same answer.
 */
export async function fetchShellStartup(): Promise<ShellStartup | null> {
  if (!isTauri()) return null;
  try {
    return await invoke<ShellStartup>("backend_startup");
  } catch {
    return null;
  }
}
