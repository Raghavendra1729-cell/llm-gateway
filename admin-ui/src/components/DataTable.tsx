import { Fragment, type ReactNode } from "react";

export type Column<T> = {
  header: string;
  cell: (row: T) => ReactNode;
  align?: "right";
  hideHeader?: boolean;
  hideOnPhone?: boolean;
};

type Props<T> = {
  columns: Column<T>[];
  rows: T[];
  rowKey: (row: T) => string | number;
  onRowClick?: (row: T) => void;
  rowLabel?: (row: T) => string;
  selectedKey?: string | number;
  expandedRow?: (row: T) => ReactNode;
  newKeys?: Set<string | number>;
};

const rowBorder = "border-b border-rule last:border-0";

export function DataTable<T>({ columns, rows, rowKey, onRowClick, rowLabel, selectedKey, expandedRow, newKeys }: Props<T>) {
  return (
    <div className="relative overflow-x-auto rounded-md border border-rule bg-panel">
      <table className="w-full border-collapse text-left">
        <thead>
          <tr className="border-b border-rule">
            {columns.map((column, index) => (
              <th
                key={index}
                scope="col"
                className={`h-8 whitespace-nowrap bg-bg px-2 text-xs md:px-3 font-medium text-ink-2 ${column.align === "right" ? "text-right" : ""} ${column.hideOnPhone ? "max-md:hidden" : ""}`}
              >
                {column.hideHeader ? <span className="sr-only">{column.header}</span> : column.header}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const key = rowKey(row);
            const selected = key === selectedKey;
            const expanded = expandedRow?.(row);
            const isNew = newKeys?.has(key) ?? false;
            const state = selected
              ? "bg-accent-soft [&>td:first-child]:shadow-[inset_2px_0_0_var(--color-accent)]"
              : onRowClick
                ? "hover:bg-row-hover"
                : "";
            return (
              <Fragment key={key}>
                <tr
                  className={`${expanded ? "border-b border-rule" : rowBorder} ${onRowClick ? "cursor-pointer" : ""} ${state} ${isNew ? "row-new" : ""}`}
                  data-new={isNew ? "" : undefined}
                  onClick={onRowClick && (() => onRowClick(row))}
                >
                  {columns.map((column, index) => (
                    <td key={index} className={`px-2 py-2 text-sm md:px-3 ${column.align === "right" ? "whitespace-nowrap text-right" : ""} ${column.hideOnPhone ? "max-md:hidden" : ""}`}>
                      {index === 0 && onRowClick ? (
                        <button
                          type="button"
                          aria-current={selected ? "true" : undefined}
                          className="text-left text-ink underline-offset-2 hover:text-accent hover:underline"
                        >
                          {column.cell(row)}
                          <span className="sr-only">{rowLabel?.(row)}</span>
                        </button>
                      ) : (
                        column.cell(row)
                      )}
                    </td>
                  ))}
                </tr>
                {expanded && (
                  <tr className={`bg-bg ${rowBorder}`}>
                    <td colSpan={columns.length} className="px-2 py-3 text-sm md:px-3">
                      {/* On a phone the table can be wider than the screen. This part stays in view. */}
                      <div className="max-md:sticky max-md:left-2 max-md:w-[calc(100vw-3.25rem)]">{expanded}</div>
                    </td>
                  </tr>
                )}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
