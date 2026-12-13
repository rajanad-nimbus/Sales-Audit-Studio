'use client';

import { totalLabel, totalReference, type TotalNaming } from '@/lib/displayFormat';
import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { SummaryIntro } from '@/components/summaries/SummaryIntro';
import { StoreSelect } from '@/components/StoreSelect';
import { Alert, Button, Card, DataTable, FilterField, PageHeader, Pager } from '@/components/ui';
import type { Column } from '@/components/ui';
import { api, money } from '@/lib/api';
import { actorLabel } from '@/lib/activityUtil';
import { formatRollupKey } from '@/lib/storeDays';
import { formatBusinessDate, formatDateTime, formatNumber } from '@/lib/preferences';

interface TotalHistoryRow extends TotalNaming {
  store_id: string;
  business_date: string;
  store_day_status: string;
  current_version: number;
  version: number;
  total_name: string;
  level: string;
  dimension: string | null;
  rollup_key: string | null;
  currency: string;
  calculated_amount: string;
  declared_amount: string | null;
  variance_amount: string | null;
  comparison_status?: string | null;
  previous_amount: string | null;
  change_amount: string | null;
  definition_revision: number | null;
  previous_definition_revision: number | null;
  created_at: string;
  recalculated_by?: string | null;
  recalculated_at?: string | null;
  recalculation_event?: string | null;
  recalculation_description?: string | null;
  recalculation_reason?: string | null;
}
interface Result {
  items: TotalHistoryRow[];
  total: number;
  page: number;
  page_size: number;
  pages: number;
}
interface HistoryFilters {
  store: string;
  dateFrom: string;
  dateTo: string;
  name: string;
  level: string;
  dimension: string;
  minVersion: string;
}

const emptyFilters: HistoryFilters = {
  store: '',
  dateFrom: '',
  dateTo: '',
  name: '',
  level: '',
  dimension: '',
  minVersion: '',
};

const isCalculatedMissing = (row: TotalHistoryRow) =>
  row.comparison_status === 'MISSING_CALCULATED' || row.comparison_status === 'MISSING_BOTH';
const isDeclaredMissing = (row: TotalHistoryRow) =>
  row.comparison_status === 'MISSING_DECLARED' || row.comparison_status === 'MISSING_BOTH';
const comparisonStatusLabel = (status?: string | null) =>
  status === 'MISSING_BOTH'
    ? 'Both sources unavailable'
    : status === 'MISSING_CALCULATED'
      ? 'Calculated source unavailable'
      : status === 'MISSING_DECLARED'
        ? 'Declared source unavailable'
        : status
          ? 'Comparison unavailable'
          : '—';
const changeLabel = (row: TotalHistoryRow) =>
  row.version === 1
    ? 'First version'
    : isCalculatedMissing(row)
      ? 'Current amount unavailable'
      : 'No prior value';
const definitionRevisionLabel = (row: TotalHistoryRow) =>
  row.definition_revision === null
    ? 'Definition revision not recorded'
    : row.previous_definition_revision !== null &&
        row.previous_definition_revision !== row.definition_revision
      ? `Definition r${row.definition_revision} · previously r${row.previous_definition_revision}`
      : `Definition r${row.definition_revision}`;
const provenanceLabel = (row: TotalHistoryRow) => {
  if (row.recalculated_by) {
    return `Re-totaled by ${actorLabel(row.recalculated_by)}${row.recalculated_at ? ` · ${formatDateTime(row.recalculated_at)}` : ''}`;
  }
  if (row.version === 1) return `Initial calculation · ${formatDateTime(row.created_at)}`;
  return 'Re-total event not linked';
};
const provenanceReason = (row: TotalHistoryRow): string | null => {
  if (row.recalculation_reason) return `Reason: ${row.recalculation_reason}`;
  return row.version === 1 && !row.recalculated_by ? null : 'Re-total reason unavailable';
};

