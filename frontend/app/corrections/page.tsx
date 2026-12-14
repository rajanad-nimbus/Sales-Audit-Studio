'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { useRouter } from 'next/navigation';
import { api } from '@/lib/api';
import { formatDateTime, formatNumber } from '@/lib/preferences';
import { useToast } from '@/components/Feedback';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  FilterField,
  MetricGrid,
  MetricTile,
  PageHeader,
  Pager,
  Segmented,
  StructuredValue,
  Toolbar,
} from '@/components/ui';
import { describe, pretty, statusLabel, statusVariant } from '@/lib/corrections';
import type { Adjustment } from '@/lib/corrections';
import { RegisterEventCorrectionQueue } from '@/components/registerEvents/PaidOutCorrectionQueue';
import { useCanOpen, useMe } from '@/components/MeProvider';

type Filter = 'All' | 'Proposed' | 'Approved' | 'Rejected';
const FILTERS: Filter[] = ['All', 'Proposed', 'Approved', 'Rejected'];
const MAKER_CHECKER_ADJUSTMENTS = new Set([
  'Item',
  'ItemAddition',
  'TenderAddition',
  'TenderAmount',
  'DeleteTransaction',
]);
const needsIndependentReviewer = (row: Adjustment, reviewer?: string | null) =>
  MAKER_CHECKER_ADJUSTMENTS.has(row.adjustment_type) && row.proposed_by === reviewer;

