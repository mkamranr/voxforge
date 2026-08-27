import { useTranslation } from "react-i18next";

import type { BackendHealth } from "@/api/health";

/**
 * Backend connection state.
 *
 * Still unstyled: the primitives land later in this milestone and this will be
 * rebuilt on them. What it does establish is the accessibility floor required
 * by gap G9 — a live region so state changes are announced, an accessible name
 * on the region, and status conveyed as text rather than by colour.
 */
export function BackendStatus({
  health,
  onRetry,
}: {
  health: BackendHealth;
  onRetry: () => void;
}): React.JSX.Element {
  const { t } = useTranslation();

  return (
    <section aria-labelledby="backend-status-heading">
      <h2 id="backend-status-heading">{t("backend.heading")}</h2>

      <p role="status" aria-live="polite">
        {describe(health, t)}
      </p>

      {health.state === "ok" || health.state === "incompatible" ? (
        <dl>
          <dt>{t("backend.version")}</dt>
          <dd>{health.info.version}</dd>
          <dt>{t("backend.python")}</dt>
          <dd>{health.info.python_version}</dd>
          <dt>{t("backend.platform")}</dt>
          <dd>{health.info.platform}</dd>
          <dt>{t("backend.dataDir")}</dt>
          <dd>
            <code>{health.info.data_dir}</code>
          </dd>
          <dt>{t("backend.uptime")}</dt>
          <dd>
            {t("backend.uptimeSeconds", {
              count: Math.round(health.info.uptime_seconds),
            })}
          </dd>
        </dl>
      ) : null}

      {health.state === "unreachable" || health.state === "incompatible" ? (
        <button type="button" onClick={onRetry}>
          {t("action.retry")}
        </button>
      ) : null}
    </section>
  );
}

type Translate = ReturnType<typeof useTranslation>["t"];

/** The single human-readable sentence for each state. */
function describe(health: BackendHealth, t: Translate): string {
  switch (health.state) {
    case "checking":
      return t("backend.checking");
    case "ok":
      return t("backend.connected");
    case "unreachable":
      return `${t("backend.unreachable")} — ${t("backend.unreachableHint", {
        command: "uv run voxforge-api",
      })}`;
    case "incompatible":
      return `${t("backend.incompatible")} — ${t("backend.incompatibleDetail", {
        expected: health.expected,
        actual: health.info.version,
      })}`;
  }
}
