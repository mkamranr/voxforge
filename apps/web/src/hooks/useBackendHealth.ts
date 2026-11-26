import { useCallback, useEffect, useState } from "react";

import { fetchHealth, type BackendHealth } from "@/api/health";

/** How often to re-poll once the backend is known to be up. */
const STEADY_INTERVAL_MS = 10_000;

/** How often to retry while it is still starting. */
const STARTUP_INTERVAL_MS = 1_000;

/**
 * Poll the backend's health endpoint.
 *
 * Polls fast while unreachable -- the Tauri shell may be starting the compose
 * stack (ADR-018) and the moments after it comes up are exactly when the UI
 * needs to notice -- then backs off once it answers.
 */
export function useBackendHealth(): {
  health: BackendHealth;
  refresh: () => void;
} {
  const [health, setHealth] = useState<BackendHealth>({ state: "checking" });
  const [nonce, setNonce] = useState(0);

  const refresh = useCallback(() => {
    setNonce((value) => value + 1);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    let cancelled = false;

    const poll = async (): Promise<void> => {
      const result = await fetchHealth(controller.signal);
      if (cancelled) return;

      setHealth(result);
      timer = setTimeout(
        () => void poll(),
        result.state === "ok" ? STEADY_INTERVAL_MS : STARTUP_INTERVAL_MS,
      );
    };

    void poll();

    return () => {
      cancelled = true;
      controller.abort();
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [nonce]);

  return { health, refresh };
}
