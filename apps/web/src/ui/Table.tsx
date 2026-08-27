import type { ReactNode } from "react";

import { cx } from "./cx";
import styles from "./Table.module.css";

export type SortDirection = "ascending" | "descending";

export interface TableColumn<T> {
  readonly id: string;
  readonly header: string;
  readonly cell: (row: T) => ReactNode;
  readonly sortable?: boolean;
  readonly align?: "start" | "end";
  /** Marks the column whose cell identifies the row. */
  readonly rowHeader?: boolean;
}

export interface TableSort {
  readonly columnId: string;
  readonly direction: SortDirection;
}

export interface TableProps<T> {
  /**
   * Describes the table's contents. Rendered as a `<caption>`, which is the
   * table's accessible name and how a screen-reader user decides whether to
   * enter it at all.
   */
  caption: string;
  columns: readonly TableColumn<T>[];
  rows: readonly T[];
  getRowId: (row: T) => string;
  sort?: TableSort;
  onSortChange?: (sort: TableSort) => void;
  /** Shown in place of the body when there are no rows. */
  emptyState?: ReactNode;
}

export function Table<T>({
  caption,
  columns,
  rows,
  getRowId,
  sort,
  onSortChange,
  emptyState,
}: TableProps<T>): React.JSX.Element {
  const toggle = (columnId: string): void => {
    if (onSortChange === undefined) return;
    const direction: SortDirection =
      sort?.columnId === columnId && sort.direction === "ascending"
        ? "descending"
        : "ascending";
    onSortChange({ columnId, direction });
  };

  return (
    <table className={styles.table}>
      <caption className={styles.caption}>{caption}</caption>
      <thead>
        <tr>
          {columns.map((column) => {
            const sorted = sort?.columnId === column.id;
            const sortable = column.sortable === true && onSortChange !== undefined;

            return (
              <th
                key={column.id}
                scope="col"
                /*
                 * aria-sort goes on every sortable column, "none" included.
                 * Setting it only on the sorted one leaves the others looking
                 * unsortable to a screen reader, so the user never learns the
                 * option exists.
                 */
                aria-sort={sortable ? (sorted ? sort.direction : "none") : undefined}
                className={cx(styles.th, column.align === "end" && styles.end)}
              >
                {sortable ? (
                  <button
                    type="button"
                    className={styles.sortButton}
                    onClick={() => { toggle(column.id); }}
                  >
                    {column.header}
                    <span className={styles.sortIcon} aria-hidden="true">
                      {sorted ? (sort.direction === "ascending" ? "↑" : "↓") : "↕"}
                    </span>
                  </button>
                ) : (
                  column.header
                )}
              </th>
            );
          })}
        </tr>
      </thead>

      <tbody>
        {rows.length === 0 ? (
          <tr>
            <td colSpan={columns.length} className={styles.empty}>
              {emptyState}
            </td>
          </tr>
        ) : (
          rows.map((row) => (
            <tr key={getRowId(row)}>
              {columns.map((column) =>
                column.rowHeader === true ? (
                  // scope="row" lets a screen reader announce which row a cell
                  // belongs to while navigating across it.
                  <th key={column.id} scope="row" className={styles.rowHeader}>
                    {column.cell(row)}
                  </th>
                ) : (
                  <td
                    key={column.id}
                    className={cx(styles.td, column.align === "end" && styles.end)}
                  >
                    {column.cell(row)}
                  </td>
                ),
              )}
            </tr>
          ))
        )}
      </tbody>
    </table>
  );
}
