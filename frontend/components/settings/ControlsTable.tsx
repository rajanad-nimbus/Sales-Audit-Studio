import { DataTable } from '@/components/ui';
import type { Column } from '@/components/ui';
import type { ReactNode } from 'react';

type ControlsTableProps = {
  headers: string[];
  rows: ReactNode[][];
  rowKeys?: string[];
  widths?: string[];
  emptyTitle?: string;
  emptyHint?: string;
};

export default function ControlsTable({
  headers,
  rows,
  rowKeys,
  widths,
  emptyTitle = 'No records configured.',
  emptyHint,
}: ControlsTableProps) {
  const tableRows = rows.map((cells, index) => ({
    id: rowKeys?.[index] ?? (String(cells[0]) || `row-${index}`),
    cells,
  }));
  const columns: Column<(typeof tableRows)[number]>[] = headers.map((header, i) => ({
    key: header,
    header,
    width: widths?.[i],
    render: (row) => row.cells[i],
  }));
  return (
    <div className="mt-md">
      <DataTable
        className="audit-controls-table"
        columns={columns}
        rows={tableRows}
        rowKey={(row) => row.id}
        emptyTitle={emptyTitle}
        emptyHint={emptyHint}
      />
    </div>
  );
}
