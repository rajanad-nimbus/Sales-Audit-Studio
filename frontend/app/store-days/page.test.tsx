import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ ...nav, back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/store-days',
  useSearchParams: () => new URLSearchParams(),
}));
import StoreDaysPage from '@/app/store-days/page';
import { ME, WithHeaders, apiFailure, calls, renderAs, tileValue } from '@/test/utils';
import type { Routes } from '@/test/utils';

vi.mock('@/components/StoreSelect', async () => ({
  StoreSelect: (await import('@/test/storeSelect')).FakeStoreSelect,
}));

const readiness = (ingest: string, audit: string, exportState: string, ready = false) => ({
  data_status:
    ingest === 'Complete'
      ? 'Fully Loaded'
      : ingest === 'No data'
        ? 'Ready for Import'
        : 'Partially Loaded',
  data_status_detail: `data load ${ingest}`,
  ingest: { state: ingest, transactions: 5, detail: `data ${ingest}` },
  audit: {
    state: audit,
    open_cases: 0,
    unexplained_variances: 0,
    detail: `audit ${audit}`,
  },
  export: { state: exportState, records: 0, pending: 0, acknowledged: 0 },
  ready_to_close: ready,
  operational_close_ready: ready,
});
const day = (store: string, date: string, status: string, r: ReturnType<typeof readiness>) => ({
  store_id: store,
  business_date: date,
  status,
  audit_version: 1,
  totals_stale: false,
  readiness: r,
});

const DAYS = [
  day('S1', '2026-10-02', 'Auditing', readiness('Complete', 'Clean', 'Not exported', true)),
  day('S2', '2026-10-02', 'Auditing', readiness('Incomplete', 'Needs attention', 'Not exported')),
  day('S3', '2026-10-01', 'Closed', readiness('Complete', 'Clean', 'Final')),
];
const SUMMARY = {
  total: 1240,
  by_status: { Auditing: 900, Closed: 340 },
  totals_stale: 17,
};
const late = (store: string, open = true) => ({
  store_id: store,
  business_date: '2026-10-02',
  store_day_open: open,
  state: open ? 'Incomplete' : 'No data',
  transactions: open ? 3 : 0,
  detail: open ? 'Fewer transactions arrived than the control total' : 'No transactions yet',
});
const ATTENTION = {
  business_date: '2026-10-02',
  expected_stores: 3000,
  late_stores: [late('S2'), late('S9', false)],
  late_total: 2750,
  late_page: 1,
  late_page_size: 100,
  stuck_after_days: 3,
  stuck_store_days: [
    {
      ...DAYS[1],
      days_open: 6,
      holding_back: ['Source reconciliation: Incomplete', 'POS Day Close'],
    },
  ],
  stuck_truncated: false,
  close_summary: { closed_automatically: 2940, closed_by_person: 10, open: 40, not_opened: 10 },
};
const STATUS_HISTORY = {
  start_date: '2026-09-26',
  end_date: '2026-10-02',
  items: [
    {
      business_date: '2026-10-02',
      open_days: 3,
      not_audited_days: 2,
      not_loaded_days: 1,
      partially_loaded_days: 1,
    },
  ],
  open_days: 3,
  not_audited_days: 2,
  not_loaded_days: 1,
  partially_loaded_days: 1,
};
const routes = (extra: Routes = {}): Routes => ({
  'GET /api/store-days': (config) =>
    new WithHeaders(DAYS, {
      'x-has-more':
        (config?.params as { page?: number } | undefined)?.page === 2 ? 'false' : 'true',
    }),
  'GET /api/store-days/summary': SUMMARY,
  'GET /api/store-days/attention': ATTENTION,
  'GET /api/store-days/status-history': STATUS_HISTORY,
  ...extra,
});
const listParams = () => calls('get', '/api/store-days').at(-1)?.[1]?.params;
const thirtyDaysAgo = () => new Date(Date.now() - 30 * 86400000).toISOString().slice(0, 10);

