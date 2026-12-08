import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import {
  CONSENT_CLASSES,
  api,
  requiresReference,
  type ConsentClass,
  type ModelEntry,
  type VoiceProfile,
} from "@/api/voices";
import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Dialog } from "@/ui/Dialog";
import { Field } from "@/ui/Field";
import { Input } from "@/ui/Input";
import { Panel } from "@/ui/Panel";
import { Select } from "@/ui/Select";
import { Table, type TableColumn } from "@/ui/Table";

import styles from "./Voices.module.css";

/**
 * Voice profiles, each carrying its consent record.
 *
 * Spec §6.1 says the consent class is "shown on every card". Here that means
 * a column in the table and a required field in the create form -- there is no
 * path through this UI that produces a profile without one, matching the API
 * and the database constraint behind it.
 */
export function Voices(): React.JSX.Element {
  const { t } = useTranslation();
  const [profiles, setProfiles] = useState<VoiceProfile[] | null>(null);
  const [models, setModels] = useState<ModelEntry[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const [reloads, setReloads] = useState(0);
  const refresh = useCallback(() => {
    setReloads((count) => count + 1);
  }, []);

  useEffect(() => {
    // An AbortController rather than a boolean flag: TypeScript narrows a
    // `let cancelled = false` to the literal `false`, because it cannot see
    // the cleanup closure mutating it, and the guard then reads as dead code.
    // The signal is also the right thing to hand to fetch when these calls
    // learn to take one.
    const controller = new AbortController();

    void (async (): Promise<void> => {
      const [voices, catalog] = await Promise.all([
        api.listVoices(),
        api.listModels(),
      ]);
      // An unmounted component, or a second load that overtook the first.
      if (controller.signal.aborted) return;

      if (voices.ok) setProfiles(voices.value);
      else setError(voices.message);
      if (catalog.ok) setModels(catalog.value);
    })();

    return () => {
      controller.abort();
    };
  }, [reloads]);

  const columns: TableColumn<VoiceProfile>[] = [
    {
      id: "name",
      header: t("voices.name"),
      cell: (row) => row.name,
      rowHeader: true,
    },
    {
      id: "voice",
      header: t("voices.voice"),
      cell: (row) => <code>{row.engine_voice_id}</code>,
    },
    {
      id: "consent",
      header: t("voices.consent"),
      // Never colour alone (gap G9): the badge carries the label as text.
      // An imported voice says so beside its class (ADR-030): the class is
      // the exporter's record, not something this user asserted.
      cell: (row) => (
        <span className={styles.consent}>
          <Badge tone={row.consent_class === "own_voice" ? "accent" : "neutral"}>
            {t(`consent.${row.consent_class}` as "consent.synthetic")}
          </Badge>
          {row.imported_from ? (
            <Badge tone="warning">
              {t("voices.imported", { source: row.imported_from })}
            </Badge>
          ) : null}
        </span>
      ),
    },
    {
      id: "reference",
      header: t("voices.reference"),
      cell: (row) => row.consent_reference ?? "—",
    },
  ];

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1>{t("nav.voices")}</h1>
        <Button
          variant="primary"
          onClick={() => {
            setCreating(true);
          }}
        >
          {t("voices.create")}
        </Button>
      </header>

      {error === null ? null : (
        <Panel>
          <p role="alert">{error}</p>
        </Panel>
      )}

      <Panel flush>
        <div className={styles.tableWrap}>
          <Table
            caption={t("voices.caption")}
            columns={columns}
            rows={profiles ?? []}
            getRowId={(row) => row.id}
            emptyState={
              profiles === null ? t("common.loading") : t("voices.empty")
            }
          />
        </div>
      </Panel>

      <CreateVoiceDialog
        open={creating}
        models={models}
        onClose={() => {
          setCreating(false);
        }}
        onCreated={() => {
          setCreating(false);
          refresh();
        }}
      />
    </div>
  );
}

function CreateVoiceDialog({
  open,
  models,
  onClose,
  onCreated,
}: {
  open: boolean;
  models: readonly ModelEntry[];
  onClose: () => void;
  onCreated: () => void;
}): React.JSX.Element {
  const { t } = useTranslation();
  const [name, setName] = useState("");
  const [voice, setVoice] = useState("");
  const [consent, setConsent] = useState<ConsentClass>("synthetic");
  const [reference, setReference] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  /*
   * Derived rather than stored. A useState initializer runs once, and this
   * dialog is constructed before the model list has loaded -- so seeding the
   * state from models[0] left the selection permanently empty and the save
   * button permanently disabled, with nothing on screen explaining why.
   */
  const effectiveVoice =
    voice !== "" && models.some((model) => model.key === voice)
      ? voice
      : (models[0]?.key ?? "");

  const needsReference = requiresReference(consent);
  const referenceMissing = needsReference && reference.trim() === "";

  const submit = async (): Promise<void> => {
    setBusy(true);
    setError(null);
    const result = await api.createVoice({
      name: name.trim(),
      engine_id: "piper",
      engine_voice_id: effectiveVoice,
      consent_class: consent,
      consent_reference: reference.trim() === "" ? undefined : reference.trim(),
    });
    setBusy(false);

    if (result.ok) {
      setName("");
      setReference("");
      onCreated();
    } else {
      setError(result.message);
    }
  };

  return (
    <Dialog
      open={open}
      onClose={onClose}
      title={t("voices.create")}
      description={t("voices.createHint")}
      footer={
        <>
          <Button onClick={onClose}>{t("action.cancel")}</Button>
          <Button
            variant="primary"
            loading={busy}
            disabled={name.trim() === "" || effectiveVoice === "" || referenceMissing}
            onClick={() => {
              void submit();
            }}
          >
            {t("action.save")}
          </Button>
        </>
      }
    >
      <div className={styles.form}>
        <Field label={t("voices.name")} required>
          {(control) => (
            <Input
              {...control}
              block
              value={name}
              onChange={(event) => {
                setName(event.target.value);
              }}
            />
          )}
        </Field>

        <Field label={t("voices.voice")} description={t("voices.voiceHint")}>
          {(control) => (
            <Select
              {...control}
              block
              value={effectiveVoice}
              options={models.map((model) => ({
                value: model.key,
                label: `${model.display_name}${model.installed ? "" : ` — ${t("voices.notInstalled")}`}`,
              }))}
              onChange={(event) => {
                setVoice(event.target.value);
              }}
            />
          )}
        </Field>

        <Field
          label={t("voices.consent")}
          description={t("voices.consentHint")}
          required
        >
          {(control) => (
            <Select<ConsentClass>
              {...control}
              block
              value={consent}
              options={CONSENT_CLASSES.map((value) => ({
                value,
                label: t(`consent.${value}` as "consent.synthetic"),
              }))}
              onChange={(event) => {
                setConsent(event.target.value as ConsentClass);
              }}
            />
          )}
        </Field>

        {/*
          Shown only for the classes that need it, and required when shown.
          A claim about an external document with nothing pointing at it is an
          assertion rather than a record -- the same rule the API and the
          database enforce.
        */}
        {needsReference ? (
          <Field
            label={t("voices.reference")}
            description={t("voices.referenceHint")}
            required
            {...(referenceMissing && reference !== ""
              ? { error: t("voices.referenceRequired") }
              : {})}
          >
            {(control) => (
              <Input
                {...control}
                block
                value={reference}
                onChange={(event) => {
                  setReference(event.target.value);
                }}
              />
            )}
          </Field>
        ) : null}

        {error === null ? null : (
          <p role="alert" className={styles.error}>
            {error}
          </p>
        )}
      </div>
    </Dialog>
  );
}
