import { useEffect, useState } from "react";

import { fetchShellStartup, type ShellStartup } from "@/api/shell";

/** Starting can take minutes on a first run; this is often enough to notice. */
const POLL_INTERVAL_MS = 2_000;

/**
 * The desktop shell's account of the backend, polled while `active`.
 *
 * Only polled while the backend is unreachable: once it answers, the shell has
 * nothing to add, and asking it every two seconds would be noise.
 */
export function useShellStartup(active: boolean): ShellStartup | null {
  const [startup, setStartup] = useState<ShellStartup | null>(null);

  useEffect(() => {
    if (!active) return undefined;
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const poll = async (): Promise<void> => {
      const result = await fetchShellStartup();
      if (cancelled) return;
      setStartup(result);
      // Outside the desktop app there is no shell, and no point asking again.
      if (result !== null) timer = setTimeout(() => void poll(), POLL_INTERVAL_MS);
    };

    void poll();
    return () => {
      cancelled = true;
      if (timer !== undefined) clearTimeout(timer);
    };
  }, [active]);

  return startup;
}