describe('Store Days page: showing a large list', () => {
  it('does not leave rows from the previous filter visible after the next Store Day request fails', async () => {
    const user = userEvent.setup();
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({
        'GET /api/store-days': (config) =>
          (config?.params as { store_id?: string } | undefined)?.store_id === 'S1'
            ? apiFailure('temporary failure', 503)
            : new WithHeaders(DAYS, { 'x-has-more': 'true' }),
        'GET /api/store-days/summary': (config) =>
          (config?.params as { store_id?: string } | undefined)?.store_id === 'S1'
            ? apiFailure('temporary failure', 503)
            : SUMMARY,
      })
    );
    expect(await screen.findByText('S2', { selector: 'a' })).toBeInTheDocument();

    await user.selectOptions(screen.getByRole('combobox', { name: 'All stores' }), 'S1');
    expect(await screen.findByText('temporary failure')).toBeInTheDocument();
    expect(screen.queryByText('S2', { selector: 'a' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
  });

  it('loads and displays the dashboard-wide seven-day open Store Day history', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await userEvent.click(await screen.findByRole('tab', { name: /7-day status history/ }));

    expect((await screen.findAllByText('Open Store Days')).length).toBeGreaterThan(0);
    expect(screen.getByText('2026-09-26 through 2026-10-02')).toBeInTheDocument();
    expect(
      screen.getByRole('group', { name: 'Open Store Days by business date' })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('group', { name: 'Partially loaded by business date' })
    ).toBeInTheDocument();
    expect(screen.getByText('2026-10-02', { selector: 'a' })).toHaveAttribute(
      'href',
      '/store-days?date_from=2026-10-02&date_to=2026-10-02&tab=days'
    );
    expect(calls('get', '/api/store-days/status-history').at(-1)?.[1]?.params).toMatchObject({
      business_date: expect.any(String),
    });
  });

  it('lists failed audit jobs for Finance and retries one', async () => {
    let failed = [
      {
        id: 'job-1',
        kind: 'audit',
        store_id: 'S2',
        business_date: '2026-10-01',
        attempts: 5,
        error: 'Audit job failed (RuntimeError)',
        failed_at: '2026-10-02T03:00:00Z',
      },
    ];
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({
        'GET /api/audit-jobs/failed': () => ({ items: failed }),
        'POST /api/audit-jobs/job-1/retry': () => {
          failed = [];
          return { id: 'job-1' };
        },
      })
    );

    await userEvent.click(await screen.findByRole('tab', { name: /Failed audits/ }));
    expect(await screen.findByText('Audit job failed (RuntimeError)')).toBeVisible();
    expect(screen.getByText('2026-10-01')).toBeVisible();
    const failedRow = screen.getByRole('row', { name: /S2.*2026-10-01/ });
    expect(within(failedRow).getByRole('cell', { name: 'S2' })).toHaveClass('nowrap');
    expect(screen.queryByRole('button', { name: /skip|dismiss/i })).toBeNull();

    await userEvent.click(
      screen.getByRole('button', { name: 'Retry audit job for S2 on 2026-10-01' })
    );

    await waitFor(() => expect(calls('post', '/api/audit-jobs/job-1/retry')).toHaveLength(1));
    expect(await screen.findByText('No audit has failed')).toBeVisible();
  });

  it('holds an audit retry until the approved rule release is restored', async () => {
    await renderAs(
      <StoreDaysPage />,
      ME('it'),
      routes({
        'GET /api/audit-jobs/failed': {
          items: [
            {
              id: 'job-policy-missing',
              kind: 'audit',
              store_id: 'S2',
              business_date: '2026-10-01',
              attempts: 1,
              error: 'Audit job failed (AuditRulesUnavailable)',
              failed_at: '2026-10-02T03:00:00Z',
              retry_blocker:
                'No approved Sales Audit rule release is loaded. Restore approved rules before retrying this audit.',
            },
          ],
        },
      })
    );

    await userEvent.click(await screen.findByRole('tab', { name: /Failed audits/ }));

    expect(await screen.findByText('Audit job failed (AuditRulesUnavailable)')).toBeVisible();
    const blocker = screen
      .getByText('Waiting for approved rules')
      .closest('[role="status"]') as HTMLElement;
    expect(blocker).toHaveTextContent(/Waiting for approved rules/);
    expect(blocker).toHaveTextContent(/Restore approved rules before retrying/);
    expect(within(blocker!).getByRole('link', { name: 'View System Health' })).toHaveAttribute(
      'href',
      '/diagnostics/health'
    );
    expect(screen.getByText(/Resolve the listed blocker before retrying/)).toBeVisible();
    expect(screen.queryByText(/Retry puts one back in the queue/)).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Retry audit job for S2 on 2026-10-01' })
    ).not.toBeInTheDocument();
    expect(calls('post', '/api/audit-jobs/job-policy-missing/retry')).toHaveLength(0);
  });

  it('does not show the failed audits queue to an analyst', async () => {
    await renderAs(<StoreDaysPage />, ME('analyst'), routes());

    await screen.findByRole('tab', { name: /Late stores/ });
    expect(screen.queryByRole('tab', { name: /Failed audits/ })).toBeNull();
    expect(calls('get', '/api/audit-jobs/failed')).toHaveLength(0);
  });

  it('shows readiness for the page of store days it was given', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());

    expect(screen.getByRole('columnheader', { name: 'Audit status' })).toBeInTheDocument();
    expect(
      screen.queryByText('Download visible CSV', { selector: 'button' })
    ).not.toBeInTheDocument();
    const s2 = (await screen.findByText('S2', { selector: 'a' })).closest('tr') as HTMLElement;
    expect(within(s2).getByText('Oct 2, 2026')).toHaveAttribute('dateTime', '2026-10-02');
    expect(within(s2).getByText('Incomplete')).toBeInTheDocument();
    expect(within(s2).getByText('Needs attention')).toBeInTheDocument();
    const s3 = screen.getByText('S3', { selector: 'a' }).closest('tr') as HTMLElement;
    expect(within(s3).getByText('Final')).toBeInTheDocument();
  });

  it('shows open case and unexplained variance counts in the Store Day queue', async () => {
    const needsReview = {
      ...DAYS[1],
      readiness: {
        ...DAYS[1].readiness,
        audit: {
          ...DAYS[1].readiness.audit,
          open_cases: 2,
          unexplained_variances: 1,
        },
      },
    };
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({
        'GET /api/store-days': new WithHeaders([needsReview], { 'x-has-more': 'false' }),
      })
    );

    const row = (await screen.findByText('S2', { selector: 'a' })).closest('tr') as HTMLElement;
    expect(within(row).getByRole('link', { name: '2 open cases' })).toHaveAttribute(
      'href',
      '/cases?store=S2&date_from=2026-10-02&date_to=2026-10-02'
    );
    expect(within(row).getByRole('link', { name: '1 unexplained variance' })).toHaveAttribute(
      'href',
      '/store-days/S2/2026-10-02?tab=totals'
    );
    expect(within(row).queryByRole('link', { name: 'Sign-off needed' })).not.toBeInTheDocument();
  });

  it('shows stale totals but does not imply sign-off is available before they are refreshed', async () => {
    const blocked = {
      ...DAYS[1],
      totals_stale: true,
      readiness: {
        ...DAYS[1].readiness,
        audit: { ...DAYS[1].readiness.audit },
      },
    };
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({ 'GET /api/store-days': new WithHeaders([blocked], { 'x-has-more': 'false' }) })
    );

    const row = (await screen.findByText('S2', { selector: 'a' })).closest('tr') as HTMLElement;
    expect(within(row).getByRole('link', { name: 'Totals out of date' })).toHaveAttribute(
      'href',
      '/store-days/S2/2026-10-02?tab=totals'
    );
    expect(within(row).queryByRole('link', { name: 'Sign-off needed' })).not.toBeInTheDocument();
  });

  it('labels a Store Day with no received source data as awaiting data', async () => {
    const noDataDay = day('S4', '2026-10-03', 'Open', {
      ...readiness('No data', 'Not audited', 'Not exported'),
      data_status_detail: 'No source data has been received for this Store Day',
    });
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({ 'GET /api/store-days': [noDataDay] })
    );

    const row = (await screen.findByText('S4', { selector: 'a' })).closest('tr') as HTMLElement;
    expect(within(row).getByText('Awaiting data')).toBeVisible();
    expect(within(row).queryByText('Ready for import')).not.toBeInTheDocument();
    expect(within(row).getByText('No data')).toBeVisible();
    expect(within(row).getByText('Awaiting data')).toHaveAttribute(
      'title',
      'No source data has been received for this Store Day'
    );
  });

  it('asks for one page of the last 30 days, and counts every store day with the same filters', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });

    expect(listParams()).toEqual({
      store_id: undefined,
      date_from: thirtyDaysAgo(),
      date_to: undefined,
      q: undefined,
      status: undefined,
      limit: 50,
      page: 1,
    });
    // The summary sees the same filters, but not the status, so every status keeps its count.
    expect(calls('get', '/api/store-days/summary').at(-1)?.[1]?.params).toEqual({
      store_id: undefined,
      date_from: thirtyDaysAgo(),
      date_to: undefined,
      q: undefined,
    });
  });

  it('shows exact counts from the server, not counts of the rows on screen', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });

    expect(tileValue('Store Days')).toHaveTextContent('1,240');
    expect(tileValue('Not closed')).toHaveTextContent('900');
    expect(tileValue('Operationally closed')).toHaveTextContent('340');
    expect(tileValue('Totals out of date')).toHaveTextContent('17');
    expect(screen.getByRole('tab', { name: 'Store Days' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /^All$/ })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Auditing 900' })).toBeInTheDocument();
    expect(
      screen.getByText(
        /On this page: 1 operationally ready · 1 needing source follow-up · 1 needing audit follow-up/
      )
    ).toBeInTheDocument();
  });

  it('filters in the database: a status, a store and a date range are sent, not applied to the page', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });

    await userEvent.click(screen.getByRole('button', { name: 'Operationally closed 340' }));
    await waitFor(() => expect(listParams()).toMatchObject({ status: 'Closed', page: 1 }));
    await userEvent.selectOptions(screen.getByLabelText('All stores'), 'S2');
    await waitFor(() => expect(listParams()).toMatchObject({ status: 'Closed', store_id: 'S2' }));
    expect(screen.getByLabelText('Business date from')).toBeVisible();
    expect(screen.getByLabelText('Business date to')).toBeVisible();
    await userEvent.clear(screen.getByLabelText('Business date from'));
    await userEvent.type(screen.getByLabelText('Business date from'), '2026-01-01');
    await waitFor(() => expect(listParams()).toMatchObject({ date_from: '2026-01-01' }));
    // Every filter change reloads the counts too.
    expect(calls('get', '/api/store-days/summary').at(-1)?.[1]?.params).toMatchObject({
      store_id: 'S2',
      date_from: '2026-01-01',
    });
  });

  it('offers and sends the HQ Errors Pending readiness filter', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });

    await userEvent.click(screen.getByRole('button', { name: /More filters/ }));
    await userEvent.selectOptions(screen.getByLabelText('Audit status'), 'HQ Errors Pending');

    await waitFor(() =>
      expect(listParams()).toMatchObject({ audit_status: 'HQ Errors Pending', page: 1 })
    );
    expect(calls('get', '/api/store-days/summary').at(-1)?.[1]?.params).toMatchObject({
      audit_status: 'HQ Errors Pending',
    });
  });

  it('shows a generic not-audited filter label and preserves the backend status value', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });

    await userEvent.click(screen.getByRole('button', { name: /More filters/ }));
    expect(screen.getByRole('option', { name: 'Not audited' })).toHaveValue('Unaudited');
    await userEvent.selectOptions(screen.getByLabelText('Audit status'), 'Unaudited');

    await waitFor(() => expect(listParams()).toMatchObject({ audit_status: 'Unaudited', page: 1 }));
    expect(calls('get', '/api/store-days/summary').at(-1)?.[1]?.params).toMatchObject({
      audit_status: 'Unaudited',
    });
  });

  it('filters by data status independently of source reconciliation', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });

    const s1 = screen.getByText('S1', { selector: 'a' }).closest('tr') as HTMLElement;
    expect(within(s1).getByText('Fully loaded')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /More filters/ }));
    await userEvent.selectOptions(screen.getByLabelText('Data status'), 'Fully Loaded');
    await waitFor(() =>
      expect(listParams()).toMatchObject({ data_status: 'Fully Loaded', page: 1 })
    );
    expect(calls('get', '/api/store-days/summary').at(-1)?.[1]?.params).toMatchObject({
      data_status: 'Fully Loaded',
    });
  });

  it('searches after a pause rather than on every keystroke, and starts again from page 1', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(listParams()).toMatchObject({ page: 2 }));
    const before = calls('get', '/api/store-days').length;

    await userEvent.type(screen.getByLabelText('Search Store Days'), 'S02');
    await waitFor(() => expect(listParams()).toMatchObject({ q: 'S02', page: 1 }));
    // Three keystrokes were one search, not three.
    expect(calls('get', '/api/store-days').length - before).toBeLessThanOrEqual(2);
  });

  it('pages through the list with no total to count', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });
    expect(screen.getByRole('button', { name: 'Previous' })).toBeDisabled();

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(listParams()).toMatchObject({ page: 2 }));
    expect(await screen.findByText('Page 2')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled(); // the server said no more
    await userEvent.click(screen.getByRole('button', { name: 'Previous' }));
    await waitFor(() => expect(listParams()).toMatchObject({ page: 1 }));
  });

  it('changes the page size and returns to the first page', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(listParams()).toMatchObject({ page: 2 }));

    await userEvent.selectOptions(screen.getByLabelText('Rows per page'), '200');
    await waitFor(() => expect(listParams()).toMatchObject({ limit: 200, page: 1 }));
  });

  it('says when nothing matches, and how to widen it', async () => {
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({
        'GET /api/store-days': new WithHeaders([], { 'x-has-more': 'false' }),
        'GET /api/store-days/summary': { total: 0, by_status: {}, totals_stale: 0 },
      })
    );
    expect(await screen.findByText('No Store Days in this range')).toBeInTheDocument();
    expect(screen.getByText(/Widen the date range/)).toBeInTheDocument();
  });

  it('hides Open Store Day from roles that cannot open one', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await screen.findByText('S2', { selector: 'a' });
    expect(screen.queryByRole('button', { name: 'Open Store Day' })).not.toBeInTheDocument();
  });

  it('lets a Sales Auditor open a store day', async () => {
    await renderAs(<StoreDaysPage />, ME('analyst'), routes());
    await screen.findByText('S2', { selector: 'a' });
    expect(screen.getByRole('button', { name: 'Open Store Day' })).toBeInTheDocument();
  });

  it('lets a Sales Auditor filter the assigned queue by HQ Errors Pending', async () => {
    await renderAs(<StoreDaysPage />, ME('analyst', 'store.auditor'), routes());
    await screen.findByText('S2', { selector: 'a' });

    await userEvent.click(screen.getByRole('button', { name: /More filters/ }));
    await userEvent.selectOptions(screen.getByLabelText('Audit status'), 'HQ Errors Pending');

    await waitFor(() =>
      expect(listParams()).toMatchObject({ audit_status: 'HQ Errors Pending', page: 1 })
    );
    expect(calls('get', '/api/store-days/summary').at(-1)?.[1]?.params).toMatchObject({
      audit_status: 'HQ Errors Pending',
    });
  });

  it('shows a retryable error instead of presenting a failed queue load as empty', async () => {
    let shouldFail = true;
    await renderAs(
      <StoreDaysPage />,
      ME('analyst', 'store.auditor'),
      routes({
        'GET /api/store-days': () =>
          shouldFail
            ? apiFailure('Store Day access is unavailable.', 503)
            : new WithHeaders(DAYS, { 'x-has-more': 'false' }),
      })
    );
    expect(await screen.findByText('Store Day access is unavailable.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();

    shouldFail = false;
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(await screen.findByText('S2', { selector: 'a' })).toBeInTheDocument();
    expect(screen.queryByText('Store Day access is unavailable.')).not.toBeInTheDocument();
  });
});

