'use client';
import Link from 'next/link';
import { useCallback, useState } from 'react';
import { api } from '@/lib/api';
import { useLive } from '@/lib/sync';
import { Alert, Badge, DataTable, MetricGrid, MetricTile } from '@/components/ui';
import { apiError } from '@/lib/storeDays';

interface LateAudit {
  store_id: string;
  minutes: number;
  status: string;
}
interface DateLatency {
  business_date: string;
  audited: number;
  share_within_1h: number;
  share_within_2h: number;
  late: LateAudit[];
}
interface Panel {
  queue_by_kind: Record<string, number>;
  oldest_pending_seconds: number | null;
  running: number;
  workers_alive: number;
  failed: number;
  found_by_sweep: number;
  degraded_reasons: string[];
  latency: DateLatency[];
  targets: { fast_minutes: number; all_minutes: number; share_fast: number };
}

const percent = (share: number) => `${Math.round(share * 100)}%`;
const minutes = (seconds: number) => `${Math.floor(seconds / 60)} min`;
const REASON: Record<string, string> = {
  audit_queue_stalled: 'The queue is not being worked: the oldest job has waited over 30 minutes.',
  audit_workers_silent: 'Jobs are running but no worker has renewed its lease in 5 minutes.',
  audit_workers_missing: 'Jobs are waiting, but no audit worker is active to process them.',
  audit_jobs_failed: 'At least one audit job has failed and needs a retry.',
  partition_default_rows:
    'Rows landed in a default partition: their month has no partition yet. Create it before more data arrives.',
  partitions_missing:
    'Upcoming monthly partitions are missing. The worker timer creates them; check the workers.',
};

/** The audit job pipeline on System Health: the queue, its workers, failures, and how fast audits follow the close. */
export function AuditJobsPanel() {
  const [panel, setPanel] = useState<Panel | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setPanel((await api.get<Panel>('/api/diagnostics/audit-jobs')).data);
      setError(null);
    } catch (e) {
      setError(apiError(e, 'Could not load the audit job figures.'));
    }
  }, []);
  useLive(() => void load(), 60000);

  const waiting = panel ? Object.values(panel.queue_by_kind).reduce((a, b) => a + b, 0) : null;
  const byKind = panel
    ? Object.entries(panel.queue_by_kind)
        .map(([kind, n]) => `${kind} ${n}`)
        .join(' · ')
    : '';

  return (
    <div className="page-container" id="audit-jobs">
      <h2>Audit jobs</h2>
      {error && <Alert tone="error">{error}</Alert>}
      {panel?.degraded_reasons.map((reason) => (
        <Alert key={reason} tone="warning">
          {REASON[reason] ?? reason}
        </Alert>
      ))}
      <MetricGrid>
        <MetricTile label="Waiting" value={waiting ?? '—'} />
        <MetricTile label="Running" value={panel?.running ?? '—'} />
        <MetricTile label="Workers alive" value={panel?.workers_alive ?? '—'} />
        <MetricTile
          label="Oldest waiting"
          value={
            panel
              ? panel.oldest_pending_seconds === null
                ? '—'
                : minutes(panel.oldest_pending_seconds)
              : '—'
          }
        />
        <MetricTile label="Found by the sweep (24 h)" value={panel?.found_by_sweep ?? '—'} />
      </MetricGrid>
      {panel && (
        <p className="hint">
          {waiting ? `Waiting: ${byKind}.` : 'Nothing is waiting'}{' '}
          {panel.failed > 0 && (
            <Link href="/store-days?tab=failed-audits">
              {panel.failed} failed audit {panel.failed === 1 ? 'job' : 'jobs'}
            </Link>
          )}
        </p>
      )}
      <p className="hint">
        Share of each date&apos;s store-days audited within 1 hour and 2 hours of close (target{' '}
        {percent(panel?.targets.share_fast ?? 0.95)} within 1 hour, all within 2 hours). A re-audit
        is timed from when it was asked for.
      </p>
      <DataTable
        rows={panel ? panel.latency : error ? [] : null}
        rowKey={(d: DateLatency) => d.business_date}
        failed={!!error}
        emptyTitle="No audits yet in the last 30 days"
        columns={[
          {
            key: 'date',
            header: 'Business date',
            primary: true,
            nowrap: true,
            render: (d: DateLatency) => d.business_date,
          },
          { key: 'n', header: 'Audits', numeric: true, render: (d: DateLatency) => d.audited },
          {
            key: 'h1',
            header: 'Within 1 hour',
            numeric: true,
            render: (d: DateLatency) => percent(d.share_within_1h),
          },
          {
            key: 'h2',
            header: 'Within 2 hours',
            numeric: true,
            render: (d: DateLatency) => percent(d.share_within_2h),
          },
          {
            key: 'late',
            header: 'Late',
            render: (d: DateLatency) =>
              d.late.length === 0 ? (
                <span className="hint">None</span>
              ) : (
                <span>
                  {d.late.map((l, i) => (
                    <Badge key={`${l.store_id}-${i}`} variant="warning" size="sm">
                      {l.store_id} ({l.minutes} min)
                    </Badge>
                  ))}
                </span>
              ),
          },
        ]}
      />
    </div>
  );
}
