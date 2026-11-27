'use client';

import { useEffect, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { api, caseMoney } from '@/lib/api';
import type { CurrencyAmount } from '@/lib/api';
import { StatusBadge } from '@/components/CaseTable';
import { CaseLink, useCanOpen, useMe } from '@/components/MeProvider';
import {
  Alert,
  Button,
  Card,
  DataTable,
  FilterField,
  PageNav,
  Segmented,
  Toolbar,
} from '@/components/ui';
import type { Column } from '@/components/ui';

/** One Sales Audit error type as GET /api/audit-errors lists it. */
export interface ErrorType {
  code: string;
  label: string;
  family: string;
  description: string | null;
  form: string | null;
  tab: string | null;
  recommended_solution: string | null;
  known_causes: string[];
  resolution: string | null;
  open_count: number;
  total_count: number;
  latest_at: string | null;
  open_by_currency: CurrencyAmount[];
  export_impact_configured: boolean;
  export_block_destinations: string[];
}
interface ErrorCase {
  id: string;
  case_number: string;
  status: string;
  store_id: string;
  business_date: string;
  amount: string;
  currency: string | null;
  priority: string;
  errors: number;
  transaction_ids?: string[];
  transactions_truncated?: boolean;
}
interface ErrorCases {
  items: ErrorCase[];
  page: number;
  page_size: number;
  has_more: boolean;
}

export const errorPath = (code: string) => `/audit-errors/${encodeURIComponent(code)}`;
export function auditErrorFilterQuery(filters: {
  show?: string | null;
  days?: string | null;
  family?: string | null;
  q?: string | null;
}) {
  const params = new URLSearchParams();
  if (filters.show === 'all') params.set('show', 'all');
  if (['30', '365', '0'].includes(filters.days ?? '')) params.set('days', filters.days!);
  if (filters.family) params.set('family', filters.family);
  const query = filters.q?.trim().slice(0, 255);
  if (query) params.set('q', query);
  return params.toString();
}
const CASES_PER_PAGE = 25;

const PRODUCT_RESOLUTION_PATHS = [
  {
    condition: 'POS code conflicts with receipt evidence',
    nextAction:
      'Propose a Product code correction to a confirmed Product; an independent reviewer must approve it.',
  },
  {
    condition: 'Receipt confirms the code, but the Product is missing',
    nextAction:
      'Have the Product steward create it in ERP and sync it. Revalidate after it is active for the sale date.',
  },
  {
    condition: 'POS status or mapping omitted the code',
    nextAction:
      'Correct the source status or mapping and recover the code before choosing replacement or setup.',
  },
];

const PRODUCT_RESOLUTION_COLUMNS: Column<(typeof PRODUCT_RESOLUTION_PATHS)[number]>[] = [
  { key: 'condition', header: 'Evidence condition', primary: true, render: (row) => row.condition },
  { key: 'nextAction', header: 'Next action', render: (row) => row.nextAction },
];

const CASE_COLUMNS: Column<ErrorCase>[] = [
  {
    key: 'case',
    header: 'Case',
    primary: true,
    stopRowClick: true,
    render: (c) => <CaseLink id={c.id}>{c.case_number}</CaseLink>,
  },
  { key: 'store', header: 'Store', render: (c) => c.store_id },
  { key: 'date', header: 'Business date', nowrap: true, render: (c) => c.business_date },
  { key: 'status', header: 'Status', render: (c) => <StatusBadge s={c.status} /> },
  { key: 'errors', header: 'Errors', numeric: true, render: (c) => c.errors },
  {
    key: 'transactions',
    header: 'Transactions',
    render: (c) => {
      if (!c.transaction_ids?.length) return 'No linked transaction';
      return (
        <>
          <div className="audit-error-transaction-list">
            {c.transaction_ids.map((id) => (
              <Link
                key={id}
                href={`/transactions/${encodeURIComponent(id)}`}
                aria-label={`Open transaction ${id}`}
                title={id}
              >
                <code className="audit-error-transaction-id">{id}</code>
              </Link>
            ))}
          </div>
          {c.transactions_truncated && <small>Showing first 20 of 20+ linked transactions</small>}
        </>
      );
    },
  },
  {
    key: 'amount',
    header: 'Amount',
    numeric: true,
    render: (c) => caseMoney(c.amount, c.currency),
  },
];

/** What an error means, how it is fixed, and the cases that hold it, paged on the server. */
export function ErrorDetail({ error }: { error: ErrorType }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const patternStore = searchParams.get('store')?.trim() ?? '';
  const patternRegister = searchParams.get('register')?.trim() ?? '';
  const canOpen = useCanOpen();
  const { me } = useMe();
  const canConfigureImpact = me?.role === 'it' || me?.role === 'admin';
  const [destinations, setDestinations] = useState<{ name: string; enabled: boolean }[]>([]);
  const [blockedDestinations, setBlockedDestinations] = useState<string[]>(
    error.export_block_destinations ?? []
  );
  const [impactConfigured, setImpactConfigured] = useState(error.export_impact_configured);
  const [savingImpact, setSavingImpact] = useState(false);
  const [impactMessage, setImpactMessage] = useState('');
  const [destinationsLoaded, setDestinationsLoaded] = useState(false);
  const [destinationsLoading, setDestinationsLoading] = useState(false);
  const [destinationLoadAttempt, setDestinationLoadAttempt] = useState(0);
  const [cases, setCases] = useState<ErrorCases | null>(null);
  const [failed, setFailed] = useState(false);
  const [casesLoadAttempt, setCasesLoadAttempt] = useState(0);
  // An error with open cases opens on them; one with none (or only closed ones) shows every case.
  const [status, setStatus] = useState<'open' | 'closed' | 'all'>(
    error.open_count > 0 ? 'open' : 'all'
  );
  const [store, setStore] = useState(patternStore);
  const [debouncedStore, setDebouncedStore] = useState('');
  const [page, setPage] = useState(1);

  useEffect(() => {
    setStore(patternStore);
    setPage(1);
  }, [patternStore]);

  useEffect(() => {
    if (!canConfigureImpact) return;
    let live = true;
    setDestinationsLoading(true);
    setDestinationsLoaded(false);
    setImpactMessage('');
    setImpactConfigured(error.export_impact_configured);
    setBlockedDestinations(error.export_block_destinations ?? []);
    api
      .get('/api/exports/destinations')
      .then((r) => {
        if (live) {
          setDestinations(r.data);
          setDestinationsLoaded(true);
          if (!error.export_impact_configured) {
            setBlockedDestinations(r.data.map((destination: { name: string }) => destination.name));
          }
        }
      })
      .catch(() => {
        if (live) setImpactMessage('Could not load export destinations.');
      })
      .finally(() => {
        if (live) setDestinationsLoading(false);
      });
    return () => {
      live = false;
    };
  }, [canConfigureImpact, destinationLoadAttempt, error.code, error.export_impact_configured]);

  const saveExportImpact = async () => {
    setSavingImpact(true);
    setImpactMessage('');
    try {
      await api.put(`/api/audit-errors/${encodeURIComponent(error.code)}/export-impact`, {
        destinations: blockedDestinations,
      });
      setImpactConfigured(true);
      setImpactMessage('Export impact saved.');
    } catch {
      setImpactMessage('Could not save export impact.');
    } finally {
      setSavingImpact(false);
    }
  };

  useEffect(() => {
    const t = setTimeout(() => setDebouncedStore(store), 300);
    return () => clearTimeout(t);
  }, [store]);

  useEffect(() => {
    let live = true;
    setCases(null);
    setFailed(false);
    api
      .get(`/api/audit-errors/${encodeURIComponent(error.code)}/cases`, {
        params: {
          limit: CASES_PER_PAGE,
          status,
          store: debouncedStore.trim() || undefined,
          page,
        },
      })
      .then((r) => live && setCases(r.data))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [
    error.code,
    error.open_count,
    error.total_count,
    status,
    debouncedStore,
    page,
    casesLoadAttempt,
  ]);

  const narrowed = status !== 'all' || debouncedStore.trim() !== '';
  const fixIn = [error.form, error.tab].filter(Boolean).join(' › ');
  return (
    <>
      <Card title="About this error">
        <dl className="kv">
          <dt>What it means</dt>
          <dd>{error.description ?? error.label}</dd>
          {fixIn && (
            <>
              <dt>Fix in</dt>
              <dd>{fixIn}</dd>
            </>
          )}
          {error.recommended_solution && error.code !== 'SKU_NOT_FOUND' && (
            <>
              <dt>How to fix</dt>
              <dd>{error.recommended_solution.replaceAll(' -> ', ' → ')}</dd>
            </>
          )}
          {error.known_causes.length > 0 && (
            <>
              <dt>Possible explanations · unconfirmed</dt>
              <dd>{error.known_causes.join(' · ')}</dd>
            </>
          )}
          {error.resolution && (
            <>
              <dt>Resolution</dt>
              <dd>{error.resolution}</dd>
            </>
          )}
        </dl>
        {error.code === 'SKU_NOT_FOUND' && (
          <div className="stack-sm">
            <h3>Product resolution paths</h3>
            <DataTable
              columns={PRODUCT_RESOLUTION_COLUMNS}
              rows={PRODUCT_RESOLUTION_PATHS}
              rowKey={(row) => row.condition}
            />
            <p className="muted">
              Close only after every linked transaction passes a fresh audit, the Store Day is
              re-totaled, and an authorized reviewer confirms the result.
            </p>
          </div>
        )}
        {error.code === 'SKU_NOT_FOUND' && error.form === 'Transaction Detail' && (
          <div>
            <Link className="btn-secondary btn-sm" href="#audit-error-cases">
              Review affected cases
            </Link>
          </div>
        )}
        {error.form === 'Transaction Detail' &&
          error.code !== 'SKU_NOT_FOUND' &&
          canOpen('/corrections') && (
            <div>
              <Button size="sm" onClick={() => router.push('/corrections')}>
                Open Transaction Corrections
              </Button>
            </div>
          )}
        {error.code === 'SKU_NOT_FOUND' && canOpen('/foundation') && (
          <div>
            <Link className="btn-secondary btn-sm" href="/foundation?tab=products">
              Open Product data
            </Link>
          </div>
        )}
      </Card>
      {canConfigureImpact && (
        <Card title="Downstream export impact">
          {!impactConfigured ? (
            <Alert tone="warning">
              No impact policy is saved. Open occurrences block every destination by default. Save
              to keep that behavior or choose which destinations the error should block.
            </Alert>
          ) : (
            <p className="muted">
              Selected destinations are blocked. With none selected, open cases remain visible but
              do not block delivery.
            </p>
          )}
          <div className="stack-sm">
            {destinationsLoading && <p className="muted">Loading export destinations…</p>}
            {destinationsLoaded && destinations.length === 0 && (
              <p className="muted">No export destinations are configured.</p>
            )}
            {!destinationsLoading && !destinationsLoaded && impactMessage && (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => setDestinationLoadAttempt((n) => n + 1)}
              >
                Retry destination load
              </Button>
            )}
            {destinations.map((destination) => (
              <label key={destination.name} className="check-row">
                <input
                  type="checkbox"
                  checked={blockedDestinations.includes(destination.name)}
                  onChange={(event) =>
                    setBlockedDestinations((current) =>
                      event.target.checked
                        ? [...current, destination.name]
                        : current.filter((name) => name !== destination.name)
                    )
                  }
                />
                <span>
                  {destination.name}
                  {destination.enabled ? '' : ' (disabled)'}
                </span>
              </label>
            ))}
          </div>
          <Button
            size="sm"
            disabled={
              savingImpact ||
              !destinationsLoaded ||
              destinationsLoading ||
              destinations.length === 0
            }
            onClick={saveExportImpact}
          >
            {savingImpact ? 'Saving…' : 'Save export impact'}
          </Button>
          {impactMessage && <small role="status">{impactMessage}</small>}
        </Card>
      )}
      {!canConfigureImpact && (
        <Card title="Downstream export impact">
          {error.export_impact_configured ? (
            <p>
              Open occurrences block{' '}
              {error.export_block_destinations.length
                ? `export to ${error.export_block_destinations.join(', ')}.`
                : 'no downstream destinations.'}
            </p>
          ) : (
            <Alert tone="warning">
              No impact policy is configured. Open occurrences block export to every destination by
              default.
            </Alert>
          )}
        </Card>
      )}
      <div id="audit-error-cases">
        <Card title="Cases">
          {patternRegister && (
            <Alert tone="info">
              From the repeating pattern at Store {patternStore}, register {patternRegister}.
              Cases are filtered to this Store; verify the register in linked transaction records.
            </Alert>
          )}
          <Toolbar>
            <FilterField label="Search">
              <input
                className="grow"
                type="search"
                value={store}
                onChange={(e) => {
                  setStore(e.target.value);
                  setPage(1);
                }}
                placeholder="Filter by store"
                aria-label="Filter cases by store"
              />
            </FilterField>
          </Toolbar>
          {failed ? (
            <Alert
              tone="error"
              action={
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => setCasesLoadAttempt((n) => n + 1)}
                >
                  Retry
                </Button>
              }
            >
              Could not load the cases for this error.
            </Alert>
          ) : (
            <DataTable
              toolbar={
                <Segmented
                  value={status}
                  onChange={(v) => {
                    setStatus(v);
                    setPage(1);
                  }}
                  options={[
                    { value: 'open', label: 'Open' },
                    { value: 'closed', label: 'Closed' },
                    { value: 'all', label: 'All' },
                  ]}
                />
              }
              columns={CASE_COLUMNS}
              rows={cases ? cases.items : null}
              rowKey={(c) => c.id}
              loadingRows={2}
              emptyTitle={narrowed ? 'No cases match these filters' : 'None raised yet'}
              emptyHint={narrowed ? 'Try another status, or clear the store filter.' : undefined}
              footer={
                cases && (cases.has_more || page > 1) ? (
                  <PageNav page={page} hasMore={cases.has_more} onPage={setPage} />
                ) : undefined
              }
            />
          )}
        </Card>
      </div>
    </>
  );
}
