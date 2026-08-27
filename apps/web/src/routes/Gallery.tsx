import { useState } from "react";
import { useTranslation } from "react-i18next";

import { Badge } from "@/ui/Badge";
import { Button } from "@/ui/Button";
import { Dialog } from "@/ui/Dialog";
import { Field } from "@/ui/Field";
import { Input } from "@/ui/Input";
import { Menu } from "@/ui/Menu";
import { Panel } from "@/ui/Panel";
import { Progress } from "@/ui/Progress";
import { Segmented } from "@/ui/Segmented";
import { Select } from "@/ui/Select";
import { Slider } from "@/ui/Slider";
import { Table, type TableColumn, type TableSort } from "@/ui/Table";
import { Tabs } from "@/ui/Tabs";
import { Tooltip } from "@/ui/Tooltip";
import { Waveform } from "@/ui/Waveform";
import { synthesizeSweep } from "@/ui/waveform/synth";

import styles from "./Gallery.module.css";

/**
 * Every primitive, in every state.
 *
 * Per ADR-005 this is a route rather than a Storybook build, so the
 * accessibility audit runs against the same bundle users receive. The
 * consequence recorded there is that states must be enumerated explicitly --
 * there is no controls panel to poke at. That is a feature: what is audited is
 * visible in a diff.
 */

const SAMPLES = synthesizeSweep({ duration: 4, sampleRate: 4000 });

interface Row {
  id: string;
  name: string;
  engine: string;
  takes: number;
}

const ROWS: Row[] = [
  { id: "1", name: "Narrator", engine: "onnx-tts", takes: 12 },
  { id: "2", name: "Alice", engine: "onnx-tts", takes: 3 },
  { id: "3", name: "Bulletin", engine: "whisper-cpp", takes: 41 },
];

const COLUMNS: TableColumn<Row>[] = [
  { id: "name", header: "Name", cell: (row) => row.name, sortable: true, rowHeader: true },
  { id: "engine", header: "Engine", cell: (row) => <code>{row.engine}</code> },
  { id: "takes", header: "Takes", cell: (row) => row.takes, sortable: true, align: "end" },
];