export default function CorrectionsPage() {
  const { me } = useMe();
  const canProposeCorrection = ['admin', 'finance', 'it', 'analyst'].includes(me?.role ?? '');
  const canOpen = useCanOpen();
  // The register-event queue needs the Register Events screen and a Finance or IT reviewer.
  const canReviewRegisterEvents =
    canOpen('/register-events') && ['admin', 'finance', 'it'].includes(me?.role ?? '');
  const router = useRouter();
  const toast = useToast();
  const [rows, setRows] = useState<Adjustment[] | null>(null);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [statusCounts, setStatusCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>('All');
  const [q, setQ] = useState('');
  const [debouncedQ, setDebouncedQ] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [openId, setOpenId] = useState<string | null>(null);
  const [rejectingId, setRejectingId] = useState<string | null>(null);
  const [rejectionReason, setRejectionReason] = useState('');
  const [adjustmentId, setAdjustmentId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [filtersReady, setFiltersReady] = useState(false);
  const requestId = useRef(0);

  useEffect(() => {
    const initialQuery = new URLSearchParams(window.location.search).get('q') ?? '';
    const initialAdjustmentId =
      new URLSearchParams(window.location.search).get('adjustment_id') ?? null;
    setQ(initialQuery);
    setDebouncedQ(initialQuery);
    setAdjustmentId(initialAdjustmentId);
    setFiltersReady(true);
  }, []);

  useEffect(() => {
    if (!filtersReady) return;
    const params = new URLSearchParams();
    if (debouncedQ) params.set('q', debouncedQ);
    if (adjustmentId) params.set('adjustment_id', adjustmentId);
    const query = params.toString();
    history.replaceState(
      null,
      '',
      query ? `${window.location.pathname}?${query}` : window.location.pathname
    );
  }, [adjustmentId, debouncedQ, filtersReady]);

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedQ(q.trim()), 300);
    return () => clearTimeout(timer);
  }, [q]);

  useEffect(() => setPage(1), [filter, debouncedQ, pageSize]);

  const load = useCallback(async () => {
    if (!filtersReady) return;
    const current = ++requestId.current;
    try {
      const response = await api.get('/api/transaction-adjustments', {
        params: {
          page,
          page_size: pageSize,
          ...(adjustmentId ? { adjustment_id: adjustmentId } : {}),
          ...(filter !== 'All' ? { status: filter } : {}),
          ...(debouncedQ ? { q: debouncedQ } : {}),
        },
      });
      if (current !== requestId.current) return;
      setRows(response.data.items);
      setTotal(response.data.total);
      setPages(response.data.pages);
      setStatusCounts(response.data.status_counts);
      setOpenId(
        adjustmentId && response.data.items.some((row: Adjustment) => row.id === adjustmentId)
          ? adjustmentId
          : null
      );
      setError(null);
    } catch (e: any) {
      if (current !== requestId.current) return;
      setError(e?.response?.data?.detail ?? 'Unable to load correction queue.');
    }
  }, [adjustmentId, debouncedQ, filter, filtersReady, page, pageSize]);
  useEffect(() => {
    load();
    return () => {
      requestId.current += 1;
    };
  }, [load]);

  const decide = async (id: string, decision: 'approve' | 'reject', reason?: string) => {
    setBusy(true);
    try {
      await api.post(
        `/api/transaction-adjustments/${id}/${decision}`,
        decision === 'reject' ? { reason: reason?.trim() } : undefined
      );
      toast(decision === 'approve' ? 'Correction approved.' : 'Correction rejected.', 'success');
      setRejectingId(null);
      setRejectionReason('');
      await load();
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? `Unable to ${decision} correction.`);
    } finally {
      setBusy(false);
    }
  };

  const all = rows ?? [];
  const count = (s: Filter) =>
    s === 'All' ? Object.values(statusCounts).reduce((a, b) => a + b, 0) : (statusCounts[s] ?? 0);
  const shown = all;

  return (
    <div className="page-container">
      <PageHeader
        title="Corrections"
        subtitle="Review proposed transaction changes."
        actions={
          canProposeCorrection ? (
            <Button variant="primary" onClick={() => router.push('/corrections/new')}>
              New correction
            </Button>
          ) : null
        }
      />
      {error && (
        <Alert
          tone="error"
          onDismiss={() => setError(null)}
          action={
            <Button size="sm" onClick={load}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}
      <MetricGrid>
        <MetricTile
          label="Awaiting review"
          value={count('Proposed')}
          onClick={() => setFilter('Proposed')}
        />
        <MetricTile
          label="Approved"
          value={count('Approved')}
          onClick={() => setFilter('Approved')}
        />
        <MetricTile
          label="Rejected"
          value={count('Rejected')}
          onClick={() => setFilter('Rejected')}
        />
      </MetricGrid>
      {canReviewRegisterEvents && <RegisterEventCorrectionQueue />}
      <Card title={`Finance review queue (${formatNumber(total)})`}>
        <p className="hint">Select a correction to review its evidence and rationale.</p>
        <Toolbar>
          <FilterField label="Search">
            <input
              className="grow"
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search by type, person, transaction or rationale"
              aria-label="Search corrections"
            />
          </FilterField>
          {(q || adjustmentId) && (
            <Button
              size="sm"
              onClick={() => {
                setQ('');
                setDebouncedQ('');
                setAdjustmentId(null);
                setOpenId(null);
              }}
            >
              Clear search
            </Button>
          )}
        </Toolbar>
        <DataTable
          toolbar={
            <Segmented
              value={filter}
              onChange={(next) => setFilter(next as Filter)}
              options={FILTERS.map((x) => ({
                value: x,
                label: `${x === 'Proposed' ? 'Awaiting review' : x} ${count(x)}`,
              }))}
            />
          }
          columns={[
            {
              key: 'type',
              header: 'Correction',
              primary: true,
              render: (r) => (
                <>
                  {pretty(r.adjustment_type)}
                  <small className="act-sub" style={{ display: 'block' }}>
                    {r.proposed_by}
                  </small>
                </>
              ),
              csvValue: (r) => `${pretty(r.adjustment_type)} (${r.proposed_by})`,
            },
            {
              key: 'id',
              header: 'Correction ID',
              nowrap: true,
              render: (r) => <code>{r.id}</code>,
              csvValue: (r) => r.id,
            },
            {
              key: 'effect',
              header: 'Proposed effect',
              render: (r) => describe(r.adjustment_type, r.proposed_values),
              csvValue: (r) => describe(r.adjustment_type, r.proposed_values),
            },
            {
              key: 'when',
              header: 'Submitted',
              nowrap: true,
              render: (r) => formatDateTime(r.created_at, { dateStyle: 'medium' }),
              csvValue: (r) => r.created_at,
            },
            {
              key: 'status',
              header: 'Status',
              render: (r) => (
                <>
                  <Badge variant={statusVariant(r.status)} size="sm">
                    {statusLabel(r.status)}
                  </Badge>
                  {r.reviewed_by && (
                    <small className="act-sub" style={{ display: 'block' }}>
                      {r.reviewed_by}
                    </small>
                  )}
                </>
              ),
              csvValue: (r) =>
                `${statusLabel(r.status)}${r.reviewed_by ? ` · ${r.reviewed_by}` : ''}`,
            },
            {
              key: 'actions',
              header: '',
              stopRowClick: true,
              csvSkip: true,
              render: () => null,
            },
          ]}
          rows={rows === null ? null : shown}
          rowKey={(r) => r.id}
          onRowClick={(r) => {
            const next = openId === r.id ? null : r.id;
            setOpenId(next);
            setAdjustmentId(next);
          }}
          expandedKey={openId}
          renderDetail={(r) => (
            <dl className="kv">
              <dt>Why</dt>
              <dd>{r.rationale}</dd>
              <dt>Target</dt>
              <dd>
                {r.transaction_id ? (
                  <Link href={`/transactions/${encodeURIComponent(r.transaction_id)}`}>
                    Open transaction
                  </Link>
                ) : (
                  'New missing transaction'
                )}
              </dd>
              <dt>Submitted</dt>
              <dd>
                {formatDateTime(r.created_at)} by {r.proposed_by}
              </dd>
              {r.reviewed_by && (
                <>
                  <dt>Reviewed by</dt>
                  <dd>{r.reviewed_by}</dd>
                </>
              )}
              {r.review_reason && (
                <>
                  <dt>Rejection reason</dt>
                  <dd>{r.review_reason}</dd>
                </>
              )}
              <dt>Proposal</dt>
              <dd>
                {r.adjustment_type === 'Item' ? (
                  <dl className="kv">
                    <dt>Product line</dt>
                    <dd>{String(r.proposed_values.line_no ?? '—')}</dd>
                    <dt>Previous Product code</dt>
                    <dd>{String(r.proposed_values.before_item_code ?? 'Not recorded')}</dd>
                    <dt>Replacement Product</dt>
                    <dd>{String(r.proposed_values.item ?? 'Not recorded')}</dd>
                  </dl>
                ) : (
                  <StructuredValue value={r.proposed_values} />
                )}
              </dd>
              {r.status === 'Approved' && (
                <>
                  <dt>Next step</dt>
                  <dd>
                    Re-audit the affected transaction and re-total its Store Day. Review any linked
                    cases against the updated evidence.
                  </dd>
                </>
              )}
              {r.status === 'Proposed' && ['finance', 'admin'].includes(me?.role ?? '') && (
                <>
                  <dt>Decision</dt>
                  <dd>
                    <div className="action-buttons">
                      <Button
                        variant="primary"
                        size="sm"
                        disabled={busy || needsIndependentReviewer(r, me?.user)}
                        title={
                          needsIndependentReviewer(r, me?.user)
                            ? 'A different Finance user must approve this correction.'
                            : undefined
                        }
                        onClick={() => decide(r.id, 'approve')}
                      >
                        Approve
                      </Button>
                      <Button
                        size="sm"
                        disabled={busy}
                        onClick={() => {
                          setRejectingId(rejectingId === r.id ? null : r.id);
                          setRejectionReason('');
                        }}
                      >
                        Reject
                      </Button>
                      {needsIndependentReviewer(r, me?.user) && (
                        <small className="hint">
                          A different Finance user must approve this correction.
                        </small>
                      )}
                    </div>
                    {rejectingId === r.id && (
                      <div className="correction-rejection-form" aria-label="Reject correction">
                        <label htmlFor={`rejection-reason-${r.id}`}>Reason for rejection</label>
                        <textarea
                          id={`rejection-reason-${r.id}`}
                          value={rejectionReason}
                          maxLength={2000}
                          rows={3}
                          onChange={(event) => setRejectionReason(event.target.value)}
                        />
                        <div className="action-buttons">
                          <Button
                            variant="danger"
                            size="sm"
                            disabled={busy || !rejectionReason.trim()}
                            onClick={() => decide(r.id, 'reject', rejectionReason)}
                          >
                            Submit rejection
                          </Button>
                          <Button
                            size="sm"
                            disabled={busy}
                            onClick={() => {
                              setRejectingId(null);
                              setRejectionReason('');
                            }}
                          >
                            Cancel
                          </Button>
                        </div>
                      </div>
                    )}
                  </dd>
                </>
              )}
            </dl>
          )}
          emptyTitle={count('All') === 0 ? 'No corrections yet' : 'No corrections match'}
          emptyHint={
            count('All') === 0 ? 'Use "New correction" to propose the first one.' : undefined
          }
        />
        <Pager
          page={page}
          pages={pages}
          total={total}
          pageSize={pageSize}
          onPage={setPage}
          onPageSize={setPageSize}
        />
      </Card>
    </div>
  );
}
