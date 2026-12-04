'use client';

import { formatNumber } from '@/lib/preferences';
import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api, money } from '@/lib/api';
import { StoreSelect } from '@/components/StoreSelect';
import {
  Alert,
  Button,
  Card,
  DataTable,
  FilterField,
  MetricGrid,
  MetricTile,
  PageHeader,
  Pager,
} from '@/components/ui';
import type { Column } from '@/components/ui';
import { SummaryIntro } from '@/components/summaries/SummaryIntro';
import { SummarySavedViews } from '@/components/SummarySavedViews';

interface ItemRow {
  item_code: string;
  reconciliation_status: string;
  description: string | null;
  currency: string;
  transaction_count: number;
  sold_quantity: string;
  returned_quantity: string;
  net_quantity: string;
  sold_amount: string;
  returned_amount: string;
  net_sales: string;
  net_tax: string;
}
interface CurrencyTotal {
  currency: string;
  reconciliation_status: string;
  sold_amount: string;
  returned_amount: string;
  net_sales: string;
  net_tax: string;
}
interface Result {
  items: ItemRow[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
  totals_by_currency: CurrencyTotal[];
}
interface SummaryFilters {
  store: string;
  dateFrom: string;
  dateTo: string;
  search: string;
  itemType?: string;
  status?: string;
}

const quantity = (value: string) => formatNumber(Number(value), { maximumFractionDigits: 3 });

const columns = (filters: SummaryFilters): Column<ItemRow>[] => [
  {
    key: 'status',
    header: 'Reconciliation status',
    csvValue: (row) => row.reconciliation_status,
    render: (row) => row.reconciliation_status,
  },
  {
    key: 'item',
    header: 'Item',
    primary: true,
    csvValue: (row) => row.item_code,
    render: (row) => <code>{row.item_code}</code>,
  },
  {
    key: 'description',
    header: 'Description',
    csvValue: (row) => row.description || '—',
    render: (row) => row.description || '—',
  },
  {
    key: 'transactions',
    header: 'Transactions',
    numeric: true,
    csvValue: (row) => row.transaction_count,
    render: (row) => {
      const params = new URLSearchParams({ item_code: row.item_code });
      if (filters.store) params.set('store_id', filters.store);
      if (filters.dateFrom) params.set('date_from', filters.dateFrom);
      if (filters.dateTo) params.set('date_to', filters.dateTo);
      params.set('currency', row.currency);
      if (filters.itemType) params.set('item_type', filters.itemType);
      params.set('status', row.reconciliation_status);
      return (
        <Link href={`/transactions?${params.toString()}`}>
          {formatNumber(row.transaction_count)}
        </Link>
      );
    },
  },
  {
    key: 'sold',
    header: 'Units sold',
    numeric: true,
    csvValue: (row) => row.sold_quantity,
    render: (row) => quantity(row.sold_quantity),
  },
  {
    key: 'returned',
    header: 'Units returned',
    numeric: true,
    csvValue: (row) => row.returned_quantity,
    render: (row) => quantity(row.returned_quantity),
  },
  {
    key: 'net-qty',
    header: 'Net units',
    numeric: true,
    csvValue: (row) => row.net_quantity,
    render: (row) => quantity(row.net_quantity),
  },
  {
    key: 'sales',
    header: 'Sales',
    numeric: true,
    csvValue: (row) => `${row.sold_amount} ${row.currency}`,
    render: (row) => money(row.sold_amount, row.currency),
  },
  {
    key: 'returns',
    header: 'Returns',
    numeric: true,
    csvValue: (row) => `${row.returned_amount} ${row.currency}`,
    render: (row) => money(row.returned_amount, row.currency),
  },
  {
    key: 'net',
    header: 'Net sales',
    numeric: true,
    csvValue: (row) => `${row.net_sales} ${row.currency}`,
    render: (row) => money(row.net_sales, row.currency),
  },
  {
    key: 'tax',
    header: 'Net tax',
    numeric: true,
    csvValue: (row) => `${row.net_tax} ${row.currency}`,
    render: (row) => money(row.net_tax, row.currency),
  },
];

export function ItemSummaryView({ embedded = false }: { embedded?: boolean } = {}) {
  const [initialQuery] = useState(() => {
    const query =
      typeof window === 'undefined' ? null : new URLSearchParams(window.location.search);
    return {
      store: query?.get('store_id') ?? '',
      dateFrom: query?.get('date_from') ?? '',
      dateTo: query?.get('date_to') ?? '',
      search: query?.get('q') ?? '',
      itemType: query?.get('item_type') ?? '',
      status: query?.get('status') ?? '',
    };
  });
  const [store, setStore] = useState(initialQuery.store);
  const [dateFrom, setDateFrom] = useState(initialQuery.dateFrom);
  const [dateTo, setDateTo] = useState(initialQuery.dateTo);
  const [search, setSearch] = useState(initialQuery.search);
  const [itemType, setItemType] = useState(initialQuery.itemType);
  const [status, setStatus] = useState(initialQuery.status);
  const [applied, setApplied] = useState<SummaryFilters>(initialQuery);
  const [page, setPage] = useState(1);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const autoLoaded = useRef(false);
  const requestId = useRef(0);

  async function load(nextPage = 1, filters = applied) {
    const currentRequest = ++requestId.current;
    setBusy(true);
    setError('');
    try {
      const { data } = await api.get<Result>('/api/item-summary', {
        params: {
          store_id: filters.store || undefined,
          date_from: filters.dateFrom || undefined,
          date_to: filters.dateTo || undefined,
          item_type: filters.itemType || undefined,
          status: filters.status || undefined,
          q: filters.search || undefined,
          page: nextPage,
          page_size: 50,
        },
      });
      if (currentRequest !== requestId.current) return;
      setResult(data);
      setPage(nextPage);
      setApplied(filters);
    } catch (e: unknown) {
      if (currentRequest !== requestId.current) return;
      const detail = (e as { response?: { data?: { detail?: string } } }).response?.data?.detail;
      setError(detail || 'Item summary could not be loaded.');
    } finally {
      if (currentRequest === requestId.current) setBusy(false);
    }
  }

  useEffect(() => {
    if (autoLoaded.current || !Object.values(initialQuery).some(Boolean)) return;
    autoLoaded.current = true;
    void load(1, initialQuery);
  }, [initialQuery, load]);

  function apply(event: React.FormEvent) {
    event.preventDefault();
    applyFilters({ store, dateFrom, dateTo, search: search.trim(), itemType, status });
  }

  function applyFilters(filters: SummaryFilters) {
    setStore(filters.store);
    setDateFrom(filters.dateFrom);
    setDateTo(filters.dateTo);
    setSearch(filters.search);
    setItemType(filters.itemType ?? '');
    setStatus(filters.status ?? '');
    setResult(null);
    const params = new URLSearchParams();
    if (filters.store) params.set('store_id', filters.store);
    if (filters.dateFrom) params.set('date_from', filters.dateFrom);
    if (filters.dateTo) params.set('date_to', filters.dateTo);
    if (filters.itemType) params.set('item_type', filters.itemType);
    if (filters.search) params.set('q', filters.search);
    if (filters.status) params.set('status', filters.status);
    if (embedded) params.set('tab', 'item');
    window.history.replaceState(
      null,
      '',
      `${window.location.pathname}${params.size ? `?${params.toString()}` : ''}`
    );
    void load(1, filters);
  }

  async function download() {
    setError('');
    setNotice('');
    try {
      const response = await api.get('/api/item-summary', {
        params: {
          store_id: applied.store || undefined,
          date_from: applied.dateFrom || undefined,
          date_to: applied.dateTo || undefined,
          item_type: applied.itemType || undefined,
          status: applied.status || undefined,
          q: applied.search || undefined,
          format: 'csv',
        },
        responseType: 'blob',
      });
      const link = document.createElement('a');
      link.href = URL.createObjectURL(response.data);
      link.download = 'product_summary.csv';
      link.click();
      URL.revokeObjectURL(link.href);
      if (response.headers?.['x-report-truncated'] === 'true') {
        setNotice('The export reached 100,000 rows. Narrow the date range to download the rest.');
      }
    } catch {
      setError('Product summary CSV could not be downloaded.');
    }
  }

  return (
    <main className="page-container">
      {embedded ? (
        <SummaryIntro
          subtitle="Review sales, returns, and tax by product, separated by reconciliation status."
          actions={
          <Button onClick={() => void download()} disabled={!result || result.total === 0}>
            Download CSV
          </Button>
        }
        />
      ) : (
        <PageHeader
          title="Product Summary"
          subtitle="Review sales, returns, and tax by product, separated by reconciliation status."
          actions={
            <Button onClick={() => void download()} disabled={!result || result.total === 0}>
              Download CSV
            </Button>
          }
        />
      )}
      <form onSubmit={apply} className="filter-bar" aria-label="Filters">
        <div className="filter-bar-main">
          <div className="filter-bar-fields">
            <FilterField label="Store">
              <StoreSelect value={store} onChange={setStore} emptyLabel="All stores" />
            </FilterField>
            <label className="field">
              <span>Reconciliation status</span>
              <select value={status} onChange={(event) => setStatus(event.target.value)}>
                <option value="">All statuses</option>
                {['Matched', 'Manually Matched', 'Unmatched', 'Exception'].map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>From</span>
              <input
                type="date"
                value={dateFrom}
                onChange={(event) => setDateFrom(event.target.value)}
              />
            </label>
            <label className="field">
              <span>To</span>
              <input
                type="date"
                value={dateTo}
                onChange={(event) => setDateTo(event.target.value)}
              />
            </label>
            <label className="field">
              <span>Product type</span>
              <input
                value={itemType}
                maxLength={50}
                onChange={(event) => setItemType(event.target.value)}
                placeholder="For example: ITEM"
              />
            </label>
            <label className="field">
              <span>Product or description</span>
              <input
                value={search}
                maxLength={120}
                onChange={(event) => setSearch(event.target.value)}
                placeholder="Search products"
              />
            </label>
            <Button type="submit" variant="primary" disabled={busy}>
              {busy ? 'Loading…' : 'View summary'}
            </Button>
          </div>
          <div className="filter-bar-end">
            <SummarySavedViews
              scope="item_summary"
              label="Product Summary"
              filters={{ store, dateFrom, dateTo, search, itemType, status }}
              onApply={applyFilters}
            />
          </div>
        </div>
      </form>
      {error && <Alert tone="error">{error}</Alert>}
      {notice && <Alert tone="warning">{notice}</Alert>}
      {result && (
        <>
          <MetricGrid>
            <MetricTile label="Product and currency rows" value={formatNumber(result.total)} />
            {result.totals_by_currency.map((total) => (
              <MetricTile
                key={total.currency}
                label={`Net sales · ${total.currency} · ${total.reconciliation_status}`}
                value={money(total.net_sales, total.currency)}
              />
            ))}
          </MetricGrid>
          {result.totals_by_currency.length > 0 && (
            <Card>
              <div className="table-container">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Currency</th>
                      <th>Status</th>
                      <th className="num">Sales</th>
                      <th className="num">Returns</th>
                      <th className="num">Net sales</th>
                      <th className="num">Net tax</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result.totals_by_currency.map((total) => (
                      <tr key={`${total.currency}:${total.reconciliation_status}`}>
                        <td>{total.currency}</td>
                        <td>{total.reconciliation_status}</td>
                        <td className="num">{money(total.sold_amount, total.currency)}</td>
                        <td className="num">{money(total.returned_amount, total.currency)}</td>
                        <td className="num">{money(total.net_sales, total.currency)}</td>
                        <td className="num">{money(total.net_tax, total.currency)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </Card>
          )}
          <Card>
            <DataTable
              columns={columns(applied)}
              rows={busy ? null : result.items}
              csvFileName="item-summary-visible.csv"
              rowKey={(row) =>
                `${row.item_code}:${row.description ?? ''}:${row.currency}:${row.reconciliation_status}`
              }
              emptyTitle="No item activity found"
              emptyHint="Change the store, date range, or item search and try again."
              footer={
                <Pager
                  page={page}
                  pages={result.pages}
                  total={result.total}
                  pageSize={50}
                  pageSizes={[50]}
                  onPage={(next) => void load(next)}
                  onPageSize={() => {}}
                />
              }
            />
          </Card>
        </>
      )}
      {!result && !error && (
        <Card>
          <p>Select filters and view a summary of the matching item activity.</p>
        </Card>
      )}
    </main>
  );
}