export function Gallery(): React.JSX.Element {
  const { t } = useTranslation();

  const [tab, setTab] = useState("source");
  const [segment, setSegment] = useState<"all" | "starred" | "flagged">("all");
  const [rate, setRate] = useState(100);
  const [position, setPosition] = useState(1.2);
  const [dialogOpen, setDialogOpen] = useState(false);
  const [sort, setSort] = useState<TableSort>({ columnId: "name", direction: "ascending" });
  const [text, setText] = useState("");

  return (
    <div className={styles.gallery}>
      <header className={styles.intro}>
        <h1>{t("gallery.title")}</h1>
        <p>{t("gallery.description")}</p>
      </header>

      <Panel title="Button" actions={<Badge>{t("gallery.stateCount", { count: 11 })}</Badge>}>
        <div className={styles.row}>
          <Button variant="primary">Primary</Button>
          <Button variant="secondary">Secondary</Button>
          <Button variant="ghost">Ghost</Button>
          <Button variant="danger">Danger</Button>
        </div>
        <div className={styles.row}>
          <Button size="sm">Small</Button>
          <Button size="md">Medium</Button>
          <Button size="lg">Large</Button>
        </div>
        <div className={styles.row}>
          <Button disabled>Disabled</Button>
          <Button loading>Loading</Button>
          <Button iconOnly aria-label="More actions">
            <span aria-hidden="true">⋯</span>
          </Button>
          <Tooltip content="Regenerates this segment and its two crossfade neighbours">
            <Button variant="secondary">With tooltip</Button>
          </Tooltip>
        </div>
      </Panel>

      <Panel title="Badge">
        <div className={styles.row}>
          <Badge>Neutral</Badge>
          <Badge tone="accent">Accent</Badge>
          <Badge tone="success" dot>
            Complete
          </Badge>
          <Badge tone="warning" dot>
            Needs review
          </Badge>
          <Badge tone="danger" dot>
            Failed
          </Badge>
        </div>
      </Panel>

      <Panel title="Progress">
        <div className={styles.stack}>
          <Progress value={0} label="Queued" showValue />
          <Progress value={0.37} label="Downloading model" showValue />
          <Progress value={1} label="Complete" showValue />
          <Progress label="Preparing, duration unknown" showValue />
          <Progress value={0.6} label="Thin variant" size="sm" />
        </div>
      </Panel>

      <Panel title="Form controls">
        <div className={styles.stack}>
          <Field label="Voice name" description="Shown on the voice card." required>
            {(control) => (
              <Input
                {...control}
                block
                placeholder="Narrator"
                value={text}
                onChange={(event) => { setText(event.target.value); }}
              />
            )}
          </Field>

          <Field label="Taken name" error="A voice with this name already exists.">
            {(control) => <Input {...control} block defaultValue="Narrator" />}
          </Field>

          <Field label="Disabled field">
            {(control) => <Input {...control} block disabled value="Locked" readOnly />}
          </Field>

          <Field label="Engine" description="Only installed engines are listed.">
            {(control) => (
              <Select
                {...control}
                block
                defaultValue="onnx"
                options={[
                  { value: "onnx", label: "ONNX Runtime (CPU)" },
                  { value: "gguf", label: "GGUF (CPU)" },
                  { value: "cuda", label: "CUDA (not installed)", disabled: true },
                ]}
              />
            )}
          </Field>

          <Field label="Speech rate" description="Relative to the source timing.">
            {(control) => (
              <Slider
                {...control}
                min={50}
                max={200}
                step={5}
                value={rate}
                valueText={`${String(rate)} percent`}
                showValue
                onChange={(event) => { setRate(Number(event.target.value)); }}
              />
            )}
          </Field>
        </div>
      </Panel>

      <Panel title="Tabs">
        <Tabs
          label="Translation columns"
          activeId={tab}
          onChange={setTab}
          tabs={[
            { id: "source", label: "Source" },
            { id: "literal", label: "Literal" },
            { id: "adapted", label: "Adapted" },
            { id: "notes", label: "Notes", disabled: true },
          ]}
        >
          <p>Panel content for the {tab} tab.</p>
        </Tabs>
      </Panel>

      <Panel title="Segmented and Menu">
        <div className={styles.row}>
          <Segmented
            label="Take filter"
            value={segment}
            onChange={setSegment}
            options={[
              { value: "all", label: "All" },
              { value: "starred", label: "Starred" },
              { value: "flagged", label: "Flagged" },
            ]}
          />
          <Menu
            label="Segment actions"
            items={[
              { id: "regen", label: "Regenerate", onSelect: () => undefined },
              { id: "dup", label: "Duplicate", onSelect: () => undefined, disabled: true },
              {
                id: "del",
                label: "Delete take",
                onSelect: () => undefined,
                destructive: true,
              },
            ]}
          >
            Actions
          </Menu>
        </div>
      </Panel>

      <Panel title="Dialog">
        <Button variant="secondary" onClick={() => { setDialogOpen(true); }}>
          Open dialog
        </Button>
        <Dialog
          open={dialogOpen}
          onClose={() => { setDialogOpen(false); }}
          title="Delete voice profile"
          description="This removes the profile, its consent record, and every take."
          footer={
            <>
              <Button onClick={() => { setDialogOpen(false); }}>Cancel</Button>
              <Button variant="danger" onClick={() => { setDialogOpen(false); }}>
                Delete
              </Button>
            </>
          }
        >
          <p>Nothing here is recoverable once deleted.</p>
        </Dialog>
      </Panel>

      <Panel title="Table" flush>
        <div className={styles.tableWrap}>
          <Table
            caption="Voice profiles and their take counts"
            columns={COLUMNS}
            rows={ROWS}
            getRowId={(row) => row.id}
            sort={sort}
            onSortChange={setSort}
          />
        </div>
      </Panel>

      <Panel title="Waveform">
        <Waveform
          samples={SAMPLES}
          duration={4}
          position={position}
          onSeek={setPosition}
          label="Synthetic reference clip"
        />
      </Panel>
    </div>
  );
}
