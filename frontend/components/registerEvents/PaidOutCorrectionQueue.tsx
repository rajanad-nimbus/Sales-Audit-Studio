'use client';

import Link from 'next/link';
import { useCallback, useEffect, useRef, useState } from 'react';
import { api, money } from '@/lib/api';
import { formatDateTime, formatNumber } from '@/lib/preferences';
import { useToast } from '@/components/Feedback';
import {
  Alert,
  Badge,
  Button,
  Card,
  DataTable,
  Field,
  FilterField,
  Pager,
  Segmented,
  Toolbar,
} from '@/components/ui';

type Status = 'All' | 'Proposed' | 'Approved' | 'Rejected';
type RegisterEventCorrection = {
  id: string;
  event_id: string;
  proposed_values: {
    before: Record<string, string | null>;
    after: Record<string, string | null>;
  };
  rationale: string;
  status: Exclude<Status, 'All'>;
  proposed_by: string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  created_at: string;
  store_id: string;
  business_date: string;
  register_id: string | null;
  transaction_number: string;
  event_type: string;
  amount: string | null;
  currency: string;
};
type Response = {
  items: RegisterEventCorrection[];
  total: number;
  pages: number;
  page: number;
  page_size: number;
  status_counts: Record<string, number>;
};
const STATUSES: Status[] = ['All', 'Proposed', 'Approved', 'Rejected'];
const LABELS: Record<string, string> = {
  reason_code: 'Reason code',
  vendor_number: 'Vendor',
  vendor_invoice_number: 'Vendor invoice',
  proof_of_delivery_number: 'Proof of delivery',
  payment_reference_number: 'Payment reference',
};

