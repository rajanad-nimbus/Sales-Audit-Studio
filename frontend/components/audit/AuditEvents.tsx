'use client';

import { actorLabel } from '@/lib/activityUtil';
import { humanizeKey, statusLabel } from '@/lib/humanize';
import { useCallback, useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { api, AuditRow } from '@/lib/api';
import { CopyButton, SkeletonRows, useToast } from '@/components/Feedback';
import { CaseLink } from '@/components/MeProvider';
import { formatDateTime, formatNumber } from '@/lib/preferences';
import { SummaryIntro } from '@/components/summaries/SummaryIntro';
import { Alert, Button, DataTable, PageHeader } from '@/components/ui';

interface Verify {
  checked: number;
  intact: boolean;
  broken_events: number;
  first_broken_seq: number | null;
  head_hash: string | null;
  head_seq: number;
}

const eventFiltersFromUrl = () => {
  const search = typeof window === 'undefined' ? null : new URLSearchParams(window.location.search);
  return {
    event_type: search?.get('event_type') ?? '',
    actor: search?.get('event_actor') ?? '',
    q: search?.get('event_q') ?? '',
    date_from: search?.get('event_from') ?? '',
    date_to: search?.get('event_to') ?? '',
  };
};

export function AuditEventsView({ embedded = false }: { embedded?: boolean } = {}) {
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [types, setTypes] = useState<string[]>([]);
  const [total, setTotal] = useState(0);
  const [pages, setPages] = useState(1);
  const [page, setPage] = useState(() => {
    if (typeof window === 'undefined') return 1;
    const requested = Number(new URLSearchParams(window.location.search).get('event_page'));
    return Number.isInteger(requested) && requested > 0 ? requested : 1;
  });
  const [f, setF] = useState(eventFiltersFromUrl);
  const [v, setV] = useState<Verify | null>(null);
  const [checking, setChecking] = useState(false);
  const [verifyError, setVerifyError] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const requestId = useRef(0);
  const toast = useToast();

  const params = (extra: Record<string, string | number> = {}) => {
    const p = new URLSearchParams();
    Object.entries({ ...f, ...extra }).forEach(([k, val]) => {
      if (val !== '') p.set(k, String(val));
    });
    return p.toString();
  };
  const load = useCallback(async () => {
    const current = ++requestId.current;
    setLoaded(false);
    setRows([]);
    setTotal(0);
    setPages(1);
    setOpen(null);
    setError(null);
    try {
      const { data } = await api.get(`/api/audit/page?${params({ page, page_size: 50 })}`);
      if (current !== requestId.current) return;
      setRows(data.items);
      setTotal(data.total);
      setPages(data.pages);
      setTypes(data.event_types);
      setError(null);
    } catch {
      if (current === requestId.current) setError('Could not load the audit trail.');
    } finally {
      if (current === requestId.current) setLoaded(true);
    }
  }, [f, page]);
  const verify = useCallback(async () => {
    setChecking(true);
    setVerifyError(false);
    try {
      setV((await api.get('/api/audit/verify')).data);
    } catch {
      setV(null);
      setVerifyError(true);
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    void load();
    return () => {
      requestId.current += 1;
    };
  }, [load]);
  useEffect(() => {
    verify();
  }, [verify]);
  useEffect(() => {
    const url = new URL(window.location.href);
    const query = {
      event_type: f.event_type,
      event_actor: f.actor,
      event_q: f.q,
      event_from: f.date_from,
      event_to: f.date_to,
    };
    Object.entries(query).forEach(([key, value]) => {
      if (value) url.searchParams.set(key, value);
      else url.searchParams.delete(key);
    });
    if (page > 1) url.searchParams.set('event_page', String(page));
    else url.searchParams.delete('event_page');
    const search = url.searchParams.toString();
    window.history.replaceState(
      null,
      '',
      `${url.pathname}${search ? `?${search}` : ''}${url.hash}`
    );
  }, [f, page]);
  const download = async (format: 'csv' | 'json') => {
    try {
      const { data } = await api.get(`/api/audit/export?${params({ format })}`, {
        responseType: 'blob',
      });
      const a = document.createElement('a');
      const url = URL.createObjectURL(data);
      a.href = url;
      a.download = `audit-trail.${format}`;
      a.click();
      URL.revokeObjectURL(url);
      toast(`Exported audit-trail.${format} (filters applied).`, 'success');
    } catch {
      toast('Export failed.', 'error');
    }
  };
  const iso = (d: Date) => d.toISOString().slice(0, 10);
  const preset = (days: number | null) =>
    set(
      days === null
        ? { date_from: '', date_to: '' }
        : { date_from: iso(new Date(Date.now() - days * 86400000)), date_to: iso(new Date()) }
    );
  const activePreset =
    !f.date_from && !f.date_to
      ? null
      : f.date_to === iso(new Date())
        ? Math.round((Date.now() - new Date(f.date_from).getTime()) / 86400000)
        : -1;
  const hasFilter = Object.values(f).some(Boolean);
  const set = (patch: Partial<typeof f>) => {
    setF((x) => ({ ...x, ...patch }));
    setPage(1);
  };

  return (
    <div className="page-container">
      {embedded ? (
        <SummaryIntro
          actions={
            <>
              <Button size="sm" onClick={() => download('csv')}>
                Export filtered CSV
              </Button>
              <Button size="sm" onClick={() => download('json')}>
                Export filtered JSON
              </Button>
            </>
          }
        />
      ) : (
        <PageHeader
          title="Audit Trail"
          subtitle="Append-only. Each event is chained to the one before it."
          actions={
            <>
              <Button size="sm" onClick={() => download('csv')}>
                Export filtered CSV
              </Button>
              <Button size="sm" onClick={() => download('json')}>
                Export filtered JSON
              </Button>
            </>
          }
        />
      )}
      {error && (
        <Alert
          tone="error"
          action={
            <Button size="sm" variant="secondary" onClick={() => void load()}>
              Retry
            </Button>
          }
        >
          {error}
        </Alert>
      )}

      <div
        className={`ex-integrity ${v ? (v.checked === 0 ? 'empty' : v.intact ? 'ok' : 'bad') : ''}`}
      >
        {!v ? (
          verifyError ? (
            <>
              <b>Integrity not verified.</b> Verification could not be loaded.
            </>
          ) : (
            'Checking integrity…'
          )
        ) : v.checked === 0 ? (
          <>
            <b>Integrity not established.</b> The trail has no events to check.
          </>
        ) : v.intact ? (
          <>
            <b>Full audit chain intact.</b> {formatNumber(v.checked)} events verified across the
            entire trail, regardless of current filters. Head #{v.head_seq}:{' '}
            <code>{v.head_hash ? `${v.head_hash.slice(0, 16)}…` : 'Unavailable'}</code>
          </>
        ) : (
          <>
            <b>Full trail integrity problem.</b> {v.broken_events} event(s) do not match their
            recorded hash, starting at #{v.first_broken_seq}. Treat the trail as compromised and
            investigate. Filters do not limit this check.
          </>
        )}
        <button className="ac-link" onClick={verify} disabled={checking}>
          {checking ? 'Verifying…' : verifyError ? 'Retry verification' : 'Verify now'}
        </button>
      </div>

      <div className="ac-filters">
        <input
          className="ac-search"
          placeholder="Search descriptions"
          value={f.q}
          onChange={(e) => set({ q: e.target.value })}
          aria-label="Search"
        />
        <select
          value={f.event_type}
          onChange={(e) => set({ event_type: e.target.value })}
          aria-label="Event type"
        >
          <option value="">Any event</option>
          {types.map((t) => (
            <option key={t} value={t}>
              {humanizeKey(t)}
            </option>
          ))}
        </select>
        <input
          placeholder="Actor"
          value={f.actor}
          onChange={(e) => set({ actor: e.target.value })}
          aria-label="Actor"
          style={{ width: 150 }}
        />
        <span className="date-presets" role="group" aria-label="Date range">
          {(
            [
              ['Any time', null],
              ['Today', 0],
              ['7 days', 7],
              ['30 days', 30],
            ] as [string, number | null][]
          ).map(([label, d]) => (
            <button
              key={label}
              className={activePreset === d ? 'on' : ''}
              onClick={() => preset(d)}
            >
              {label}
            </button>
          ))}
        </span>
        <input
          type="date"
          value={f.date_from}
          max={f.date_to || undefined}
          onChange={(e) => set({ date_from: e.target.value })}
          aria-label="From date"
          title="From date"
        />
        <input
          type="date"
          value={f.date_to}
          min={f.date_from || undefined}
          onChange={(e) => set({ date_to: e.target.value })}
          aria-label="To date"
          title="To date"
        />
        {hasFilter && (
          <Button
            size="sm"

            onClick={() => {
              setF({ event_type: '', actor: '', q: '', date_from: '', date_to: '' });
              setPage(1);
            }}
          >
            Clear filters
          </Button>
        )}
      </div>

      {!loaded ? (
        <SkeletonRows rows={8} label="Loading audit trail" />
      ) : error ? null : (
        <DataTable
          columns={[
            {
              key: 'seq',
              header: '#',
              csvValue: (e) => e.seq,
              render: (e) => <span className="text-sm">{e.seq}</span>,
            },
            {
              key: 'time',
              header: 'Time',
              csvValue: (e) => e.created_at,
              render: (e) => <span className="text-sm nowrap">{formatDateTime(e.created_at)}</span>,
            },
            {
              key: 'event',
              header: 'Event',
              csvValue: (e) => humanizeKey(e.event_type),
              render: (e) => (
                <span
                  className={`badge badge-sm ${/FAIL|ERROR|REJECT|BREACH|QUARANTIN/i.test(e.event_type) ? 'badge-error' : /APPROV|CLOSED|COMPLETE|VALIDAT|RESOLV/i.test(e.event_type) ? 'badge-success' : /CREATED|RAISED|RECEIVED|EXPORT/i.test(e.event_type) ? 'badge-info' : 'badge-secondary'}`}
                >
                  {statusLabel(String(humanizeKey(e.event_type)))}
                </span>
              ),
            },
            {
              key: 'actor',
              header: 'Actor',
              csvValue: (e) => actorLabel(e.actor),
              render: (e) => <span title={e.actor}>{actorLabel(e.actor)}</span>,
            },
            {
              key: 'what',
              header: 'What happened',
              csvValue: (e) => e.description,
              render: (e) => e.description,
            },
            {
              key: 'case',
              header: 'Case',
              stopRowClick: true,
              csvValue: (e) => e.case_id ?? '',
              render: (e) => (e.case_id ? <CaseLink id={e.case_id}>Open</CaseLink> : '-'),
            },
            {
              key: 'hash',
              header: 'Hash',
              csvValue: (e) => e.hash?.slice(0, 8) ?? '',
              render: (e) => <code>{e.hash?.slice(0, 8)}</code>,
            },
          ]}
          rows={rows}
          csvFileName="audit-trail-visible.csv"
          rowKey={(e) => String(e.id)}
          onRowClick={(e) => setOpen(open === e.id ? null : e.id)}
          rowClassName={(e) => `ac-row ${open === e.id ? 'open' : ''}`}
          expandedKey={open === null ? null : String(open)}
          detailClassName="ex-detail"
          renderDetail={(e) => (
            <>
              <div>
                Hash <code>{e.hash}</code> <CopyButton value={e.hash ?? ''} />
              </div>
              <div>
                Previous <code>{e.prev_hash ?? 'None (first entry)'}</code>
              </div>
              <div>
                Object {humanizeKey(e.object_type)}{' '}
                <code title={e.object_id}>{e.object_id.slice(0, 8)}</code>
              </div>
            </>
          )}
          emptyTitle={hasFilter ? 'No events match the filters.' : 'No events recorded.'}
          footer={
            <div className="ac-pager pager-sticky">
              <span>{formatNumber(total)} event(s)</span>
              <span className="ac-spacer" />
              <Button
                size="sm"

                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
              >
                Previous
              </Button>
              <span>
                Page {page} of {formatNumber(pages)}
              </span>
              <Button
                size="sm"

                disabled={page >= pages}
                onClick={() => setPage(page + 1)}
              >
                Next
              </Button>
            </div>
          }
        />
      )}
    </div>
  );
}
