/**
 * Batch 5 primitives: Table and Waveform.
 *
 * Table is about table semantics, which screen readers rely on heavily and
 * which are easy to lose when a table is built from divs. Waveform is about
 * making a canvas -- invisible to assistive technology by default -- both
 * announced and operable by keyboard.
 */

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Table, type TableColumn, type TableSort } from "@/ui/Table";
import { Waveform } from "@/ui/Waveform";
import { synthesizeSweep } from "@/ui/waveform/synth";

interface Voice {
  id: string;
  name: string;
  language: string;
  takes: number;
}

const VOICES: Voice[] = [
  { id: "a", name: "Narrator", language: "en", takes: 12 },
  { id: "b", name: "Alice", language: "de", takes: 3 },
];

const COLUMNS: TableColumn<Voice>[] = [
  { id: "name", header: "Name", cell: (row) => row.name, sortable: true, rowHeader: true },
  { id: "language", header: "Language", cell: (row) => row.language },
  {
    id: "takes",
    header: "Takes",
    cell: (row) => row.takes,
    sortable: true,
    align: "end",
  },
];

function SortableTable(): React.JSX.Element {
  const [sort, setSort] = useState<TableSort>({
    columnId: "name",
    direction: "ascending",
  });
  return (
    <Table
      caption="Voice profiles"
      columns={COLUMNS}
      rows={VOICES}
      getRowId={(row) => row.id}
      sort={sort}
      onSortChange={setSort}
    />
  );
}