function writeHistoryUrl(filters: HistoryFilters, page: number, embedded = false) {
  const params = new URLSearchParams();
  const values: [string, string][] = [
    ['store_id', filters.store],
    ['date_from', filters.dateFrom],
    ['date_to', filters.dateTo],
    ['total_name', filters.name],
    ['level', filters.level],
    ['dimension', filters.dimension],
    ['min_version', filters.minVersion],
  ];
  for (const [key, value] of values) if (value) params.set(key, value);
  if (page > 1) params.set('page', String(page));
  if (embedded) params.set('tab', 'trail');
  const query = params.toString();
  history.replaceState(null, '', query ? `${location.pathname}?${query}` : location.pathname);
}

const columns: Column<TotalHistoryRow>[] = [
  {
    key: 'total',
    header: 'Total',
    primary: true,
    width: '17%',
    csvValue: (row) =>
      [
        totalLabel(row.total_name, row),
        totalReference(row.total_name, row),
        row.level,
        row.dimension,
        row.rollup_key && formatRollupKey(row.rollup_key),
      ]
        .filter(Boolean)
        .join(' · '),
    render: (row) => (
      <>
        <strong>{totalLabel(row.total_name, row)}</strong>
        {totalReference(row.total_name, row) && (
          <small className="misc-total-meta">{totalReference(row.total_name, row)}</small>
        )}
        <small className="misc-total-meta">
          {row.level}
          {row.dimension ? ` · ${row.dimension}` : ''}
          {row.rollup_key ? ` · ${formatRollupKey(row.rollup_key)}` : ''}
        </small>
      </>
    ),
  },
  {
    key: 'store_day',
    header: 'Store day',
    width: '19%',
    csvValue: (row) => `${row.store_id} · ${row.business_date}`,
    render: (row) => (
      <Link
        href={`/store-days/${encodeURIComponent(row.store_id)}/${row.business_date}`}
        style={{ display: 'flex', flexDirection: 'column', whiteSpace: 'normal' }}
      >
        <span style={{ overflowWrap: 'anywhere' }}>{row.store_id}</span>
        <small className="misc-total-meta">
          {formatBusinessDate(row.business_date, { dateStyle: 'medium' })}
        </small>
      </Link>
    ),
  },
  {
    key: 'version',
    header: 'Version',
    width: '22%',
    csvValue: (row) =>
      [
        `v${row.version}${row.version === row.current_version ? ' · current' : ''}`,
        row.store_day_status,
        definitionRevisionLabel(row),
        provenanceLabel(row),
        provenanceReason(row),
      ]
        .filter(Boolean)
        .join(' · '),
    render: (row) => (
      <>
        v{row.version}
        {row.version === row.current_version ? ' · current' : ''}
        <small className="misc-total-meta">
          {row.store_day_status}
          {' · '}
          {definitionRevisionLabel(row)}
        </small>
        <small className="misc-total-meta">{provenanceLabel(row)}</small>
        {provenanceReason(row) && (
          <small className="misc-total-meta">{provenanceReason(row)}</small>
        )}
      </>
    ),
  },
  {
    key: 'calculated',
    header: 'Calculated',
    numeric: true,
    width: '8%',
    csvValue: (row) =>
      isCalculatedMissing(row) ? 'Missing' : `${row.calculated_amount} ${row.currency}`,
    render: (row) =>
      isCalculatedMissing(row) ? 'Missing' : money(row.calculated_amount, row.currency),
  },
  {
    key: 'declared',
    header: 'Declared',
    numeric: true,
    width: '8%',
    csvValue: (row) =>
      isDeclaredMissing(row)
        ? 'Missing'
        : row.declared_amount === null
          ? '—'
          : `${row.declared_amount} ${row.currency}`,
    render: (row) =>
      isDeclaredMissing(row)
        ? 'Missing'
        : row.declared_amount === null
          ? '—'
          : money(row.declared_amount, row.currency),
  },
  {
    key: 'variance',
    header: 'Variance',
    numeric: true,
    width: '14%',
    csvValue: (row) =>
      row.variance_amount === null
        ? comparisonStatusLabel(row.comparison_status)
        : `${row.variance_amount} ${row.currency}`,
    render: (row) =>
      row.variance_amount === null
        ? comparisonStatusLabel(row.comparison_status)
        : money(row.variance_amount, row.currency),
  },
  {
    key: 'change',
    header: 'Change vs prior version',
    numeric: true,
    width: '12%',
    csvValue: (row) =>
      row.change_amount === null
        ? [
            changeLabel(row),
            row.previous_amount !== null
              ? `prior amount ${row.previous_amount} ${row.currency}`
              : null,
          ]
            .filter(Boolean)
            .join(' · ')
        : [
            `${row.change_amount} ${row.currency}`,
            row.previous_amount !== null
              ? `prior amount ${row.previous_amount} ${row.currency}`
              : 'prior amount unavailable',
          ].join(' · '),
    render: (row) =>
      row.change_amount === null ? (
        <>
          {changeLabel(row)}
          {row.previous_amount !== null && (
            <small className="misc-total-meta">
              Prior: {money(row.previous_amount, row.currency)}
            </small>
          )}
        </>
      ) : (
        <>
          {money(row.change_amount, row.currency)}
          {row.previous_amount !== null && (
            <small className="misc-total-meta">
              Prior: {money(row.previous_amount, row.currency)}
            </small>
          )}
        </>
      ),
  },
];

