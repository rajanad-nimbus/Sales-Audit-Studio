import { render, screen, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { AuditJobsPanel } from '@/components/diagnostics/AuditJobsPanel';
import { apiFailure, mockApi, tileValue } from '@/test/utils';

const PANEL = {
  queue_by_kind: { audit: 4, settle: 2 },
  oldest_pending_seconds: 2400,
  running: 3,
  workers_alive: 2,
  failed: 2,
  found_by_sweep: 5,
  degraded_reasons: ['audit_queue_stalled', 'audit_jobs_failed'],
  latency: [
    {
      business_date: '2026-10-09',
      audited: 100,
      within_1h: 96,
      within_2h: 99,
      share_within_1h: 0.96,
      share_within_2h: 0.99,
      late: [{ store_id: 'S42', minutes: 190, status: 'Done' }],
    },
    {
      business_date: '2026-10-08',
      audited: 100,
      within_1h: 100,
      within_2h: 100,
      share_within_1h: 1,
      share_within_2h: 1,
      late: [],
    },
  ],
  targets: { fast_minutes: 60, all_minutes: 120, share_fast: 0.95 },
  checked_at: '2026-10-10T12:00:00Z',
};

describe('AuditJobsPanel', () => {
  it('shows each figure from the live pipeline', async () => {
    mockApi({ 'GET /api/diagnostics/audit-jobs': PANEL });
    render(<AuditJobsPanel />);

    expect(await screen.findByText('Audit jobs')).toBeInTheDocument();
    expect(tileValue('Waiting')).toHaveTextContent('6');
    expect(tileValue('Running')).toHaveTextContent('3');
    expect(tileValue('Workers alive')).toHaveTextContent('2');
    expect(tileValue('Oldest waiting')).toHaveTextContent('40 min');
    expect(tileValue('Found by the sweep (24 h)')).toHaveTextContent('5');
    expect(screen.getByText(/audit 4 · settle 2/)).toBeInTheDocument();
    expect(screen.getByText(/queue is not being worked/i)).toBeInTheDocument();
  });

  it('links the failed count to the failed audits queue', async () => {
    mockApi({ 'GET /api/diagnostics/audit-jobs': PANEL });
    render(<AuditJobsPanel />);

    const link = await screen.findByRole('link', { name: /2 failed audit jobs/ });
    expect(link).toHaveAttribute('href', '/store-days?tab=failed-audits');
  });

  it('shows the share audited within one and two hours of close for each date, and the late ones', async () => {
    mockApi({ 'GET /api/diagnostics/audit-jobs': PANEL });
    render(<AuditJobsPanel />);

    const day = (await screen.findByText('2026-10-09')).closest('tr') as HTMLElement;
    expect(within(day).getByText('96%')).toBeInTheDocument();
    expect(within(day).getByText('99%')).toBeInTheDocument();
    expect(within(day).getByText(/S42 \(190 min\)/)).toBeInTheDocument();
    const clean = screen.getByText('2026-10-08').closest('tr') as HTMLElement;
    expect(within(clean).getAllByText('100%')).toHaveLength(2);
    expect(screen.getByText(/95% within 1 hour, all within 2 hours/)).toBeInTheDocument();
  });

  it('says plainly when nothing is wrong, and when it cannot load', async () => {
    mockApi({
      'GET /api/diagnostics/audit-jobs': {
        ...PANEL,
        queue_by_kind: {},
        failed: 0,
        oldest_pending_seconds: null,
        degraded_reasons: [],
      },
    });
    const { unmount } = render(<AuditJobsPanel />);
    expect(await screen.findByText('Nothing is waiting')).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /failed audit job/ })).toBeNull();
    unmount();

    mockApi({ 'GET /api/diagnostics/audit-jobs': apiFailure('boom', 500) });
    render(<AuditJobsPanel />);
    expect(await screen.findByText('boom')).toBeInTheDocument();
  });

  it('warns about default-partition rows and missing partitions in plain words', async () => {
    mockApi({
      'GET /api/diagnostics/audit-jobs': {
        ...PANEL,
        degraded_reasons: ['partition_default_rows', 'partitions_missing'],
      },
    });
    render(<AuditJobsPanel />);
    expect(await screen.findByText(/Rows landed in a default partition/)).toBeInTheDocument();
    expect(screen.getByText(/Upcoming monthly partitions are missing/)).toBeInTheDocument();
  });

  it('explains when jobs are waiting without an active worker', async () => {
    mockApi({
      'GET /api/diagnostics/audit-jobs': {
        ...PANEL,
        degraded_reasons: ['audit_workers_missing'],
      },
    });
    render(<AuditJobsPanel />);

    expect(
      await screen.findByText('Jobs are waiting, but no audit worker is active to process them.')
    ).toBeInTheDocument();
  });
});