describe('Store Days page: opening a row', () => {
  it('goes to the store day when a row is clicked, without expanding it in place', async () => {
    nav.push.mockClear();
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    const row = (await screen.findByText('S2', { selector: 'a' })).closest('tr') as HTMLElement;
    await userEvent.click(within(row).getByTitle('2026-10-02'));
    expect(nav.push).toHaveBeenCalledWith('/store-days/S2/2026-10-02');
    expect(row).not.toHaveAttribute('aria-expanded');
    expect(calls('get', '/api/store-days/S2/2026-10-02/brief')).toHaveLength(0);
  });

  it('keeps the store link for going to the full day', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    const link = await screen.findByText('S2', { selector: 'a' });
    expect(link).toHaveAttribute('href', '/store-days/S2/2026-10-02');
  });
});

describe('Store Days page: late and stuck stores at scale', () => {
  it('shows the true number of late stores, a page at a time', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await userEvent.click(await screen.findByRole('tab', { name: /Late stores/ }));

    expect(
      await screen.findByText('Fewer transactions arrived than the control total')
    ).toBeInTheDocument();
    expect(screen.getByText('2,750 of 3,000 active stores')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Late stores, 2,750 items' })).toBeInTheDocument();
    expect(screen.getByText(/1–100 of 2,750/)).toBeInTheDocument();
    const s9 = screen.getByText('S9').closest('tr') as HTMLElement;
    expect(within(s9).getByText('Not opened')).toBeInTheDocument();
  });

  it('asks the server for the next page of late stores, and for a different date from page 1', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await userEvent.click(await screen.findByRole('tab', { name: /Late stores/ }));
    await screen.findByText(/1–100 of 2,750/);

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(calls('get', '/api/store-days/attention').at(-1)?.[1]?.params).toMatchObject({
        late_page: 2,
        late_page_size: 100,
      })
    );
    await userEvent.clear(screen.getByLabelText('Business date'));
    await userEvent.type(screen.getByLabelText('Business date'), '2026-10-01');
    await waitFor(() =>
      expect(calls('get', '/api/store-days/attention').at(-1)?.[1]?.params).toMatchObject({
        business_date: '2026-10-01',
        late_page: 1,
      })
    );
  });

  it('summarises how the business date closed', async () => {
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    expect(
      await screen.findByText(
        /2,940 of 3,000 active stores closed automatically · 10 closed by a person · 40 open · 10 with no Store Day/
      )
    ).toBeInTheDocument();
  });

  it('marks the Needs review count as a lower bound when older days are truncated', async () => {
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({
        'GET /api/store-days/attention': { ...ATTENTION, stuck_truncated: true },
      })
    );
    expect(await screen.findByRole('tab', { name: 'Needs review, 1+ items' })).toBeVisible();
    await userEvent.click(screen.getByRole('tab', { name: 'Needs review, 1+ items' }));
    expect(screen.getByText('Showing the oldest 1')).toBeVisible();
  });

  it('opens a stuck store day on its own page and reloads for another age', async () => {
    nav.push.mockClear();
    await renderAs(<StoreDaysPage />, ME('finance'), routes());
    await userEvent.click(await screen.findByRole('tab', { name: /Needs review/ }));
    const stuckRow = (await screen.findAllByRole('row')).find((row) =>
      row.textContent?.includes('Source reconciliation: incomplete')
    );
    if (!stuckRow) throw new Error('Expected a Store Day row with blocker details');
    expect(within(stuckRow).getByText(/Source reconciliation: incomplete/i)).toBeVisible();
    expect(within(stuckRow).getByText('POS day close')).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Download all days needing review' })
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();

    await userEvent.click(within(stuckRow).getByText(/Source reconciliation: incomplete/i));
    expect(nav.push).toHaveBeenCalledWith('/store-days/S2/2026-10-02');

    await userEvent.click(screen.getByRole('button', { name: 'Open over 7 days' }));
    await waitFor(() =>
      expect(calls('get', '/api/store-days/attention').at(-1)?.[1]?.params).toMatchObject({
        stuck_after_days: 7,
      })
    );
  });

  it('still lists the store days when the attention lists cannot load', async () => {
    await renderAs(
      <StoreDaysPage />,
      ME('finance'),
      routes({
        'GET /api/store-days/attention': Object.assign(new Error('x'), {
          response: { status: 500 },
        }),
      })
    );
    expect(await screen.findByText('S2', { selector: 'a' })).toBeInTheDocument();
  });
});