export function TotalHistoryView({ embedded = false }: { embedded?: boolean } = {}) {
  const [store, setStore] = useState('');
  const [dateFrom, setDateFrom] = useState('');
  const [dateTo, setDateTo] = useState('');
  const [name, setName] = useState('');
  const [level, setLevel] = useState('');
  const [dimension, setDimension] = useState('');
  const [minVersion, setMinVersion] = useState('');
  const [applied, setApplied] = useState<HistoryFilters>(emptyFilters);
  const [result, setResult] = useState<Result | null>(null);
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [linkCopied, setLinkCopied] = useState(false);
  const [linkNotice, setLinkNotice] = useState('');
  const requestId = useRef(0);

  const load = useCallback(
    async (nextPage = 1, filters: HistoryFilters = emptyFilters) => {
      const currentRequest = ++requestId.current;
      setBusy(true);
      setError('');
      try {
        const { data } = await api.get<Result>('/api/total-history', {
          params: {
            store_id: filters.store || undefined,
            date_from: filters.dateFrom || undefined,
            date_to: filters.dateTo || undefined,
            total_name: filters.name || undefined,
            level: filters.level || undefined,
            dimension: filters.dimension || undefined,
            min_version: filters.minVersion || undefined,
            page: nextPage,
            page_size: 50,
          },
        });
        if (currentRequest !== requestId.current) return;
        setResult(data);
        setPage(data.page);
        writeHistoryUrl(filters, data.page, embedded);
      } catch (err) {
        if (currentRequest !== requestId.current) return;
        setError(
          (err as { response?: { data?: { detail?: string } } }).response?.data?.detail ??
            'Could not load the total audit trail.'
        );
      } finally {
        if (currentRequest === requestId.current) setBusy(false);
      }
    },
    [embedded]
  );

  useEffect(() => {
    const params = new URLSearchParams(location.search);
    const filters: HistoryFilters = {
      store: params.get('store_id') ?? '',
      dateFrom: params.get('date_from') ?? '',
      dateTo: params.get('date_to') ?? '',
      name: params.get('total_name') ?? '',
      level: params.get('level') ?? '',
      dimension: params.get('dimension') ?? '',
      minVersion: params.get('min_version') ?? '',
    };
    const requestedPage = Number(params.get('page'));
    const initialPage = Number.isInteger(requestedPage) && requestedPage > 0 ? requestedPage : 1;
    setStore(filters.store);
    setDateFrom(filters.dateFrom);
    setDateTo(filters.dateTo);
    setName(filters.name);
    setLevel(filters.level);
    setDimension(filters.dimension);
    setMinVersion(filters.minVersion);
    setApplied(filters);
    setPage(initialPage);
    void load(initialPage, filters);
    return () => {
      requestId.current += 1;
    };
  }, [load]);

  function apply(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const filters = { store, dateFrom, dateTo, name, level, dimension, minVersion };
    setApplied(filters);
    setResult(null);
    writeHistoryUrl(filters, 1, embedded);
    void load(1, filters);
  }

  async function copyHistoryLink() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setLinkCopied(true);
      setLinkNotice('');
      window.setTimeout(() => setLinkCopied(false), 1800);
    } catch {
      setLinkNotice('Could not copy the link. You can copy it from the address bar.');
    }
  }

  return (
    <main className="page-container">
      {embedded ? (
        <SummaryIntro
          actions={
            result && (
              <div className="row-actions">
                <Button size="sm" variant="secondary" onClick={() => void copyHistoryLink()}>
                  {linkCopied ? 'Link copied' : 'Copy link'}
                </Button>
              </div>
            )
          }
        />
      ) : (
        <PageHeader
          title="Total audit trail"
          actions={
            result && (
              <div className="row-actions">
                <Button size="sm" variant="secondary" onClick={() => void copyHistoryLink()}>
                  {linkCopied ? 'Link copied' : 'Copy link'}
                </Button>
              </div>
            )
          }
        />
      )}
      {linkNotice && <Alert tone="warning">{linkNotice}</Alert>}
      <Card>
        <form
          onSubmit={apply}
          className="toolbar total-history-filters"
          style={{ alignItems: 'end', flexWrap: 'wrap' }}
        >
          <FilterField label="Store">
            <StoreSelect value={store} onChange={setStore} emptyLabel="All stores" />
          </FilterField>
          <label className="field">
            <span>Business date from</span>
            <input
              type="date"
              value={dateFrom}
              max={dateTo || undefined}
              onChange={(e) => setDateFrom(e.target.value)}
            />
          </label>
          <label className="field">
            <span>Business date to</span>
            <input
              type="date"
              value={dateTo}
              min={dateFrom || undefined}
              onChange={(e) => setDateTo(e.target.value)}
            />
          </label>
          <label className="field">
            <span>Total name</span>
            <input
              value={name}
              maxLength={100}
              onChange={(e) => setName(e.target.value)}
              placeholder="Search totals"
            />
          </label>
          <label className="field">
            <span>Level</span>
            <input
              value={level}
              maxLength={24}
              onChange={(e) => setLevel(e.target.value)}
              placeholder="Store, Register…"
            />
          </label>
          <label className="field">
            <span>Dimension</span>
            <input
              value={dimension}
              maxLength={100}
              onChange={(e) => setDimension(e.target.value)}
              placeholder="Register, tender…"
            />
          </label>
          <label className="field">
            <span>Minimum version</span>
            <input
              type="number"
              min="1"
              value={minVersion}
              onChange={(e) => setMinVersion(e.target.value)}
              placeholder="Any"
            />
          </label>
          <Button type="submit" variant="primary" disabled={busy}>
            {busy ? 'Searching…' : 'Search trail'}
          </Button>
        </form>
      </Card>
      {error && (
        <Alert
          tone="error"
          action={
            <Button size="sm" onClick={() => void load(page, applied)}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}
      {result && result.total > 50_000 && (
        <Alert tone="warning">
          {formatNumber(result.total)} revisions match. Narrow the search to export up to 50,000
          rows.
        </Alert>
      )}
      {result && (
        <Card>
          <DataTable
            className="total-history-table"
            columns={columns}
            rows={busy ? null : result.items}
            rowKey={(row) =>
              `${row.store_id}:${row.business_date}:${row.total_name}:${row.level}:${row.dimension ?? ''}:${row.version}`
            }
            emptyTitle="No total audit entries found"
            emptyHint="Change the store, date range, total name, or version and search again."
            footer={
              <Pager
                page={page}
                pages={result.pages}
                total={result.total}
                pageSize={50}
                pageSizes={[50]}
                onPage={(next) => void load(next, applied)}
                onPageSize={() => {}}
              />
            }
          />
        </Card>
      )}
      {!result && !error && (
        <Card>
          <p>Search total versions by Store Day, date, name, or version.</p>
        </Card>
      )}
    </main>
  );
}
