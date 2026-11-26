import { fireEvent, render, screen, within } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { DataTable } from './DataTable';

const downloadCsvMock = vi.hoisted(() => vi.fn());
vi.mock('@/lib/csv', () => ({ downloadCsv: downloadCsvMock }));

it('keeps headings, sorting, and footer available when no rows match', () => {
  const sort = vi.fn();
  render(
    <DataTable<{ id: string }>
      columns={[{ key: 'id', header: 'Case', render: (row) => row.id, sortKey: 'id' }]}
      rows={[]}
      rowKey={(row) => row.id}
      onSort={sort}
      sort={{ key: 'id', dir: 'desc' }}
      emptyTitle="No matching cases"
      emptyHint={<p>Try changing your filters.</p>}
      footer={<button>Previous page</button>}
    />
  );
  expect(screen.getByRole('columnheader')).toHaveAttribute('aria-sort', 'descending');
  fireEvent.click(screen.getByRole('button', { name: 'Case' }));
  expect(sort).toHaveBeenCalledWith('id');
  expect(screen.getByText('No matching cases')).toBeInTheDocument();
  const scroller = screen.getByRole('region', { name: 'Table results' });
  expect(scroller).toHaveAttribute('tabindex', '0');
  expect(within(scroller).queryByRole('button', { name: 'Previous page' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Previous page' })).toBeInTheDocument();
});

it('keeps table filters visible without a redundant zero-row counter', () => {
  render(
    <DataTable<{ id: string }>
      rows={[]}
      rowKey={(row) => row.id}
      csvFileName="stores.csv"
      columns={[
        {
          key: 'id',
          header: 'Store',
          render: (row) => row.id,
          csvValue: (row) => row.id,
        },
      ]}
      toolbar={<button>By store</button>}
      emptyTitle="No cash declarations in this range"
    />
  );

  expect(screen.getByRole('button', { name: 'By store' })).toBeInTheDocument();
  expect(screen.getByText('No cash declarations in this range')).toBeInTheDocument();
  expect(screen.queryByText('0 visible rows')).not.toBeInTheDocument();
  expect(
    screen.queryByRole('button', { name: 'Download CSV of 0 visible rows' })
  ).not.toBeInTheDocument();
});

it('keeps a detailed CSV schema when visible columns group fields for review', () => {
  const row = { id: 'case-1', transactionId: 'tx-1', severity: 'High' };
  render(
    <DataTable
      columns={[
        { key: 'finding', header: 'Finding', render: (item) => `${item.severity} · ${item.id}` },
      ]}
      csvColumns={[
        {
          key: 'id',
          header: 'Case ID',
          csvValue: (item) => item.id,
        },
        {
          key: 'transactionId',
          header: 'Transaction ID',
          csvValue: (item) => item.transactionId,
        },
        {
          key: 'severity',
          header: 'Severity',
          csvValue: (item) => item.severity,
        },
      ]}
      rows={[row]}
      rowKey={(item) => item.id}
      csvFileName="cases.csv"
    />
  );

  expect(screen.getByRole('columnheader', { name: 'Finding' })).toBeInTheDocument();
  expect(screen.queryByRole('columnheader', { name: 'Transaction ID' })).not.toBeInTheDocument();
  expect(screen.getByRole('row', { name: /High · case-1/ })).toHaveAttribute(
    'data-csv',
    '["case-1","tx-1","High"]'
  );
  fireEvent.click(screen.getByRole('button', { name: 'Download CSV of 1 visible rows' }));
  expect(downloadCsvMock).toHaveBeenCalledWith(
    'cases.csv',
    ['Case ID', 'Transaction ID', 'Severity'],
    [['case-1', 'tx-1', 'High']]
  );
});

it('opens a focused row with Enter without also opening it from a nested action', () => {
  const openRow = vi.fn();
  const action = vi.fn();
  const row = { id: 'case-1' };
  render(
    <DataTable
      columns={[
        { key: 'id', header: 'Case', render: (item) => item.id },
        {
          key: 'action',
          header: 'Action',
          stopRowClick: true,
          render: () => <button onClick={action}>Review</button>,
        },
      ]}
      rows={[row]}
      rowKey={(item) => item.id}
      onRowClick={openRow}
    />
  );
  const button = screen.getByRole('button', { name: 'Review' });
  fireEvent.keyDown(button, { key: 'Enter' });
  fireEvent.click(button);
  expect(action).toHaveBeenCalledOnce();
  expect(openRow).not.toHaveBeenCalled();
  fireEvent.keyDown(screen.getByRole('row', { name: 'case-1 Review' }), { key: 'Enter' });
  expect(openRow).toHaveBeenCalledExactlyOnceWith(row);
});

it('says the load failed instead of showing the empty filter message', () => {
  render(
    <DataTable<{ id: string }>
      columns={[{ key: 'id', header: 'Case', render: (row) => row.id }]}
      rows={[]}
      rowKey={(row) => row.id}
      emptyTitle="No matching cases"
      failed
    />
  );
  expect(screen.getByText('Results could not be loaded')).toBeInTheDocument();
  expect(screen.queryByText('No matching cases')).toBeNull();
});

it('shows a scroll hint only when the table is wider than its results viewport', () => {
  const { container } = render(
    <DataTable<{ id: string }>
      columns={[{ key: 'id', header: 'Transaction ID', render: (row) => row.id }]}
      rows={[{ id: 'transaction-1' }]}
      rowKey={(row) => row.id}
    />
  );
  const scroller = screen.getByRole('region', { name: 'Table results' });
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  Object.defineProperty(scroller, 'clientWidth', { configurable: true, value: 300 });
  Object.defineProperty(scroller, 'scrollWidth', { configurable: true, value: 700 });
  fireEvent(window, new Event('resize'));
  expect(screen.getByRole('status')).toHaveTextContent('Scroll horizontally to see all columns');
  expect(container.querySelector('.data-table-scroll')).toBe(scroller);
});
