import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

import { api, type DetectionResult, type ModelEntry } from "@/api/voices";
import { Badge } from "@/ui/Badge";
import { Field } from "@/ui/Field";
import { Panel } from "@/ui/Panel";
import { Table, type TableColumn } from "@/ui/Table";

import styles from "./Settings.module.css";
import { AgentsPanel } from "./settings/AgentsPanel";
import { SharingPanel } from "./settings/SharingPanel";

/**
 * Models, disk usage, sharing, agent voices, and the watermark detector.
 *
 * The detector lives here rather than on a route of its own because spec §6.3
 * asks for it to be available, not prominent -- someone checking a file has
 * come looking for it.
 */
export function Settings(): React.JSX.Element {
  const { t } = useTranslation();
  const [models, setModels] = useState<ModelEntry[]>([]);
  const [disk, setDisk] = useState<{ total_bytes: number } | null>(null);

  useEffect(() => {
    void (async (): Promise<void> => {
      const [catalog, usage] = await Promise.all([api.listModels(), api.diskUsage()]);
      if (catalog.ok) setModels(catalog.value);
      if (usage.ok) setDisk(usage.value);
    })();
  }, []);

  const columns: TableColumn<ModelEntry>[] = [
    {
      id: "name",
      header: t("settings.model"),
      cell: (row) => row.display_name,
      rowHeader: true,
    },
    {
      id: "size",
      header: t("settings.size"),
      cell: (row) => `${(row.size_bytes / 1_000_000).toFixed(1)} MB`,
      align: "end",
    },
    // Spec §5: the model's own licence, shown rather than assumed from the
    // engine's. A Piper voice is not GPL merely because Piper is.
    { id: "license", header: t("settings.license"), cell: (row) => row.license },
    {
      id: "installed",
      header: t("settings.installed"),
      cell: (row) => (
        <Badge tone={row.installed ? "success" : "neutral"}>
          {row.installed ? t("common.yes") : t("common.no")}
        </Badge>
      ),
    },
  ];

  return (
    <div className={styles.page}>
      <h1>{t("nav.settings")}</h1>

      <Panel
        title={t("settings.models")}
        actions={
          disk === null ? null : (
            <Badge>{`${(disk.total_bytes / 1_000_000).toFixed(1)} MB`}</Badge>
          )
        }
        flush
      >
        <div className={styles.tableWrap}>
          <Table
            caption={t("settings.modelsCaption")}
            columns={columns}
            rows={models}
            getRowId={(row) => `${row.engine_id}/${row.key}`}
            emptyState={t("common.loading")}
          />
        </div>
      </Panel>

      <SharingPanel />
      <AgentsPanel />
      <DetectorPanel />
    </div>
  );
}

function DetectorPanel(): React.JSX.Element {
  const { t } = useTranslation();
  const [result, setResult] = useState<DetectionResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const check = async (file: File): Promise<void> => {
    setBusy(true);
    setError(null);
    setResult(null);
    const response = await api.detect(file);
    setBusy(false);

    if (response.ok) setResult(response.value);
    else setError(response.message);
  };

  return (
    <Panel title={t("detect.title")}>
      <div className={styles.detector}>
        <p className={styles.note}>{t("detect.description")}</p>
        {/*
          The caveat sits with the description rather than with the result.
          ADR-009 is explicit that absence is not evidence, and a limitation
          shown only after an answer is shown only once the reader has already
          formed a conclusion.
        */}
        <p className={styles.note}>{t("detect.caveat")}</p>

        <Field label={t("detect.file")}>
          {(control) => (
            <input
              {...control}
              type="file"
              accept="audio/wav,.wav"
              disabled={busy}
              onChange={(event) => {
                const file = event.target.files?.[0];
                if (file !== undefined) void check(file);
              }}
            />
          )}
        </Field>

        {/*
          Announced when it arrives: a result that appears silently is one a
          screen-reader user has to go looking for.
        */}
        <div role="status" aria-live="polite">
          {busy ? <p>{t("detect.checking")}</p> : null}

          {error === null ? null : <p className={styles.error}>{error}</p>}

          {result === null ? null : (
            <div className={styles.result}>
              <Badge
                tone={
                  result.inconclusive
                    ? "neutral"
                    : result.detected
                      ? "success"
                      : "warning"
                }
              >
                {result.inconclusive
                  ? t("detect.inconclusive")
                  : result.detected
                    ? t("detect.found")
                    : t("detect.notFound")}
              </Badge>
              {/*
                The confidence is shown, not hidden behind the verdict. ADR-009
                is explicit that this detector reports a score against a
                threshold and not a certainty, and presenting only yes/no would
                claim more than the method supports.
              */}
              <p className={styles.note}>
                {t("detect.confidence", {
                  confidence: result.confidence.toFixed(4),
                  threshold: result.threshold.toFixed(3),
                })}
              </p>
            </div>
          )}
        </div>
      </div>
    </Panel>
  );
}
