import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { agentsApi, type Agent } from "@/api/interop";
import { api as voicesApi, type VoiceProfile } from "@/api/voices";
import { Button } from "@/ui/Button";
import { Field } from "@/ui/Field";
import { Input } from "@/ui/Input";
import { Panel } from "@/ui/Panel";
import { Select } from "@/ui/Select";

import styles from "../Settings.module.css";

const UNBOUND = "";

/**
 * Agents: the voice each MCP client speaks in (ADR-028).
 *
 * Names that have connected are listed, most recent first, so binding is
 * picking from what was seen rather than guessing what a client calls
 * itself. A name not seen yet can be bound ahead of its first connection.
 * An agent with no voice is asked for one when it speaks; it is never given
 * a default.
 */
export function AgentsPanel(): React.JSX.Element {
  const { t, i18n } = useTranslation();
  const [agents, setAgents] = useState<Agent[]>([]);
  const [voices, setVoices] = useState<VoiceProfile[]>([]);
  const [name, setName] = useState("");
  const [voice, setVoice] = useState(UNBOUND);
  const [error, setError] = useState<string | null>(null);

  // Bumped after a change, to read the list again.
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    void (async (): Promise<void> => {
      const [listed, profiles] = await Promise.all([
        agentsApi.list(),
        voicesApi.listVoices(),
      ]);
      if (controller.signal.aborted) return;
      if (listed.ok) setAgents(listed.value);
      else setError(listed.message);
      if (profiles.ok) setVoices(profiles.value);
    })();
    return () => {
      controller.abort();
    };
  }, [version]);

  const options = [
    { value: UNBOUND, label: t("agents.noVoice") },
    ...voices.map((profile) => ({ value: profile.id, label: profile.name })),
  ];

  const change = async (agent: string, profile: string): Promise<void> => {
    setError(null);
    const result =
      profile === UNBOUND
        ? await agentsApi.unbind(agent)
        : await agentsApi.bind(agent, profile);
    if (!result.ok) setError(result.message);
    setVersion((current) => current + 1);
  };

  const seen = (when: string | null): string =>
    when === null
      ? t("agents.never")
      : new Date(when).toLocaleString(i18n.language, {
          dateStyle: "medium",
          timeStyle: "short",
        });

  return (
    <Panel title={t("agents.title")}>
      <div className={styles.stack}>
        <p className={styles.note}>{t("agents.description")}</p>

        {agents.length === 0 ? (
          <p className={styles.note}>{t("agents.empty")}</p>
        ) : (
          <table className={styles.agents}>
            <caption className="visually-hidden">{t("agents.caption")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("agents.name")}</th>
                <th scope="col">{t("agents.voice")}</th>
                <th scope="col">{t("agents.lastSeen")}</th>
              </tr>
            </thead>
            <tbody>
              {agents.map((agent) => (
                <tr key={agent.client_name}>
                  <th scope="row">
                    <span className={styles.agentName}>{agent.client_name}</span>
                  </th>
                  <td>
                    <Select
                      size="sm"
                      options={options}
                      value={agent.profile_id ?? UNBOUND}
                      aria-label={t("agents.voiceFor", { name: agent.client_name })}
                      onChange={(event) => void change(agent.client_name, event.target.value)}
                    />
                  </td>
                  <td>{seen(agent.last_seen_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}

        <form
          className={styles.row}
          onSubmit={(event) => {
            event.preventDefault();
            if (name.trim() === "" || voice === UNBOUND) return;
            void change(name.trim(), voice).then(() => {
              setName("");
              setVoice(UNBOUND);
            });
          }}
        >
          <Field label={t("agents.newName")} description={t("agents.newNameHint")}>
            {(control) => (
              <Input
                {...control}
                value={name}
                maxLength={200}
                onChange={(event) => {
                  setName(event.target.value);
                }}
              />
            )}
          </Field>
          <Field label={t("agents.voice")}>
            {(control) => (
              <Select
                {...control}
                options={options}
                value={voice}
                onChange={(event) => {
                  setVoice(event.target.value);
                }}
              />
            )}
          </Field>
          <Button
            type="submit"
            variant="primary"
            disabled={name.trim() === "" || voice === UNBOUND}
          >
            {t("agents.bind")}
          </Button>
        </form>

        <div role="status" aria-live="polite">
          {error === null ? null : <p className={styles.error}>{error}</p>}
        </div>
      </div>
    </Panel>
  );
}