describe("Table", () => {
  it("is named by its caption", () => {
    /**
     * The caption is the table's accessible name, and is how a screen-reader
     * user decides whether to enter the table at all.
     */
    render(<SortableTable />);
    expect(screen.getByRole("table", { name: "Voice profiles" })).toBeInTheDocument();
  });

  it("renders a row per record", () => {
    render(<SortableTable />);
    // Plus the header row.
    expect(screen.getAllByRole("row")).toHaveLength(VOICES.length + 1);
  });

  it("marks the identifying cell as a row header", () => {
    // scope="row" is what lets a screen reader say which row a cell is in
    // while the user navigates across it.
    render(<SortableTable />);
    expect(screen.getByRole("rowheader", { name: "Narrator" })).toBeInTheDocument();
  });

  it("marks unsorted sortable columns as sortable, not as absent", () => {
    /**
     * aria-sort="none" on the other sortable columns. Setting aria-sort only on
     * the active one leaves the rest looking unsortable, so the user never
     * discovers the option.
     */
    render(<SortableTable />);
    expect(screen.getByRole("columnheader", { name: /Takes/ })).toHaveAttribute(
      "aria-sort",
      "none",
    );
  });

  it("reports the active sort direction", () => {
    render(<SortableTable />);
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
  });

  it("omits aria-sort entirely on non-sortable columns", () => {
    render(<SortableTable />);
    expect(
      screen.getByRole("columnheader", { name: "Language" }),
    ).not.toHaveAttribute("aria-sort");
  });

  it("toggles direction when the same column is clicked again", async () => {
    render(<SortableTable />);
    await userEvent.click(screen.getByRole("button", { name: /Name/ }));
    expect(screen.getByRole("columnheader", { name: /Name/ })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
  });

  it("starts a new column ascending", async () => {
    render(<SortableTable />);
    await userEvent.click(screen.getByRole("button", { name: /Takes/ }));
    expect(screen.getByRole("columnheader", { name: /Takes/ })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
  });

  it("sorts from the keyboard, because the header is a real button", async () => {
    const onSortChange = vi.fn();
    render(
      <Table
        caption="Voice profiles"
        columns={COLUMNS}
        rows={VOICES}
        getRowId={(row) => row.id}
        sort={{ columnId: "name", direction: "ascending" }}
        onSortChange={onSortChange}
      />,
    );
    screen.getByRole("button", { name: /Takes/ }).focus();
    await userEvent.keyboard("{Enter}");
    expect(onSortChange).toHaveBeenCalledWith({
      columnId: "takes",
      direction: "ascending",
    });
  });

  it("renders headers as plain text when sorting is unavailable", () => {
    render(
      <Table
        caption="Voice profiles"
        columns={COLUMNS}
        rows={VOICES}
        getRowId={(row) => row.id}
      />,
    );
    // No onSortChange means no interaction: a button that does nothing is worse
    // than no button.
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("shows an empty state spanning the full width", () => {
    render(
      <Table
        caption="Voice profiles"
        columns={COLUMNS}
        rows={[]}
        getRowId={(row: Voice) => row.id}
        emptyState="No voices yet."
      />,
    );
    expect(screen.getByText("No voices yet.")).toBeInTheDocument();
    expect(screen.getByRole("cell")).toHaveAttribute("colspan", "3");
  });
});

const SAMPLES = synthesizeSweep({ duration: 3, sampleRate: 2000 });

function ScrubbableWaveform(): React.JSX.Element {
  const [position, setPosition] = useState(1);
  return (
    <Waveform
      samples={SAMPLES}
      duration={3}
      position={position}
      onSeek={setPosition}
      label="Reference clip"
    />
  );
}

describe("Waveform", () => {
  it("announces the canvas as an image with its duration", () => {
    /**
     * A canvas is invisible to assistive technology by default. Without this it
     * is skipped in silence, and the user has no idea a waveform is there.
     */
    render(<ScrubbableWaveform />);
    expect(
      screen.getByRole("img", { name: "Reference clip, 0:03.0" }),
    ).toBeInTheDocument();
  });

  it("exposes the playhead as a slider with a spoken timecode", () => {
    render(<ScrubbableWaveform />);
    const playhead = screen.getByRole("slider", { name: "Reference clip" });
    expect(playhead).toHaveAttribute("aria-valuetext", "0:01.0 of 0:03.0");
    expect(playhead).toHaveAttribute("aria-valuemin", "0");
    expect(playhead).toHaveAttribute("aria-valuemax", "3");
  });

  it("scrubs with the arrow keys", async () => {
    render(<ScrubbableWaveform />);
    const playhead = screen.getByRole("slider");
    playhead.focus();

    await userEvent.keyboard("{ArrowRight}");
    expect(playhead).toHaveAttribute("aria-valuetext", "0:01.1 of 0:03.0");

    await userEvent.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(playhead).toHaveAttribute("aria-valuetext", "0:00.9 of 0:03.0");
  });

  it("moves in larger steps with Shift", async () => {
    render(<ScrubbableWaveform />);
    const playhead = screen.getByRole("slider");
    playhead.focus();

    await userEvent.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(playhead).toHaveAttribute("aria-valuetext", "0:02.0 of 0:03.0");
  });

  it("jumps to the ends with Home and End", async () => {
    render(<ScrubbableWaveform />);
    const playhead = screen.getByRole("slider");
    playhead.focus();

    await userEvent.keyboard("{End}");
    expect(playhead).toHaveAttribute("aria-valuenow", "3");

    await userEvent.keyboard("{Home}");
    expect(playhead).toHaveAttribute("aria-valuenow", "0");
  });

  it("clamps at the bounds rather than running past them", async () => {
    render(<ScrubbableWaveform />);
    const playhead = screen.getByRole("slider");
    playhead.focus();

    await userEvent.keyboard("{Home}{ArrowLeft}{ArrowLeft}");
    expect(playhead).toHaveAttribute("aria-valuenow", "0");

    await userEvent.keyboard("{End}{ArrowRight}{ArrowRight}");
    expect(playhead).toHaveAttribute("aria-valuenow", "3");
  });

  it("is not focusable when seeking is unavailable", () => {
    // A focus stop that does nothing wastes a keyboard user's time.
    render(<Waveform samples={SAMPLES} duration={3} label="Reference clip" />);
    expect(screen.getByRole("slider")).toHaveAttribute("tabindex", "-1");
  });

  it("does not crash without a canvas 2d context", () => {
    // jsdom provides none. The component must degrade rather than throw, which
    // is also what happens in a browser that refuses a context under memory
    // pressure.
    expect(() => render(<ScrubbableWaveform />)).not.toThrow();
  });
});