export function RegisterEventCorrectionQueue() {
  const toast = useToast();
  const [result, setResult] = useState<Response | null>(null);
  const [status, setStatus] = useState<Status>('Proposed');
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(25);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [rejectionReasons, setRejectionReasons] = useState<Record<string, string>>({});
  const requestId = useRef(0);

  useEffect(() => {
    const timer = setTimeout(() => setQuery(search.trim()), 250);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => setPage(1), [status, query, pageSize]);

  const load = useCallback(async () => {
    const request = ++requestId.current;
    setLoading(true);
    setError(null);
    try {
      const { data } = await api.get<Response>('/api/register-events/detail-corrections', {
        params: {
          page,
          page_size: pageSize,
          ...(status !== 'All' ? { status } : {}),
          ...(query ? { q: query } : {}),
        },
      });
      if (request === requestId.current) setResult(data);
    } catch (e: any) {
      if (request === requestId.current)
        setError(e?.response?.data?.detail ?? 'Could not load register-event correction queue.');
    } finally {
      if (request === requestId.current) setLoading(false);
    }
  }, [page, pageSize, query, status]);
  useEffect(() => {
    void load();
    return () => {
      requestId.current += 1;
    };
  }, [load]);

  const review = async (id: string, action: 'approve' | 'reject', reason = '') => {
    setBusy(true);
    try {
      if (action === 'approve') {
        await api.post(`/api/register-events/detail-corrections/${id}/approve`);
      } else {
        if (!reason.trim()) return;
        await api.post(`/api/register-events/detail-corrections/${id}/reject`, {
          reason: reason.trim(),
        });
      }
      toast(
        action === 'approve' ? 'Register-event correction approved.' : 'Correction rejected.',
        'success'
      );
      await load();
    } catch (e: any) {
      setError(e?.response?.data?.detail ?? `Could not ${action} this correction.`);
    } finally {
      setBusy(false);
    }
  };

  const count = (value: Status) =>
    value === 'All'
      ? Object.values(result?.status_counts ?? {}).reduce((sum, n) => sum + n, 0)
      : (result?.status_counts[value] ?? 0);

  if (result && count('All') === 0 && !error && !loading) {
    return (
      <Card title="Register-event corrections">
        <p className="hint">
          No corrections yet. <Link href="/register-events">Review register events</Link> to propose
          one.
        </p>
      </Card>
    );
  }

  return (
    <Card title={`Register-event correction review (${formatNumber(result?.total ?? 0)})`}>
      <p className="hint">
        Review reason-code and paid-out metadata corrections against their source evidence. A
        different Finance user approves the correction; the original POS source record is retained.
      </p>
      {error && (
        <Alert
          tone="error"
          onDismiss={() => setError(null)}
          action={
            <Button size="sm" onClick={() => void load()}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}
      <Toolbar>
        <FilterField label="Search">
          <input
            className="grow"
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search store, register, transaction, proposer or reason"
            aria-label="Search register-event correction queue"
          />
        </FilterField>
      </Toolbar>
      <DataTable
        toolbar={
          <Segmented
            value={status}
            onChange={(value) => setStatus(value as Status)}
            options={STATUSES.map((value) => ({
              value,
              label: `${value === 'Proposed' ? 'Awaiting review' : value} ${count(value)}`,
            }))}
          />
        }
        columns={[
          {
            key: 'event',
            header: 'Register event',
            primary: true,
            render: (row: RegisterEventCorrection) => (
              <Link href={`/register-events?event_id=${encodeURIComponent(row.event_id)}`}>
                {row.store_id} · {row.business_date} · {row.register_id || 'No register'}
                <small className="act-sub" style={{ display: 'block' }}>
                  {row.event_type.replaceAll('_', ' ')} · Transaction {row.transaction_number} ·{' '}
                  {row.amount ? money(row.amount, row.currency) : 'No amount'}
                </small>
              </Link>
            ),
            csvValue: (row: RegisterEventCorrection) =>
              `${row.store_id} · ${row.business_date} · ${row.register_id || 'No register'} · ${row.event_type} · Transaction ${row.transaction_number}`,
          },
          {
            key: 'change',
            header: 'Proposed change',
            render: (row: RegisterEventCorrection) => (
              <div className="stack stack-xs">
                {Object.entries(row.proposed_values.after).map(([field, value]) => (
                  <span key={field}>
                    <b>{LABELS[field] ?? field}:</b> {row.proposed_values.before[field] || '—'} →{' '}
                    {value || '—'}
                  </span>
                ))}
              </div>
            ),
            csvValue: (row: RegisterEventCorrection) =>
              Object.entries(row.proposed_values.after)
                .map(
                  ([field, value]) =>
                    `${LABELS[field] ?? field}: ${row.proposed_values.before[field] || '—'} → ${value || '—'}`
                )
                .join('; '),
          },
          {
            key: 'proposer',
            header: 'Proposed by',
            render: (row: RegisterEventCorrection) => (
              <>
                {row.proposed_by}
                <small className="act-sub" style={{ display: 'block' }}>
                  {formatDateTime(row.created_at, { dateStyle: 'medium' })}
                </small>
              </>
            ),
            csvValue: (row: RegisterEventCorrection) =>
              `${row.proposed_by} · ${formatDateTime(row.created_at, { dateStyle: 'medium' })}`,
          },
          {
            key: 'status',
            header: 'Status',
            render: (row: RegisterEventCorrection) => (
              <div className="stack stack-xs">
                <Badge
                  variant={
                    row.status === 'Approved'
                      ? 'success'
                      : row.status === 'Rejected'
                        ? 'error'
                        : 'warning'
                  }
                  size="sm"
                >
                  {row.status === 'Proposed' ? 'Awaiting review' : row.status}
                </Badge>
                {row.reviewed_by && (
                  <small className="act-sub">
                    Reviewed by {row.reviewed_by}
                    {row.reviewed_at &&
                      ` · ${formatDateTime(row.reviewed_at, { dateStyle: 'medium' })}`}
                  </small>
                )}
              </div>
            ),
            csvValue: (row: RegisterEventCorrection) =>
              [
                row.status === 'Proposed' ? 'Awaiting review' : row.status,
                row.reviewed_by && `Reviewed by ${row.reviewed_by}`,
                row.reviewed_at && formatDateTime(row.reviewed_at, { dateStyle: 'medium' }),
              ]
                .filter(Boolean)
                .join(' · '),
          },
          {
            key: 'actions',
            header: '',
            stopRowClick: true,
            csvSkip: true,
            render: (row: RegisterEventCorrection) =>
              row.status === 'Proposed' && (
                <div className="stack stack-xs">
                  <Button size="sm" disabled={busy} onClick={() => void review(row.id, 'approve')}>
                    Approve
                  </Button>
                  <Field label="Rejection reason">
                    <input
                      value={rejectionReasons[row.id] ?? ''}
                      maxLength={2000}
                      onChange={(event) =>
                        setRejectionReasons((values) => ({
                          ...values,
                          [row.id]: event.target.value,
                        }))
                      }
                    />
                  </Field>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={busy || !rejectionReasons[row.id]?.trim()}
                    onClick={() => void review(row.id, 'reject', rejectionReasons[row.id] ?? '')}
                  >
                    Reject
                  </Button>
                </div>
              ),
          },
        ]}
        rows={loading ? null : (result?.items ?? null)}
        rowKey={(row: RegisterEventCorrection) => row.id}
        emptyTitle={
          count('All') === 0 ? 'No register-event corrections yet' : 'No corrections match'
        }
        emptyHint="Corrections proposed from a paid-in or paid-out event appear here for review."
      />
      {result && (
        <Pager
          page={page}
          pages={result.pages}
          total={result.total}
          pageSize={pageSize}
          onPage={setPage}
          onPageSize={setPageSize}
        />
      )}
    </Card>
  );
}
