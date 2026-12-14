import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Suspense } from 'react';
import { describe, expect, it, vi } from 'vitest';
import StoreDayDetailPage from '@/app/store-days/[storeId]/[date]/page';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';
import * as csv from '@/lib/csv';

const DAY = '/api/store-days/S1/2026-10-01';

const total = (over: Record<string, unknown>) => ({
  id: 't-gl',
  version: 1,
  name: 'POS Control Declared',
  level: 'Store',
  dimension: null,
  calculated_amount: '100.00',
  declared_amount: '97.00',
  variance_amount: '3.00',
  currency: 'USD',
  outcome: 'Needs reason',
  resolved: false,
  tolerance: {
    within_amount: '1.00',
    case_amount: '10.00',
    rule_id: 'r',
    total_name: null,
    location_trait: null,
  },
  explanation: null,
  data_quality: 'Final',
  ...over,
});

const detail = (over: Record<string, unknown> = {}) => ({
  store_day: {
    id: 'd',
    store_id: 'S1',
    business_date: '2026-10-01',
    status: 'Auditing',
    audit_version: 1,
    totals_stale: false,
  },
  selected_version: 1,
  versions: [1],
  close_blockers: [],
  cases: [{ id: 'c1', case_number: 'C-1', case_type: 'GL gap', status: 'Open', exposure: '3.00' }],
  closure_requests: [],
  history: [],
  evidence_overrides: [],
  totals: [total({})],
  readiness: {
    ingest: { state: 'Complete', transactions: 5, detail: 'ok' },
    source_boundary: { ready: true, detail: 'POS Day Close event received' },
    audit: {
      state: 'Needs attention',
      open_cases: 1,
      unexplained_variances: 1,
      detail: '1 open case(s)',
    },
    export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
    ready_to_close: true,
  },
  data_quality: { state: 'Final', detail: 'Built from data that matches the control total' },
  reopens: [],
  reopen_blocked_by: [],
  ...over,
});

async function open(data: object, me = ME('finance', 'me'), extra = {}) {
  // React's use() reads a promise without suspending only when it already carries its result.
  const value = { storeId: 'S1', date: '2026-10-01' };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  await renderAs(
    <Suspense fallback="loading">
      <StoreDayDetailPage params={params} />
    </Suspense>,
    me,
    {
      [`GET ${DAY}`]: data,
      [`GET ${DAY}/sequence-gaps`]: { registers: [] },
      [`GET ${DAY}/status-history`]: {
        start_date: '2026-09-25',
        end_date: '2026-10-01',
        items: [
          {
            business_date: '2026-09-30',
            data_status: 'Partially Loaded',
            audit_status: 'Unaudited',
            not_loaded: false,
            partially_loaded: true,
            not_audited: true,
          },
          {
            business_date: '2026-10-01',
            data_status: 'Fully Loaded',
            audit_status: 'HQ Errors Pending',
            not_loaded: false,
            partially_loaded: false,
            not_audited: true,
          },
        ],
        not_loaded_days: 0,
        partially_loaded_days: 1,
        not_audited_days: 2,
      },
      ...extra,
    }
  );
  await screen.findByText('S1 · October 1, 2026');
}

describe('Store day detail: initial load recovery', () => {
  it('lets the user retry after the Store Day request fails', async () => {
    const value = { storeId: 'S1', date: '2026-10-01' };
    const params = Object.assign(Promise.resolve(value), {
      status: 'fulfilled' as const,
      value,
    });
    let attempts = 0;

    await renderAs(
      <Suspense fallback="loading">
        <StoreDayDetailPage params={params} />
      </Suspense>,
      ME('finance', 'me'),
      {
        [`GET ${DAY}`]: () => {
          attempts += 1;
          return attempts === 1 ? apiFailure('temporary outage', 503) : detail();
        },
        [`GET ${DAY}/sequence-gaps`]: { registers: [] },
        [`GET ${DAY}/io-log`]: { controls: [], imports: [], exports: [] },
      }
    );

    expect(await screen.findByRole('alert')).toHaveTextContent('temporary outage');
    expect(screen.queryByRole('table', { name: 'Store Day readiness' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('table', { name: 'Store Day readiness' })).toBeVisible();
    expect(calls('get', DAY)).toHaveLength(2);
  });
});

describe('Store day detail: intra-day audit', () => {
  it('offers Audit now only when the day reports it is an open trickle day', async () => {
    await open(detail({ intraday_audit_available: false }));
    expect(screen.queryByRole('button', { name: 'Audit now' })).toBeNull();
  });

  it('queues the intra-day audit and says the day stays open', async () => {
    await open(detail({ intraday_audit_available: true }), ME('finance', 'me'), {
      [`POST ${DAY}/intraday-audit`]: { outcome: 'enqueued' },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Audit now' }));
    await waitFor(() => expect(calls('post', `${DAY}/intraday-audit`)).toHaveLength(1));
    expect(await screen.findByText(/Intra-day audit queued/)).toBeVisible();
  });
});

describe('Store day detail: completeness and readiness', () => {
  it('shows old evidence override records as history instead of a pending user action', async () => {
    await open(
      detail({
        evidence_overrides: [
          {
            case_id: 'c1',
            case_number: 'C-1',
            requirement: 'POS source record',
            status: 'Override Pending',
            reason: 'Legacy record',
            financial_impact: '25.00',
            currency: 'USD',
            requested_by: 'finance@example.test',
            approved_by: null,
          },
        ],
      })
    );

    expect(screen.getByText('1 historical evidence override record on this day')).toBeVisible();
    expect(screen.getByText(/legacy approval pending; no longer actionable/)).toBeVisible();
    expect(screen.queryByText(/awaiting a second approver/i)).not.toBeInTheDocument();
  });

  it('explains that missing source data must arrive before totaling', async () => {
    await open(
      detail({
        totals: [],
        readiness: {
          ...detail().readiness,
          ingest: { state: 'Awaiting data', transactions: 0, detail: 'No source data received' },
          audit: {
            ...detail().readiness.audit,
            overall_status: 'Sales audit in progress',
          },
        },
      })
    );

    expect(
      screen.getByText(
        'No source transactions have arrived. Review source controls, then re-total after the data is available.'
      )
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Review source controls' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Re-total' })).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent(
      'Re-total unavailable. Source transactions or a completed zero-sales control must arrive first.'
    );
    expect(
      within(screen.getByRole('table', { name: 'Store Day readiness' })).getByRole('row', {
        name: /Audit completion Awaiting source data/,
      })
    ).toBeInTheDocument();
    expect(screen.queryByText('Re-total the store day to calculate them.')).not.toBeInTheDocument();
  });

  it('keeps an empty but fully received zero-sale day eligible for a completed audit status', async () => {
    const day = detail({
      totals: [],
      readiness: {
        ...detail().readiness,
        ingest: {
          state: 'Complete',
          transactions: 0,
          detail: 'Complete source controls; no sales',
        },
        audit: {
          ...detail().readiness.audit,
          state: 'Clean',
          open_cases: 0,
          unexplained_variances: 0,
        },
      },
    });
    await open(day);

    expect(screen.getByRole('button', { name: 'Re-total' })).toBeEnabled();

    expect(
      within(screen.getByRole('table', { name: 'Store Day readiness' })).getByRole('row', {
        name: /Audit completion Sales audit complete/,
      })
    ).toBeInTheDocument();
  });

  it('shows readiness as a comparison table with visible next steps', async () => {
    await open(detail());
    const readiness = screen.getByRole('table', { name: 'Store Day readiness' });
    expect(
      within(readiness).getByRole('row', { name: /Source controls Complete/ })
    ).toBeInTheDocument();
    expect(
      within(readiness).getByRole('row', { name: /Audit completion Sales audit in progress/i })
    ).toBeInTheDocument();
    expect(
      within(readiness).getByRole('row', { name: /Rule checks Needs attention/ })
    ).toBeInTheDocument();
    expect(
      within(readiness).getByRole('button', { name: 'Review source controls' })
    ).toBeInTheDocument();
    expect(within(readiness).getByRole('button', { name: 'Review cases' })).toBeInTheDocument();
    const casesRow = within(readiness).getByRole('row', {
      name: /Cases Open 1 open of 1 Review cases/,
    });
    expect(casesRow.querySelector('td.sd-ready-action')).toBeInTheDocument();
  });

  it('shows a failed audit job on the Store Day until a job succeeds', async () => {
    await open(
      detail({
        store_day: { ...detail().store_day, status: 'Closed' },
        readiness: {
          ...detail().readiness,
          audit: {
            ...detail().readiness.audit,
            audit_status: 'Audit Failed',
            audit_failed: true,
            detail: 'Audit job failed (RuntimeError)',
          },
        },
      })
    );

    const readiness = screen.getByRole('table', { name: 'Store Day readiness' });
    const ruleChecksRow = within(readiness).getByRole('row', { name: /Rule checks Audit failed/ });
    expect(ruleChecksRow).toBeVisible();
    expect(within(ruleChecksRow).getByText('Audit failed')).toHaveClass('badge-error');
    expect(within(readiness).getByText(/Audit job failed \(RuntimeError\)/)).toBeVisible();
    expect(ruleChecksRow).not.toHaveTextContent(/An audit job failed; Audit job failed/);
    const progress = screen.getByRole('list', { name: 'Store Day progress' });
    expect(within(progress).getByText('Audit failed')).toBeVisible();
    expect(within(progress).queryByText('Waiting for complete source controls')).toBeNull();
    const reconcileButton = screen.getByRole('button', {
      name: 'Run sales & source reconciliation',
    });
    expect(reconcileButton).toBeDisabled();
    expect(reconcileButton).toHaveAttribute(
      'title',
      expect.stringContaining('last audit job failed')
    );
    await userEvent.click(reconcileButton);
    expect(calls('post', '/api/reconcile/refresh-errors')).toHaveLength(0);
    expect(screen.getByRole('note')).toHaveTextContent(
      'Review the Rule checks status below before retrying.'
    );
    expect(screen.getByRole('link', { name: 'Open System Health' })).toHaveAttribute(
      'href',
      '/diagnostics/health'
    );
  });

  it('blocks re-total until the approved audit rule release is restored', async () => {
    const blocker =
      'No approved Sales Audit rule release is loaded. Restore approved rules before retrying this audit.';
    await open(
      detail({
        store_day: { ...detail().store_day, status: 'Auditing', totals_stale: true },
        readiness: {
          ...detail().readiness,
          audit: {
            ...detail().readiness.audit,
            state: 'Out of date',
            audit_status: 'Audit Failed',
            audit_failed: true,
            detail:
              'No approved Sales Audit rule release is loaded. Restore approved rules before retrying this audit.',
            retotal_blocker: blocker,
          },
        },
      })
    );

    const retotal = screen.getByRole('button', { name: 'Re-total' });
    expect(retotal).toBeDisabled();
    expect(retotal).toHaveAttribute('title', blocker);
    expect(screen.getByRole('note')).toHaveTextContent(`Re-total unavailable. ${blocker}`);
    const readiness = screen.getByRole('table', { name: 'Store Day readiness' });
    expect(
      within(readiness).getByRole('row', { name: /Rule checks Audit failed/ })
    ).toHaveTextContent(blocker);
    expect(
      screen.getByText(/restore approved rules before re-totaling the Store Day/i)
    ).toBeVisible();
    await userEvent.click(retotal);
    expect(calls('post', `${DAY}/retotal`)).toHaveLength(0);
  });

  it('keeps manual re-total available for a recoverable audit failure when rules are ready', async () => {
    await open(
      detail({
        store_day: { ...detail().store_day, status: 'Auditing', totals_stale: true },
        readiness: {
          ...detail().readiness,
          audit: {
            ...detail().readiness.audit,
            state: 'Out of date',
            audit_status: 'Audit Failed',
            audit_failed: true,
            detail: 'Audit job failed (RuntimeError)',
            retotal_blocker: null,
          },
        },
      })
    );

    expect(screen.getByRole('button', { name: 'Re-total' })).toBeEnabled();
    expect(screen.queryByText(/Re-total unavailable\./)).not.toBeInTheDocument();
  });

  it.each([
    { state: 'Not totaled', audit_version: 0, totals_stale: false },
    { state: 'Out of date', audit_version: 1, totals_stale: true },
  ])(
    'routes $state Store Day totals to Totals review',
    async ({ state, audit_version, totals_stale }) => {
      await open(
        detail({
          store_day: { ...detail().store_day, audit_version, totals_stale },
          totals: [],
          cases: [],
          readiness: {
            ...detail().readiness,
            audit: {
              state,
              open_cases: 0,
              unexplained_variances: 0,
              missing_transactions: 0,
              detail:
                state === 'Not totaled'
                  ? 'Re-total the store day to calculate it'
                  : 'Totals are stale',
            },
          },
        })
      );

      const readinessTable = screen.getByRole('table', { name: 'Store Day readiness' });
      const ruleChecksRow = within(readinessTable).getByRole('row', { name: /Rule checks/ });
      await userEvent.click(within(ruleChecksRow).getByRole('button', { name: 'Review totals' }));
      expect(screen.getByRole('tab', { name: /Totals/ })).toHaveAttribute('aria-selected', 'true');
    }
  );

  it('routes incomplete source controls to review and explains the auditor sign-off hold', async () => {
    await open(
      detail({
        store_day: { ...detail().store_day, audit_version: 0 },
        totals: [],
        cases: [],
        readiness: {
          ...detail().readiness,
          ingest: { state: 'Incomplete', transactions: 2, detail: 'Waiting for source control' },
          audit: {
            state: 'Not totaled',
            open_cases: 0,
            unexplained_variances: 0,
            missing_transactions: 0,
            detail: 'Re-total the store day to calculate it',
          },
        },
      })
    );

    const progress = screen.getByRole('list', { name: 'Store Day progress' });
    expect(within(progress).getByText('Waiting for complete source controls')).toBeVisible();
    const readinessTable = screen.getByRole('table', { name: 'Store Day readiness' });
    const ruleChecksRow = within(readinessTable).getByRole('row', { name: /Rule checks/ });
    await userEvent.click(
      within(ruleChecksRow).getByRole('button', { name: 'Review source controls' })
    );
    expect(screen.getByRole('tab', { name: /Import \/ Export/ })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    expect(await screen.findByRole('heading', { name: 'Source control totals' })).toBeVisible();
  });

  it('marks clean rule checks provisional while source controls are incomplete', async () => {
    await open(
      detail({
        totals: [],
        cases: [],
        readiness: {
          ...detail().readiness,
          ingest: { state: 'No control total', transactions: 0, detail: 'No source data yet' },
          source_boundary: { ready: false, detail: 'Awaiting source close event' },
          audit: {
            state: 'Clean',
            audit_status: 'Clean',
            open_cases: 0,
            unexplained_variances: 0,
            missing_transactions: 0,
            detail: 'No open findings',
          },
          ready_to_close: false,
          operational_close_ready: false,
        },
      })
    );

    const readinessTable = screen.getByRole('table', { name: 'Store Day readiness' });
    const ruleChecksRow = within(readinessTable).getByRole('row', { name: /Rule checks/ });
    expect(within(ruleChecksRow).getByText('Provisional', { exact: true })).toBeVisible();
    expect(
      within(ruleChecksRow).getByText(
        'Results are provisional until complete source controls arrive.',
        { exact: true }
      )
    ).toBeVisible();
    await userEvent.click(
      within(ruleChecksRow).getByRole('button', { name: 'Review source controls' })
    );
    expect(screen.getByRole('tab', { name: /Import \/ Export/ })).toHaveAttribute(
      'aria-selected',
      'true'
    );
  });

  it('takes the reviewer to the Store Day case list and exposes its authorized case link', async () => {
    await open(
      detail(),
      ME('finance', 'finance.reviewer', {
        screens: [
          {
            key: 'cases',
            path: '/cases',
            label: 'Cases',
            group: 'Workspace',
            allowed: true,
            roles: ['Finance'],
          },
        ],
      })
    );

    await userEvent.click(screen.getByRole('button', { name: 'Review cases' }));
    expect(screen.getByRole('tab', { name: /^Cases/ })).toHaveAttribute('aria-selected', 'true');
    const caseLink = screen.getByRole('link', { name: 'C-1' });
    const caseTable = caseLink.closest('table') as HTMLElement;
    expect(within(caseTable).getByRole('columnheader', { name: 'Case' })).toBeVisible();
    expect(within(caseTable).getByRole('columnheader', { name: 'Type' })).toBeVisible();
    expect(within(caseTable).getByRole('columnheader', { name: 'Status' })).toBeVisible();
    expect(within(caseTable).getByRole('columnheader', { name: 'Exposure' })).toBeVisible();
    expect(caseLink).toHaveAttribute('href', '/cases/c1');
  });

  it('shows totals, audit, close approval, and operational close as separate stages', async () => {
    await open(detail());

    const progress = screen.getByRole('list', { name: 'Store Day progress' });
    const stages = within(progress).getAllByRole('listitem');
    expect(stages).toHaveLength(4);
    expect(stages[0]).toHaveTextContent('TotalsVersion 1');
    expect(stages[1]).toHaveTextContent('AuditWaiting for clean audit');
    expect(stages[2]).toHaveTextContent('Operational close approvalNot requested');
    expect(stages[3]).toHaveTextContent('Operational closeOpen');
  });

  it('labels the version while reviewing an earlier totals version', async () => {
    const current = detail({
      store_day: { ...detail().store_day, audit_version: 2 },
      selected_version: 2,
      versions: [1, 2],
      totals: [total({ version: 2, declared_amount: '100.00', variance_amount: '0.00' })],
      readiness: {
        ...detail().readiness,
        audit: {
          state: 'Clean',
          open_cases: 0,
          unexplained_variances: 0,
          detail: 'Ready for sign-off',
        },
      },
    });
    const earlier = {
      ...current,
      selected_version: 1,
      totals: [total({ version: 1 })],
    };
    await open(current, ME('analyst', 'auditor'), {
      [`GET ${DAY}`]: (config?: { params?: Record<string, unknown> }) =>
        config?.params?.version === 1 ? earlier : current,
    });

    await userEvent.click(screen.getByRole('button', { name: 'v1' }));

    const historicalAlert = screen
      .getAllByRole('status')
      .find((element) => element.classList.contains('alert-info'));
    expect(historicalAlert).toHaveTextContent(/reviewing totals version 1/i);
    expect(historicalAlert).toHaveTextContent(/current version is 2/i);
  });

  it('holds re-total and closure decisions until the current totals version is shown', async () => {
    const current = detail({
      store_day: { ...detail().store_day, audit_version: 2 },
      selected_version: 2,
      versions: [1, 2],
      totals: [total({ version: 2, declared_amount: '100.00', variance_amount: '0.00' })],
      readiness: {
        ...detail().readiness,
        operational_close_ready: true,
      },
      closure_requests: [
        {
          id: 'q',
          requested_by: 'requester',
          evidence_basis: 'Variances explained',
          status: 'Pending',
          reviewed_by: null,
          review_reason: null,
          created_at: '2026-10-02T09:00:00Z',
        },
      ],
    });
    const earlier = {
      ...current,
      selected_version: 1,
      totals: [total({ version: 1 })],
    };
    await open(current, ME('finance', 'approver'), {
      [`GET ${DAY}`]: (config?: { params?: Record<string, unknown> }) =>
        config?.params?.version === 1 ? earlier : current,
    });

    await userEvent.click(screen.getByRole('button', { name: 'v1' }));
    expect(
      await screen.findByText(/Close decisions and re-total actions apply to current totals/)
    ).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Re-total' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Approve operational close' })
    ).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));
    expect(
      screen.queryByRole('button', { name: 'Request operational close' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reject request' })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Show current' }));
    expect(await screen.findByRole('button', { name: 'Re-total' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Approve operational close' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Reject request' })).toBeVisible();
  });

  it('does not call a later Store Day version the first calculation when no earlier version is available', async () => {
    await open(
      detail({
        store_day: { ...detail().store_day, audit_version: 5 },
        selected_version: 5,
        versions: [5],
        totals: [total({ version: 5 })],
      })
    );

    expect(await screen.findByText('Totals version 5')).toBeVisible();
    expect(screen.getByText('No prior version available')).toBeVisible();
    expect(screen.queryByText('First calculation')).not.toBeInTheDocument();
  });

  it('labels Store Day version 1 as the first calculation', async () => {
    await open(detail());

    expect(screen.getByText('Totals version 1')).toBeVisible();
    expect(screen.getByText('First calculation')).toBeVisible();
  });

  it('requests operational close with evidence after readiness is reached', async () => {
    let closeRequestAttempts = 0;
    await open(detail(), ME('analyst', 'requester'), {
      [`POST ${DAY}/closure-requests`]: () =>
        ++closeRequestAttempts === 1
          ? apiFailure('Close request service is temporarily unavailable.', 503)
          : { id: 'cr1' },
    });
    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));
    const evidence = screen.getByLabelText('Evidence basis');
    const request = screen.getByRole('button', { name: 'Request operational close' });
    expect(request).toBeDisabled();
    await userEvent.type(evidence, 'POS day close received and totals reviewed');
    await userEvent.click(request);
    expect(
      await screen.findByText('Close request service is temporarily unavailable.')
    ).toBeVisible();
    expect(evidence).toHaveValue('POS day close received and totals reviewed');
    expect(request).toBeEnabled();
    expect(screen.queryByText('Store Day is operationally closed.')).toBeNull();

    await userEvent.click(request);
    await waitFor(() => expect(calls('post', `${DAY}/closure-requests`)).toHaveLength(2));
    expect(calls('post', `${DAY}/closure-requests`).map(([, body]) => body)).toEqual([
      {
        evidence_basis: 'POS day close received and totals reviewed',
      },
      {
        evidence_basis: 'POS day close received and totals reviewed',
      },
    ]);
    expect(closeRequestAttempts).toBe(2);
    expect(evidence).toHaveValue('');
    expect(calls('post', `${DAY}/close`)).toHaveLength(0);
  });

  it('keeps operational close request controls away from Viewer users', async () => {
    await open(detail(), ME('viewer', 'read-only.auditor'));
    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));

    expect(screen.queryByLabelText('Evidence basis')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Request operational close' })
    ).not.toBeInTheDocument();
    expect(
      screen.getByText(/Sales Auditors, Finance or IT can request operational close/)
    ).toBeInTheDocument();
    expect(calls('post', `${DAY}/closure-requests`)).toHaveLength(0);
  });

  it('labels a blocked close action as readiness review rather than a request', async () => {
    await open(
      detail({
        readiness: {
          ...detail().readiness,
          ready_to_close: false,
          operational_close_ready: false,
          operational_close_blockers: [
            'Source boundary: Waiting for POS Day Close from register R1',
            'Current Store Day totals are stale',
          ],
        },
      }),
      ME('finance', 'reviewer')
    );

    await userEvent.click(screen.getByRole('button', { name: 'Review close readiness' }));

    expect(screen.getByRole('tab', { name: /Closure/ })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('heading', { name: 'Close readiness' })).toBeVisible();
    expect(screen.getByText('Operational close is not ready.')).toBeVisible();
    expect(
      screen.getByText('Source boundary: Waiting for POS Day Close from register R1')
    ).toBeVisible();
    expect(screen.getByText('Current Store Day totals are stale')).toBeVisible();
    expect(screen.queryByLabelText('Evidence basis')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Request operational close' })
    ).not.toBeInTheDocument();
  });

  it('does not offer another close request while one awaits approval', async () => {
    await open(
      detail({
        closure_requests: [
          {
            id: 'pending-close',
            requested_by: 'requester',
            evidence_basis: 'POS close received and totals reviewed',
            status: 'Pending',
            reviewed_by: null,
            review_reason: null,
            created_at: '2026-10-02T09:00:00Z',
          },
        ],
      }),
      ME('analyst', 'requester')
    );

    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));

    expect(screen.getByText('A closure request is awaiting approval.')).toBeVisible();
    expect(screen.queryByLabelText('Evidence basis')).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Request operational close' })
    ).not.toBeInTheDocument();
  });

  it('labels case exposure with its currency and identifies unknown currency', async () => {
    await open(
      detail({
        cases: [
          {
            id: 'eur',
            case_number: 'C-EUR',
            case_type: 'Variance',
            status: 'Open',
            exposure: '12.00',
            currency: 'EUR',
          },
          {
            id: 'unknown',
            case_number: 'C-UNKNOWN',
            case_type: 'Variance',
            status: 'Open',
            exposure: '3.00',
            currency: null,
          },
          {
            id: 'zero-unknown',
            case_number: 'C-ZERO',
            case_type: 'Store Day Not Ready',
            status: 'Open',
            exposure: '0.00',
            currency: null,
          },
        ],
      })
    );
    await userEvent.click(screen.getByRole('tab', { name: /^Cases/ }));
    expect(screen.getByText('€12.00')).toBeInTheDocument();
    expect(screen.getByText('3 (currency unknown)')).toBeInTheDocument();
    const zeroRow = screen.getByRole('row', { name: /C-ZERO/ });
    expect(zeroRow).toHaveTextContent('0');
    expect(zeroRow).not.toHaveTextContent('currency unknown');
  });
  it('shows the largest variance separately for each currency', async () => {
    await open(
      detail({
        totals: [
          total({ id: 'usd', name: 'USD variance', currency: 'USD', variance_amount: '20.00' }),
          total({ id: 'jpy', name: 'JPY variance', currency: 'JPY', variance_amount: '1000' }),
        ],
      })
    );
    await userEvent.click(screen.getByRole('tab', { name: /Totals/ }));
    const metric = screen.getByText('Largest variance by currency').parentElement;
    expect(metric).toHaveTextContent('USD $20.00');
    expect(metric).toHaveTextContent('JPY ¥1,000');
  });
  it('keeps the balanced totals summary concise without hiding the total row', async () => {
    await open(
      detail({
        totals: [
          total({
            id: 'net-sales',
            name: 'Net Sales',
            calculated_amount: '20.00',
            declared_amount: '20.00',
            variance_amount: '0.00',
            outcome: 'Balanced',
            resolved: true,
            data_quality: 'Provisional',
          }),
        ],
      })
    );
    const totalsTab = screen.getByRole('tab', { name: /Totals/ });
    await userEvent.click(totalsTab);

    expect(
      screen.getAllByText('Totals', { exact: true }).some((element) => element.closest('.cc-kpi'))
    ).toBe(false);
    expect(screen.getByRole('button', { name: 'All totals' })).toBeVisible();
    expect(screen.getByRole('button', { name: 'Out of balance only' })).toBeVisible();
    expect(screen.getByText('No variance', { exact: true })).toBeVisible();
    expect(screen.queryByText('None', { exact: true })).not.toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Balancing' })).getByRole('row', {
        name: /Net Sales.*20\.00.*20\.00.*Balanced.*Provisional/,
      })
    ).toBeVisible();
  });
  it('does not repeat the variance action in a second attention card', async () => {
    await open(detail({ cases: [] }));

    expect(screen.queryByText(/^Needs attention \(/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review totals' })).toBeInTheDocument();
  });
  it('shows source boundary separately from unresolved audit findings', async () => {
    await open(detail());

    expect(screen.getByText('Operational close boundary')).toBeInTheDocument();
    expect(screen.getByText('Reached')).toBeInTheDocument();
    expect(screen.getByText('POS Day Close event received')).toBeInTheDocument();
    expect(screen.getByText('Needs attention')).toBeInTheDocument();
  });

  it('routes an open audit case to case review instead of implying sign-off is available', async () => {
    const base = detail();
    await open(
      detail({
        totals: [],
        readiness: {
          ...base.readiness,
          audit: { ...base.readiness.audit, unexplained_variances: 0 },
        },
      })
    );

    const ruleChecks = screen.getByRole('row', { name: /Rule checks/ });
    await userEvent.click(within(ruleChecks).getByRole('button', { name: 'Review audit cases' }));

    expect(screen.getByRole('tab', { name: /Cases/ })).toHaveAttribute('aria-selected', 'true');
  });

  it('keeps Product cases from audit sign-off while explaining operational close separately', async () => {
    const current = detail();
    await open(
      detail({
        cases: [
          {
            id: 'product-case',
            case_number: 'C-PRODUCT',
            case_type: 'SKU_NOT_FOUND',
            status: 'Open',
            exposure: '5.00',
          },
        ],
        close_blockers: ['1 open case'],
        totals: [
          total({
            declared_amount: '100.00',
            variance_amount: '0.00',
            outcome: 'Balanced',
            resolved: true,
          }),
        ],
        readiness: {
          ...current.readiness,
          audit: {
            ...current.readiness.audit,
            state: 'Needs attention',
            open_cases: 1,
            unexplained_variances: 0,
            detail: '1 open case(s)',
          },
          ready_to_close: true,
        },
      }),
      ME('analyst', 'sales.auditor')
    );

    expect(screen.queryByRole('heading', { name: /Auditor sign-off/ })).not.toBeInTheDocument();
    expect(
      screen.getByText(
        /Case and variance findings remain follow-up and do not hold Store Day operational close/
      )
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review cases' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request operational close…' })).toBeInTheDocument();
  });

  it('reviews the source controls, imports, and exports for the Store Day', async () => {
    const ioLog = {
      controls: [
        {
          source_system: 'POS',
          source_record_id: 'POS-CTRL-1',
          delivery_id: 'feed-1',
          status: 'Processed',
          received_at: '2026-10-01T22:00:00Z',
          record_count: 4,
          received_count: null,
          feed_status: null,
          amount: '100.00',
          currency: 'USD',
          refund_count: 1,
          refund_amount: '5.00',
        },
      ],
      imports: [
        {
          source_system: 'POS',
          delivery_id: 'feed-1',
          received_at: '2026-10-01T22:01:00Z',
          store_day_records: 2,
          delivery_records: 4,
          delivery_processed: 3,
          delivery_quarantined: 1,
        },
      ],
      exports: [
        {
          batch_id: 'BATCH-123456789',
          destination: 'Ledger',
          dataset: 'store_day_totals',
          status: 'Acknowledged',
          created_at: '2026-10-02T01:00:00Z',
          sent_at: '2026-10-02T01:01:00Z',
          acked_at: '2026-10-02T01:02:00Z',
          batch_records: 1,
          store_day_records: 1,
          error: null,
          response_ref: 'ack-1',
          retries: 0,
        },
      ],
    };
    const user = userEvent.setup();
    await open(detail(), ME('finance'), { [`GET ${DAY}/io-log`]: ioLog });
    await user.click(screen.getByRole('tab', { name: /Import \/ Export/ }));

    expect(await screen.findByRole('heading', { name: 'Source control totals' })).toBeVisible();
    const controlRow = screen.getByRole('row', { name: /POS-CTRL-1/ });
    expect(controlRow).toBeVisible();
    expect(within(controlRow).getByText('Reconciled')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Import log' })).toBeVisible();
    const importRow = screen.getByRole('row', { name: /feed-1/ });
    expect(importRow).toBeVisible();
    expect(
      screen.getByText('Counts show records linked to this day and the full delivery total.')
    ).toBeVisible();
    expect(within(importRow).getByText('2')).toBeVisible();
    expect(within(importRow).getByText('4')).toBeVisible();
    expect(within(importRow).getByText('3')).toBeVisible();
    expect(within(importRow).getByText('1')).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Export log' })).toBeVisible();
    const exportRow = screen.getByRole('row', { name: /BATCH-12/ });
    expect(exportRow).toBeVisible();
    expect(within(exportRow).getByText('Acknowledged')).toBeVisible();
    expect(calls('get', `${DAY}/io-log`)).toHaveLength(1);
  });

  it('shows a partial source feed as received against the declared transaction count', async () => {
    const ioLog = {
      controls: [
        {
          source_system: 'POS',
          source_record_id: 'POS-CTRL-PARTIAL',
          delivery_id: 'feed-partial',
          status: 'Processed',
          received_at: '2026-10-01T22:00:00Z',
          record_count: 100,
          received_count: 10,
          feed_status: 'PARTIAL',
          amount: '10000.00',
          currency: 'USD',
          refund_count: null,
          refund_amount: null,
        },
      ],
      imports: [],
      exports: [],
    };
    await open(detail(), ME('finance'), { [`GET ${DAY}/io-log`]: ioLog });
    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: /Import \/ Export/ }));

    const controlRow = await screen.findByRole('row', { name: /POS-CTRL-PARTIAL/ });
    expect(within(controlRow).getByText('100')).toBeVisible();
    expect(
      within(controlRow).getByText('Manifest reports 10 received of 100 expected')
    ).toBeVisible();
    expect(within(controlRow).getByText('Partial feed')).toBeVisible();
    const receivedAt = within(controlRow).getByRole('time');
    expect(receivedAt).toHaveAttribute('datetime', '2026-10-01T22:00:00Z');
    expect(within(receivedAt).getByText('Oct 1, 2026')).toBeVisible();
    expect(within(receivedAt).getByText('10:00 PM')).toBeVisible();
  });

  it('names expected POS registers that have not sent Day Close', async () => {
    const current = detail();
    await open({
      ...current,
      readiness: {
        ...current.readiness,
        ingest: {
          state: 'Incomplete',
          transactions: 5,
          detail: 'Waiting for POS Day Close from registers: R2',
          day_close: {
            state: 'Not received',
            events: 3,
            markers: 1,
            registers: 2,
            closed_registers: 1,
            expected_register_ids: ['R1', 'R2'],
            missing_register_ids: ['R2'],
            markers_complete: false,
            required: true,
          },
        },
        source_boundary: {
          ready: false,
          detail: 'Waiting for POS Day Close from registers: R2',
        },
        ready_to_close: false,
      },
    });

    expect(
      screen.getAllByText(/Waiting for Day Close from expected registers: R2/).length
    ).toBeGreaterThan(0);
  });

  it('lets an assigned Sales Auditor review the day-scoped Error List', async () => {
    const errors = {
      items: [
        {
          id: 'e1',
          code: 'SKU_NOT_FOUND',
          family: 'Product',
          detection_origin: 'Transaction Audit',
          detection_rule_id: 'ITEM-001',
          detection_rule_name: 'Unknown item',
          severity: 'High',
          confidence: 'High',
          close_impact: 'Yes',
          close_blocker_reason: 'Product code is not in the Product table',
          status: 'Open',
          override_authority: 'HQ' as const,
          amount: '5.00',
          exposure: '5.00',
          currency: 'USD',
          created_at: '2026-10-01T10:00:00Z',
          case_id: 'c1',
          case_number: 'C-1',
          case_status: 'Open',
          transaction_ids: ['sale-1'],
          correctable_transaction_id: 'sale-1',
          override_reason: null,
          override_requested_by: null,
          override_requested_at: null,
          override_approved_by: null,
          override_approved_at: null,
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      pages: 1,
    };
    await open(
      detail(),
      ME('analyst', 'store.auditor', {
        screens: [
          {
            key: 'cases',
            path: '/cases',
            label: 'Cases',
            group: 'Audit',
            allowed: true,
            roles: ['Sales Auditor'],
          },
        ],
      }),
      {
        [`GET ${DAY}/errors`]: errors,
        [`GET ${DAY}/error-history`]: {
          start_date: '2026-09-25',
          end_date: '2026-10-01',
          items: [{ business_date: '2026-10-01', code: 'SKU_NOT_FOUND', occurrences: 1 }],
        },
      }
    );

    await userEvent.click(screen.getByRole('tab', { name: 'Error List' }));

    expect(
      await screen.findByText(/Error History · 09\/25\/2026 to 10\/01\/2026/)
    ).toBeInTheDocument();
    expect(await screen.findByRole('link', { name: /product not found/i })).toHaveAttribute(
      'href',
      '/audit-errors/SKU_NOT_FOUND'
    );
    expect(
      screen.getByRole('link', { name: 'Review source transactions for case C-1' })
    ).toHaveAttribute('href', '/cases/c1#records');
    expect(screen.getByRole('link', { name: 'Open transaction sale-1' })).toHaveAttribute(
      'href',
      '/transactions/sale-1'
    );
    expect(
      screen.getByRole('link', { name: 'Propose correction for audit error SKU_NOT_FOUND' })
    ).toHaveAttribute('href', '/corrections/new?transaction_id=sale-1');
    const errorRow = screen.getByRole('row', { name: /C-1/ });
    expect(errorRow).toHaveTextContent('Holds audit completion');
    expect(errorRow).toHaveTextContent('Product code is not in the Product table');
    expect(screen.queryByText('1 matching errors')).not.toBeInTheDocument();
    expect(screen.getByText('1 visible row')).toBeVisible();
    await waitFor(() =>
      expect(calls('get', `${DAY}/errors`).at(-1)?.[1]?.params).toMatchObject({
        status: 'open',
        page: 1,
        page_size: 50,
      })
    );
  });

  it('labels an audit finding when no transaction is linked', async () => {
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/errors`]: {
        items: [
          {
            id: 'e-no-transaction',
            code: 'SKU_NOT_FOUND',
            family: 'Product',
            detection_origin: 'Transaction Audit',
            detection_rule_id: 'ITEM-001',
            detection_rule_name: 'Unknown Product',
            severity: 'High',
            confidence: 'High',
            close_impact: 'Yes',
            close_blocker_reason: 'Product code is not in the Product table',
            status: 'Open',
            override_authority: 'HQ' as const,
            amount: '5.00',
            exposure: '5.00',
            currency: 'USD',
            created_at: '2026-10-01T10:00:00Z',
            case_id: 'c-no-transaction',
            case_number: 'C-NO-TRANSACTION',
            case_status: 'Open',
            transaction_ids: [],
            correctable_transaction_id: null,
            override_reason: null,
            override_requested_by: null,
            override_requested_at: null,
            override_approved_by: null,
            override_approved_at: null,
          },
        ],
        total: 1,
        page: 1,
        page_size: 50,
        pages: 1,
      },
    });

    await userEvent.click(screen.getByRole('tab', { name: 'Error List' }));
    const row = await screen.findByRole('row', { name: /C-NO-TRANSACTION/ });
    expect(within(row).getByText('No linked transaction')).toBeVisible();
    expect(within(row).queryByRole('link', { name: /Open transaction/ })).not.toBeInTheDocument();
  });

  it('keeps the Error List usable when the optional Error History report is unavailable', async () => {
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/errors`]: { items: [], total: 0, page: 1, page_size: 50, pages: 1 },
      [`GET ${DAY}/error-history`]: apiFailure('history unavailable', 500),
    });
    await userEvent.click(screen.getByRole('tab', { name: 'Error List' }));

    expect(await screen.findByText('No audit errors for this Store Day')).toBeInTheDocument();
    expect(await screen.findByText(/The error list remains available/)).toBeInTheDocument();
  });

  it('lists the transaction numbers missing from each register', async () => {
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/sequence-gaps`]: {
        registers: [{ register_id: 'R1', missing: [4, 9], count: 2, dismissed: [] }],
        pagination: { page: 1, page_size: 100, total: 1, pages: 1 },
      },
    });
    expect(await screen.findByText(/2 transaction numbers are missing/)).toBeInTheDocument();
    expect(screen.getByText(/R1: 4, 9/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: /Missing transactions/ }));
    expect(
      screen.getByText(
        'Review missing transaction numbers. Add details for a real transaction, or dismiss a false gap with a reason.'
      )
    ).toBeVisible();
    expect(screen.getByRole('button', { name: 'Export loaded gaps CSV' })).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Review gaps' }));
    expect(screen.getByRole('heading', { name: /Register R1/ })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '4' })).toBeInTheDocument();
    expect(screen.getByRole('cell', { name: '9' })).toBeInTheDocument();
    const missingTransactionLinks = screen.getAllByRole('link', {
      name: 'Add transaction details',
    });
    expect(missingTransactionLinks[0]).toHaveAttribute(
      'href',
      '/corrections/new?kind=MissingTransaction&store=S1&date=2026-10-01&register=R1&transaction_number=4'
    );
    expect(missingTransactionLinks[1]).toHaveAttribute(
      'href',
      '/corrections/new?kind=MissingTransaction&store=S1&date=2026-10-01&register=R1&transaction_number=9'
    );
  });

  it('refreshes the gap list after a late transaction fills the missing number', async () => {
    const user = userEvent.setup();
    let recovered = false;
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/sequence-gaps`]: () =>
        recovered
          ? {
              registers: [],
              pagination: { page: 1, page_size: 100, total: 0, pages: 1 },
            }
          : {
              registers: [{ register_id: 'R1', missing: [4], count: 1, dismissed: [] }],
              pagination: { page: 1, page_size: 100, total: 1, pages: 1 },
            },
    });

    await user.click(screen.getByRole('button', { name: 'Review gaps' }));
    expect(await screen.findByRole('cell', { name: '4' })).toBeInTheDocument();

    recovered = true;
    await user.click(screen.getByRole('button', { name: 'Refresh transaction numbers' }));

    expect(
      await screen.findByText('No missing transaction numbers were found.')
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Export loaded gaps CSV' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('cell', { name: '4' })).not.toBeInTheDocument();
    expect(calls('get', `${DAY}/sequence-gaps`).length).toBeGreaterThanOrEqual(2);
  });

  it('dismisses a false sequence gap with a reason and refreshes the register list', async () => {
    const user = userEvent.setup();
    let dismissed = false;
    let completeDismiss: (() => void) | undefined;
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/sequence-gaps`]: (config?: { params?: Record<string, unknown> }) => ({
        registers: [
          {
            register_id: 'R1',
            missing: dismissed ? [] : [4],
            count: dismissed ? 0 : 1,
            dismissed: dismissed
              ? [
                  {
                    number: 4,
                    reason: 'POS reserved this number during register reset',
                    actor: 'me',
                    decided_at: '2026-10-02T09:00:00Z',
                  },
                ]
              : [],
          },
        ],
        pagination: {
          page: config?.params?.page as number | undefined,
          page_size: config?.params?.page_size as number | undefined,
          total: 1,
          pages: 1,
        },
      }),
      [`POST ${DAY}/sequence-gaps/R1/4`]: () => {
        return new Promise((resolve) => {
          completeDismiss = () => {
            dismissed = true;
            resolve({ status: 'Dismissed' });
          };
        });
      },
    });
    await user.click(screen.getByRole('tab', { name: /Missing transactions/ }));
    const dismiss = screen.getByRole('button', { name: 'Mark not a transaction' });
    expect(dismiss).toBeDisabled();
    await user.type(
      screen.getByRole('textbox', { name: 'Reason for dismissing R1 transaction 4' }),
      'POS reserved this number during register reset'
    );
    await user.click(dismiss);
    await waitFor(() => expect(dismiss).toBeDisabled());
    expect(dismiss).toHaveTextContent('Saving…');
    await user.click(dismiss);
    expect(calls('post', `${DAY}/sequence-gaps/R1/4`)).toHaveLength(1);
    completeDismiss?.();
    await waitFor(() => expect(calls('post', `${DAY}/sequence-gaps/R1/4`)).toHaveLength(1));
    expect(calls('post', `${DAY}/sequence-gaps/R1/4`)[0][1]).toMatchObject({
      decision: 'dismiss',
      reason: 'POS reserved this number during register reset',
    });
    expect(await screen.findByRole('button', { name: 'Restore to review' })).toBeInTheDocument();
    expect(
      screen.getByText('Gap marked as not a transaction.', { exact: true })
    ).toBeInTheDocument();
    expect(document.querySelector('.toast-stack')).toBeEmptyDOMElement();
  });

  it('dismisses a numbering jump as one range with one reason', async () => {
    const user = userEvent.setup();
    let dismissed = false;
    await open(detail(), ME('analyst'), {
      [`GET ${DAY}/sequence-gaps`]: () => ({
        registers: [
          {
            register_id: 'R1',
            missing: dismissed ? [] : [72, 73, 74],
            count: dismissed ? 0 : 9927,
            dismissed: [],
          },
        ],
        pagination: { page: 1, page_size: 100, total: dismissed ? 0 : 9927, pages: 1 },
      }),
      [`POST ${DAY}/sequence-gaps/R1/dismiss-range`]: () => {
        dismissed = true;
        return { dismissed: 9927, status: 'Dismissed' };
      },
    });
    await user.click(screen.getByRole('tab', { name: /Missing transactions/ }));
    const range = screen.getByRole('group', { name: 'Dismiss a range on register R1' });
    const submit = within(range).getByRole('button', { name: 'Mark range not transactions' });
    expect(submit).toBeDisabled();
    await user.type(within(range).getByRole('spinbutton', { name: 'First missing number' }), '72');
    await user.type(within(range).getByRole('spinbutton', { name: 'Last missing number' }), '9998');
    await user.type(
      within(range).getByRole('textbox', { name: 'Reason the range is not expected' }),
      'Register numbering jumped to 9999'
    );
    await user.click(submit);

    await waitFor(() =>
      expect(calls('post', `${DAY}/sequence-gaps/R1/dismiss-range`)).toHaveLength(1)
    );
    expect(calls('post', `${DAY}/sequence-gaps/R1/dismiss-range`)[0][1]).toEqual({
      transaction_number_from: 72,
      transaction_number_to: 9998,
      reason: 'Register numbering jumped to 9999',
    });
    expect(
      await screen.findByText('9,927 gaps marked as not transactions.', { exact: true })
    ).toBeInTheDocument();
  });

  it('restores a dismissed gap to review', async () => {
    const user = userEvent.setup();
    let restored = false;
    await open(detail(), ME('it'), {
      [`GET ${DAY}/sequence-gaps`]: () =>
        restored
          ? {
              registers: [{ register_id: 'R1', missing: [4], count: 1, dismissed: [] }],
              pagination: { page: 1, page_size: 100, total: 1, pages: 1 },
            }
          : {
              registers: [
                {
                  register_id: 'R1',
                  missing: [],
                  count: 0,
                  dismissed: [
                    {
                      number: 4,
                      reason: 'Reserved during register reset',
                      actor: 'finance.user',
                      decided_at: '2026-10-02T09:00:00Z',
                    },
                  ],
                },
              ],
              pagination: { page: 1, page_size: 100, total: 1, pages: 1 },
            },
      [`POST ${DAY}/sequence-gaps/R1/4`]: () => {
        restored = true;
        return { status: 'Missing' };
      },
    });
    await user.click(screen.getByRole('tab', { name: /Missing transactions/ }));
    await user.click(screen.getByRole('button', { name: 'Restore to review' }));
    await waitFor(() => expect(calls('post', `${DAY}/sequence-gaps/R1/4`)).toHaveLength(1));
    expect(calls('post', `${DAY}/sequence-gaps/R1/4`)[0][1]).toMatchObject({
      decision: 'restore',
      reason: 'Restored to missing transaction review',
    });
    expect(await screen.findByRole('cell', { name: '4' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Mark not a transaction' })).toBeInTheDocument();
    expect(screen.getByText('Gap restored to review.', { exact: true })).toBeInTheDocument();
    expect(document.querySelector('.toast-stack')).toBeEmptyDOMElement();
  });

  it('still opens the day when the gap check is unavailable', async () => {
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/sequence-gaps`]: Object.assign(new Error('x'), { response: { status: 403 } }),
    });
    expect(screen.queryByText(/Transaction numbers are missing/)).not.toBeInTheDocument();
  });

  it('shows data, audit and export readiness for the day', async () => {
    await open(detail());
    const strip = screen.getByLabelText('Store Day readiness');
    expect(within(strip).getByText('Source controls')).toBeInTheDocument();
    expect(within(strip).getByText('Complete')).toBeInTheDocument();
    expect(within(strip).getByText('Needs attention')).toBeInTheDocument();
    expect(within(strip).getByText('Not exported')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Store Day readiness' })).toBeInTheDocument();
    expect(within(strip).getByRole('columnheader', { name: 'Detail' })).toBeInTheDocument();
    const readiness = screen.getByRole('table', { name: 'Store Day readiness' });
    await userEvent.click(
      within(readiness).getByRole('button', { name: 'Review source controls' })
    );
    expect(window.location.search).toContain('tab=io');
  });

  it('does not send an incomplete source day to audit sign-off', async () => {
    const sourceIncomplete = detail({
      cases: [],
      readiness: {
        ...detail().readiness,
        ingest: { state: 'Incomplete', transactions: 5, detail: 'Waiting for source control' },
        audit: {
          state: 'Clean',
          open_cases: 0,
          unexplained_variances: 0,
          detail: 'No audit findings',
        },
      },
    });
    await open(sourceIncomplete);

    const readinessTable = screen.getByRole('table', { name: 'Store Day readiness' });
    const ruleChecksRow = within(readinessTable).getByRole('row', { name: /Rule checks/ });
    expect(within(ruleChecksRow).queryByRole('button', { name: 'Review sign-off' })).toBeNull();
    expect(within(ruleChecksRow).queryByRole('button', { name: 'Review audit cases' })).toBeNull();
  });

  it.each([
    { tab: 'totals', label: /Totals/ },
    { tab: 'closure', label: /Closure/ },
  ])(
    'opens the requested Store Day section from a worklist link ($tab)',
    async ({ tab, label }) => {
      window.history.replaceState({}, '', `?tab=${tab}`);
      await open(detail());

      expect(screen.getByRole('tab', { name: label })).toHaveAttribute('aria-selected', 'true');
    }
  );

  it('shows a source amount variance while preserving the reached operational close boundary', async () => {
    await open(
      detail({
        readiness: {
          ...detail().readiness,
          ingest: {
            state: 'Control variance',
            transactions: 5,
            detail: 'Reconciliation found a source control total variance',
          },
        },
      })
    );
    const strip = screen.getByLabelText('Store Day readiness');
    expect(within(strip).getByText('Control variance')).toBeInTheDocument();
    expect(
      within(strip).getByText(/Reconciliation found a source control total variance/)
    ).toBeInTheDocument();
    expect(within(strip).getByText('Operational close boundary')).toBeInTheDocument();
    expect(within(strip).getByText('Reached')).toBeInTheDocument();
  });

  it('warns that partial data is not final', async () => {
    await open(
      detail({
        data_quality: { state: 'Partial', detail: 'Built from fewer transactions than expected' },
      })
    );
    expect(screen.getByText(/These totals are partial/)).toBeInTheDocument();
    expect(screen.getByText(/fewer transactions than expected/)).toBeInTheDocument();
  });
});

describe('Store day detail: deleting an empty placeholder', () => {
  const emptyOpenDay = () =>
    detail({
      store_day: {
        id: 'd',
        store_id: 'S1',
        business_date: '2026-10-01',
        status: 'Open',
        audit_version: 0,
        totals_stale: false,
      },
      selected_version: 0,
      versions: [0],
      totals: [],
    });

  it('hides deletion from Finance', async () => {
    await open(emptyOpenDay(), ME('finance'));
    expect(screen.queryByRole('button', { name: 'Delete empty day…' })).not.toBeInTheDocument();
  });

  it('requires a reason and exact store-day confirmation before submitting deletion', async () => {
    await open(emptyOpenDay(), ME('it'), {
      [`GET ${DAY}/io-log`]: { controls: [], imports: [], exports: [] },
      [`POST ${DAY}/delete`]: { deleted: true },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Delete empty day…' }));

    const submit = screen.getByRole('button', { name: 'Delete Store Day' });
    const reason = screen.getByLabelText('Reason');
    const confirmation = screen.getByLabelText('Type S1/2026-10-01 to confirm');
    expect(submit).toBeDisabled();

    await userEvent.type(reason, 'Accidental empty placeholder');
    await userEvent.type(confirmation, 'S1/2026-10-02');
    expect(submit).toBeDisabled();

    await userEvent.clear(confirmation);
    await userEvent.type(confirmation, 'S1/2026-10-01');
    expect(submit).toBeEnabled();
    await userEvent.click(submit);

    await waitFor(() => expect(calls('post', `${DAY}/delete`)).toHaveLength(1));
    expect(calls('post', `${DAY}/delete`)[0][1]).toEqual({
      reason: 'Accidental empty placeholder',
      confirmation: 'S1/2026-10-01',
    });
  });
});

describe('Store day detail: explaining a variance', () => {
  it('asks for a reason when the variance is outside tolerance, then saves it', async () => {
    await open(detail(), ME('finance'), { [`POST ${DAY}/variance-explanations`]: {} });
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Explain…' }));

    expect(screen.getByText(/This variance is outside tolerance/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Find correction ID' })).toHaveAttribute(
      'href',
      '/corrections'
    );
    expect(screen.getByRole('link', { name: 'Find correction ID' })).toHaveAttribute(
      'target',
      '_blank'
    );
    const save = screen.getByRole('button', { name: 'Save explanation' });
    expect(save).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Reason'), 'Deposit posted next day');
    await userEvent.click(save);

    await waitFor(() => expect(calls('post', `${DAY}/variance-explanations`)).toHaveLength(1));
    expect(calls('post', `${DAY}/variance-explanations`)[0][1]).toEqual({
      total_id: 't-gl',
      reason: 'Deposit posted next day',
      case_id: null,
      correction_id: null,
    });
    expect(document.querySelector('.toast-stack .toast')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save explanation' })).not.toBeInTheDocument();
  });

  it('insists on a linked case or correction above the case threshold', async () => {
    await open(
      detail({ totals: [total({ outcome: 'Needs case', variance_amount: '30.00' })] }),
      ME('finance'),
      {
        [`POST ${DAY}/variance-explanations`]: {},
      }
    );
    await userEvent.click(screen.getByRole('button', { name: 'Explain…' }));
    await userEvent.type(screen.getByLabelText('Reason'), 'Missing deposit');

    const save = screen.getByRole('button', { name: 'Save explanation' });
    expect(save).toBeDisabled();
    await userEvent.selectOptions(screen.getByLabelText('Case'), 'c1');
    expect(save).toBeEnabled();
    await userEvent.click(save);
    await waitFor(() => expect(calls('post', `${DAY}/variance-explanations`)).toHaveLength(1));
    expect(calls('post', `${DAY}/variance-explanations`)[0][1]).toMatchObject({ case_id: 'c1' });
  });

  it('shows an explained variance with who explained it, and offers no further explanation', async () => {
    const explained = total({
      outcome: 'Needs reason',
      resolved: true,
      explanation: {
        id: 'e',
        audit_version: 1,
        variance_amount: '3.00',
        outcome: 'Needs reason',
        reason: 'Rounding at GL',
        case_id: 'c1',
        correction_id: null,
        explained_by: 'finance.user',
        created_at: '2026-10-02T00:00:00Z',
      },
    });
    await open(detail({ totals: [explained] }));

    expect(screen.getByText('Explained')).toBeInTheDocument();
    expect(screen.getByText(/Rounding at GL · case C-1 · finance\.user/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Explain…' })).not.toBeInTheDocument();
  });

  it('offers no explanation on a variance within tolerance', async () => {
    await open(detail({ totals: [total({ outcome: 'Within tolerance', resolved: true })] }));
    expect(screen.getByText('Within tolerance')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Explain…' })).not.toBeInTheDocument();
  });
});

describe('Store day detail: closing needs a second person', () => {
  const pending = (requestedBy: string) => ({
    closure_requests: [
      {
        id: 'q',
        requested_by: requestedBy,
        evidence_basis: 'Variances explained',
        status: 'Pending',
        reviewed_by: null,
        review_reason: null,
        created_at: '2026-10-02T09:00:00Z',
      },
    ],
  });

  it('shows the Store Day Agent and its evidence when an automatic close is complete', async () => {
    const evidenceBasis =
      'Automatic operational close: POS Day Close event received; 1 transaction(s); totals version 1 current';
    await open(
      detail({
        store_day: { ...detail().store_day, status: 'Closed' },
        agent_activity: [
          {
            id: 'agent-total',
            event_type: 'STORE_DAY_RETOTALED',
            actor: 'store-day-agent',
            step: 'Totals recalculated',
            outcome: 'Completed',
            occurred_at: '2026-10-02T09:59:00Z',
            audit_version: 1,
            reason: 'Totals were missing or stale.',
            source_boundary: null,
            rule_name: null,
            total_name: null,
            comparison: null,
            threshold: null,
            threshold_currency: null,
            dimensions: [],
          },
          {
            id: 'agent-rule',
            event_type: 'STORE_DAY_RULE_EVALUATION',
            actor: 'store-day-rules',
            step: 'Audit rule: POS Net',
            outcome: 'WithinThreshold',
            occurred_at: '2026-10-02T09:59:01Z',
            audit_version: 1,
            reason: null,
            source_boundary: null,
            rule_name: 'POS Net',
            total_name: 'POS Net',
            comparison: 'ABS_GT',
            threshold: '1.00',
            threshold_currency: 'USD',
            dimensions: [{ dimension: 'Store', observed: '100.00', breached: false }],
          },
          {
            id: 'agent-count-rule',
            event_type: 'STORE_DAY_RULE_EVALUATION',
            actor: 'store-day-rules',
            step: 'Audit rule: Transaction count',
            outcome: 'WithinThreshold',
            occurred_at: '2026-10-02T09:59:01Z',
            audit_version: 1,
            reason: null,
            source_boundary: null,
            rule_name: 'Transaction count',
            total_name: 'Transaction count',
            comparison: 'GT',
            threshold: '10',
            threshold_currency: null,
            dimensions: [{ dimension: 'Store', observed: '5', breached: false }],
          },
          {
            id: 'agent-closed',
            event_type: 'STORE_DAY_CLOSED',
            actor: 'store-day-agent',
            step: 'Operational close',
            outcome: 'Completed',
            occurred_at: '2026-10-02T10:00:00Z',
            audit_version: 1,
            reason: null,
            source_boundary: 'POS Day Close event received',
            rule_name: null,
            total_name: null,
            comparison: null,
            threshold: null,
            threshold_currency: null,
            dimensions: [],
          },
        ],
        closure_requests: [
          {
            id: 'agent-close',
            requested_by: 'store-day-agent',
            evidence_basis: evidenceBasis,
            status: 'Approved',
            reviewed_by: 'store-day-agent',
            reviewed_at: '2026-10-02T10:00:00Z',
            review_reason: null,
            created_at: '2026-10-02T10:00:00Z',
          },
        ],
      }),
      ME('finance', 'reviewer')
    );

    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));
    const request = screen.getByText(evidenceBasis).closest('.case-note') as HTMLElement | null;
    expect(request).toBeTruthy();
    expect(within(request!).getByText('Approved')).toBeVisible();
    expect(
      within(request!).getByText(/Store Day Agent.*Reviewed by Store Day Agent/)
    ).toBeVisible();
    expect(
      screen.queryByRole('button', { name: 'Approve operational close' })
    ).not.toBeInTheDocument();
    expect(screen.getByText('Operationally closed')).toBeVisible();
    const activitySection = screen.getByRole('region', {
      name: /Store Day Agent activity/,
    });
    const activity = within(activitySection).getByRole('table');
    expect(within(activity).getByText('Totals recalculated')).toBeVisible();
    expect(within(activity).getByText(/Total checked: POS Net/)).toBeVisible();
    expect(within(activity).getByText(/Observed \$100\.00 at Store/)).toBeVisible();
    expect(within(activity).getByText(/Rule threshold: ABS_GT \$1\.00/)).toBeVisible();
    expect(within(activity).getByText(/Observed 5 at Store/)).toBeVisible();
    expect(within(activity).queryByText(/Observed \$5\.00 at Store/)).not.toBeInTheDocument();
    expect(
      within(activity).getByText(/Source boundary: POS Day Close event received/)
    ).toBeVisible();
  });

  it('shows the source-boundary reason when the Store Day Agent leaves a day open', async () => {
    await open(
      detail({
        cases: [],
        totals: [
          total({
            calculated_amount: '100.00',
            declared_amount: '100.00',
            variance_amount: '0.00',
            outcome: 'Balanced',
            resolved: true,
          }),
        ],
        readiness: {
          ...detail().readiness,
          source_boundary: {
            ready: false,
            detail: 'Missing POS Day Close from register R2',
          },
          audit: {
            state: 'Clean',
            audit_status: 'Audited',
            overall_status: 'Sales Audit Complete',
            open_cases: 0,
            unexplained_variances: 0,
            detail: 'No open errors or unexplained variances',
            audited: true,
          },
          ready_to_close: false,
          operational_close_ready: false,
          operational_close_blockers: ['Source boundary: Missing POS Day Close from register R2'],
        },
        agent_activity: [
          {
            id: 'agent-review',
            event_type: 'STORE_DAY_AGENT_REVIEW_REQUIRED',
            actor: 'store-day-agent',
            step: 'Agent review',
            outcome: 'Awaiting source boundary',
            occurred_at: '2026-10-02T10:00:00Z',
            audit_version: 1,
            reason: 'Register R2 has not reported its close event.',
            source_boundary: 'Missing POS Day Close from register R2',
            rule_name: null,
            total_name: null,
            comparison: null,
            threshold: null,
            threshold_currency: null,
            dimensions: [],
          },
        ],
      }),
      ME('finance', 'reviewer')
    );

    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));
    const progress = screen.getByRole('list', { name: 'Store Day progress' });
    expect(within(progress).getByText('Audited · v1')).toBeVisible();
    expect(within(progress).getByText('Open')).toBeVisible();
    const readiness = screen.getByRole('table', { name: 'Store Day readiness' });
    const auditCompletion = within(readiness).getByRole('row', {
      name: /Audit completion Sales audit complete/i,
    });
    expect(auditCompletion).toBeVisible();
    const boundaryRow = within(readiness).getByRole('row', {
      name: /Operational close boundary Waiting/,
    });
    const registerEventsLink = within(boundaryRow).getByRole('link', {
      name: 'Review register events',
    });
    const registerEventsUrl = new URL(
      registerEventsLink.getAttribute('href')!,
      window.location.origin
    );
    expect(registerEventsUrl.pathname).toBe('/register-events');
    expect(registerEventsUrl.searchParams.get('store_id')).toBe('S1');
    expect(registerEventsUrl.searchParams.get('date_from')).toBe('2026-10-01');
    expect(registerEventsUrl.searchParams.get('date_to')).toBe('2026-10-01');
    expect(registerEventsUrl.searchParams.get('register_id')).toBe('R2');
    expect(registerEventsUrl.searchParams.get('event_type')).toBe('day_close');
    const activitySection = screen.getByRole('region', {
      name: /Store Day Agent activity/,
    });
    const activity = within(activitySection).getByRole('table');
    expect(within(activity).getByText('Awaiting source boundary')).toBeVisible();
    expect(
      within(activity).getByText(/Register R2 has not reported its close event/)
    ).toBeVisible();
    expect(within(activity).getByText(/Missing POS Day Close from register R2/)).toBeVisible();
    expect(screen.getByText('Auditing')).toBeVisible();

    await userEvent.click(screen.getByRole('button', { name: 'Review source controls' }));
    expect(await screen.findByRole('heading', { name: 'Source control totals' })).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Import log' })).toBeVisible();
  });

  it('disables operational close approval for the person who requested it', async () => {
    await open(detail(pending('me')), ME('finance', 'me'));
    expect(screen.getByRole('button', { name: 'Approve operational close' })).toBeDisabled();
    expect(
      screen.getByText('You requested closure; another user must approve it.')
    ).toBeInTheDocument();
  });

  it('lets someone else approve it', async () => {
    let closed = false;
    let closeAttempts = 0;
    const request = {
      id: 'q',
      requested_by: 'requester',
      evidence_basis: 'Variances explained',
      status: 'Pending',
      reviewed_by: null as string | null,
      reviewed_at: null as string | null,
      review_reason: null as string | null,
      created_at: '2026-10-02T09:00:00Z',
    };
    const openRequest = detail({ closure_requests: [request] });
    const approved = {
      ...openRequest,
      store_day: { ...openRequest.store_day, status: 'Closed' },
      closure_requests: [
        {
          ...request,
          status: 'Approved',
          reviewed_by: 'approver',
          reviewed_at: '2026-10-02T10:00:00Z',
        },
      ],
    };
    await open(detail(pending('requester')), ME('finance', 'approver'), {
      [`GET ${DAY}`]: () => (closed ? approved : openRequest),
      [`POST ${DAY}/close`]: () => {
        closeAttempts += 1;
        if (closeAttempts === 1)
          return apiFailure('Close approval service is temporarily unavailable.', 503);
        closed = true;
        return { status: 'Closed' };
      },
    });
    const approve = screen.getByRole('button', { name: 'Approve operational close' });
    expect(approve).toBeEnabled();
    await userEvent.click(approve);
    expect(
      await screen.findByText('Close approval service is temporarily unavailable.')
    ).toBeVisible();
    expect(approve).toBeEnabled();
    expect(screen.queryByText('Operationally closed')).toBeNull();
    expect(screen.queryByText('Store Day is operationally closed.')).toBeNull();

    await userEvent.click(approve);
    await waitFor(() => expect(calls('post', `${DAY}/close`)).toHaveLength(2));
    expect(screen.getByText('Operationally closed')).toBeVisible();
    expect(screen.queryByText('Store Day is operationally closed.')).not.toBeInTheDocument();
    expect(closeAttempts).toBe(2);
    expect(await screen.findByRole('button', { name: 'Reopen…' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));
    expect(await screen.findByText('1 open of 1')).toBeInTheDocument();
    expect(screen.getAllByText('Approved').length).toBeGreaterThan(0);
    const reviewer = screen.getByText(/Reviewed by approver/);
    expect(reviewer.textContent).toContain('2026');
    expect(screen.getByText('Variances explained')).toBeInTheDocument();
  });

  it('allows operational close approval while reconciliation findings remain open', async () => {
    await open(
      detail({ ...pending('requester'), close_blockers: ['unresolved reconciliation variance'] }),
      ME('finance', 'approver')
    );
    expect(screen.getByRole('button', { name: 'Approve operational close' })).toBeEnabled();
    expect(screen.getByText(/unresolved reconciliation variance/)).toBeInTheDocument();
  });
});

describe('Store day detail: reopening', () => {
  const closed = (over: Record<string, unknown> = {}) =>
    detail({
      store_day: { ...detail().store_day, status: 'Closed' },
      ...over,
    });

  it('holds sales and source reconciliation until operational close', async () => {
    await open(detail(), ME('analyst', 'auditor'));

    const reconcile = screen.getByRole('button', { name: 'Run sales & source reconciliation' });
    expect(reconcile.closest('.action-buttons')).toHaveAttribute('id', 'store-day-audit-actions');
    expect(reconcile).toBeDisabled();
    expect(
      screen.getByText('Sales and source reconciliation runs after operational close.')
    ).toBeVisible();
    expect(reconcile).toHaveAttribute(
      'title',
      'Available after the Store Day is operationally closed.'
    );
  });

  it('distinguishes the sales/source close gate from Finance bank settlement review', async () => {
    await open(detail(), ME('finance', 'finance.reviewer'));

    expect(
      screen.getByText('Sales and source reconciliation runs after operational close.')
    ).toBeVisible();
    expect(
      screen.getByRole('button', { name: 'Run sales & source reconciliation' })
    ).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Run bank reconciliation' })).toBeEnabled();
    const sectionHeadings = screen.getAllByRole('heading').map((heading) => heading.textContent);
    expect(sectionHeadings.indexOf('Status')).toBeLessThan(
      sectionHeadings.indexOf('Bank settlement reconciliation')
    );
    expect(
      screen.getByText(
        'Processor settlement date can differ from Store Day date (October 1, 2026).'
      )
    ).toBeVisible();
  });

  it('keeps reconciliation available after close and leaves closure separate', async () => {
    let reconciliationAttempts = 0;
    await open(closed(), ME('analyst', 'auditor'), {
      'POST /api/reconcile/refresh-errors': () =>
        ++reconciliationAttempts === 1
          ? apiFailure('Reconciliation service is temporarily unavailable.', 503)
          : {
              transactions_examined: 2,
              exception_details_examined: 1,
              cases_created: 1,
              new_exception_detail_cases: 0,
            },
    });
    expect(screen.getByRole('button', { name: 'Run sales & source reconciliation' })).toBeEnabled();
    expect(
      screen.getByRole('button', { name: 'Run sales & source reconciliation' })
    ).toHaveAttribute(
      'title',
      'Checks source matches after close and creates cases. Does not change close status.'
    );
    expect(
      screen.queryByRole('button', { name: 'Run bank reconciliation' })
    ).not.toBeInTheDocument();
    expect(
      screen.queryByText(/do not block or reverse operational close/i)
    ).not.toBeInTheDocument();
    const reconcile = screen.getByRole('button', { name: 'Run sales & source reconciliation' });
    await userEvent.click(reconcile);
    expect(
      await screen.findByText('Reconciliation service is temporarily unavailable.')
    ).toBeVisible();
    expect(reconcile).toBeEnabled();
    expect(screen.getByRole('tab', { name: /^Cases/ })).toHaveAttribute('aria-selected', 'false');
    expect(screen.getByText('Operationally closed')).toBeVisible();

    await userEvent.click(reconcile);
    await waitFor(() => expect(calls('post', '/api/reconcile/refresh-errors')).toHaveLength(2));
    expect(screen.getByRole('tab', { name: /^Cases/ })).toHaveAttribute('aria-selected', 'true');
    expect(
      screen.getByText(
        'Reconciliation completed: 2 unmatched transactions and 1 existing exception transaction checked; 1 case created. Store Day close status was not changed.'
      )
    ).toBeVisible();
    expect(calls('post', '/api/reconcile/refresh-errors').map(([, , config]) => config)).toEqual([
      { params: { business_date: '2026-10-01', store_id: 'S1' } },
      { params: { business_date: '2026-10-01', store_id: 'S1' } },
    ]);
    expect(reconciliationAttempts).toBe(2);
    expect(calls('post', `${DAY}/close`)).toHaveLength(0);
  });

  it('runs a bank-only settlement reconciliation for Finance without changing the closed day', async () => {
    await open(closed(), ME('finance', 'finance.reviewer'), {
      'POST /api/reconcile/bank-settlements': {
        settlement_date: '2026-10-02',
        bank_records_examined: 1,
        processor_settlements_examined: 1,
        exceptions: { BANK_VARIANCE: 1 },
        cases_created: 1,
      },
    });

    expect(screen.getByRole('button', { name: 'Run bank reconciliation' })).toBeEnabled();
    expect(
      screen.getByText(
        'Processor settlement date can differ from Store Day date (October 1, 2026).'
      )
    ).toBeVisible();
    expect(screen.getByText('Selected date: October 1, 2026')).toBeVisible();
    expect(screen.getByLabelText('Settlement date')).toHaveAttribute(
      'aria-describedby',
      'bank-settlement-date-help bank-settlement-date-selected'
    );
    await userEvent.clear(screen.getByLabelText('Settlement date'));
    expect(screen.getByText('Select a settlement date.')).toBeVisible();
    await userEvent.type(screen.getByLabelText('Settlement date'), '2026-10-02');
    expect(screen.getByText('Selected date: October 2, 2026')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Run bank reconciliation' }));

    await waitFor(() => expect(calls('post', '/api/reconcile/bank-settlements')).toHaveLength(1));
    expect(calls('post', '/api/reconcile/bank-settlements')[0][2]).toMatchObject({
      params: { settlement_date: '2026-10-02', store_id: 'S1' },
    });
    expect(
      within(screen.getByText('Bank settlement reconciliation').closest('section')!).getByRole(
        'status'
      )
    ).toHaveTextContent('1 bank record, 1 matched processor settlement, 1 finding, 1 new case.');
    expect(screen.getByRole('tab', { name: /^Cases/ })).toHaveAttribute('aria-selected', 'true');
    expect(calls('post', `${DAY}/close`)).toHaveLength(0);
    expect(calls('post', '/api/reconcile/refresh-errors')).toHaveLength(0);
  });

  it('explains why a closed day cannot be reopened and disables the button', async () => {
    await open(
      closed({
        reopen_blocked_by: [
          'The accounting period is closed through 2026-10-31; Finance must reopen the period first',
        ],
      })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Reopen…' }));

    expect(screen.getByText(/This Store Day cannot be reopened/)).toBeInTheDocument();
    expect(screen.getByText(/closed through 2026-10-31/)).toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Reopen rationale'), 'Late deposit');
    expect(screen.getByRole('button', { name: 'Reopen' })).toBeDisabled();
  });

  it('reopens with a rationale when nothing blocks it', async () => {
    let attempts = 0;
    await open(closed(), ME('finance'), {
      [`POST ${DAY}/reopen`]: () =>
        attempts++ === 0 ? apiFailure('Store Day could not be reopened.') : {},
    });
    await userEvent.click(screen.getByRole('button', { name: 'Reopen…' }));
    await userEvent.type(screen.getByLabelText('Reopen rationale'), 'Late deposit');
    await userEvent.click(screen.getByRole('button', { name: 'Reopen' }));

    await waitFor(() => expect(calls('post', `${DAY}/reopen`)).toHaveLength(1));
    expect(calls('post', `${DAY}/reopen`)[0][1]).toEqual({ rationale: 'Late deposit' });
    expect(await screen.findByText('Store Day could not be reopened.')).toBeInTheDocument();
    expect(screen.getByLabelText('Reopen rationale')).toHaveValue('Late deposit');

    await userEvent.click(screen.getByRole('button', { name: 'Reopen' }));
    await waitFor(() => expect(calls('post', `${DAY}/reopen`)).toHaveLength(2));
    expect(calls('post', `${DAY}/reopen`)[1][1]).toEqual({ rationale: 'Late deposit' });
  });

  it('lists every earlier reopen with who, why and who had closed it', async () => {
    await open(
      closed({
        reopens: [
          {
            id: 'r1',
            reopened_by: 'finance.user',
            reopened_at: '2026-10-05T10:00:00Z',
            reason: 'Missing deposit slip',
            closed_by: 'closer',
            closed_at: '2026-10-03T10:00:00Z',
            audit_version: 2,
          },
        ],
      })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Reopen…' }));

    expect(screen.getByRole('heading', { name: 'Reopen history (1)' })).toBeInTheDocument();
    const row = screen.getByText('Missing deposit slip').closest('tr') as HTMLElement;
    expect(within(row).getByText('finance.user')).toBeInTheDocument();
    expect(within(row).getByText(/closer/)).toBeInTheDocument();
    expect(within(row).getByText('v2')).toBeInTheDocument();
  });

  it('says a day that was never reopened has no history', async () => {
    await open(closed());
    await userEvent.click(screen.getByRole('button', { name: 'Reopen…' }));
    expect(screen.getByText('This Store Day has never been reopened.')).toBeInTheDocument();
  });
});

describe('Store day detail: role action boundaries', () => {
  it('keeps shared audit work available to Sales Auditors', async () => {
    await open(
      detail({
        readiness: {
          ingest: { state: 'Complete', transactions: 5, detail: 'ok' },
          audit: { state: 'Clean', open_cases: 0, unexplained_variances: 0, detail: 'clean' },
          export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
          ready_to_close: true,
        },
      }),
      ME('analyst', 'audit.manager')
    );

    expect(screen.getByRole('button', { name: 'Re-total' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Request operational close…' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Explain…' })).toBeInTheDocument();
  });

  it('shows full analysis links to Sales Auditors', async () => {
    await open(detail(), ME('analyst', 'auditor@example.test'));
    await userEvent.click(screen.getByRole('tab', { name: 'Analysis' }));
    const analysisViews = screen.getByRole('table', { name: 'Store Day analysis views' });
    expect(within(analysisViews).getAllByRole('row')).toHaveLength(8);
    expect(await screen.findByText(/Not audited: 2/)).toBeInTheDocument();
    expect(screen.getByText('Partially Loaded')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: '09/30/2026' })).toHaveAttribute(
      'href',
      '/store-days/S1/2026-09-30'
    );
    expect(await screen.findByRole('link', { name: /^Transactions/ })).toHaveAttribute(
      'href',
      '/transactions?store_id=S1&date_from=2026-10-01&date_to=2026-10-01'
    );
    expect(screen.getByRole('link', { name: /^Cashier \/ Register Summary/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /^Product Summary/ })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: /GL Journal Preview/ })).not.toBeInTheDocument();
  });
});

describe('Store day detail: organized status and totals', () => {
  const plain = (
    id: string,
    name: string,
    level: string,
    dimension: string | null,
    amount: string
  ) =>
    total({
      id,
      name,
      level,
      dimension,
      calculated_amount: amount,
      declared_amount: null,
      variance_amount: null,
      outcome: null,
      tolerance: undefined,
    });
  const mixed = [
    total({}),
    plain('t-net', 'POS Net', 'Store', null, '100.00'),
    plain('t-card', 'POS Net', 'Tender', 'Card', '60.00'),
    plain('t-r2', 'POS Net', 'Register', 'R2', '40.00'),
    plain('t-r1', 'POS Net', 'Register', 'R1', '60.00'),
    total({
      id: 't-misc',
      name: 'Drawer adjustment',
      level: 'Store',
      calculated_amount: '3.00',
      declared_amount: null,
      variance_amount: null,
      outcome: null,
      category: 'Miscellaneous',
    }),
  ];

  it('groups totals into balancing, store figures and one table per breakdown', async () => {
    await open(detail({ totals: mixed }));
    expect(
      screen.queryByText(/Store Day totals show current calculated values/)
    ).not.toBeInTheDocument();
    const balancing = screen.getByRole('region', { name: 'Balancing' });
    expect(within(balancing).getByText('POS Control Declared')).toBeInTheDocument();
    expect(within(balancing).getByRole('button', { name: 'Explain…' })).toBeInTheDocument();
    const store = screen.getByRole('region', { name: 'Other store totals' });
    expect(within(store).getByText('POS Net')).toBeInTheDocument();
    expect(within(store).queryByRole('columnheader', { name: 'Declared' })).toBeNull();
    const miscellaneous = screen.getByRole('region', { name: 'Miscellaneous' });
    expect(within(miscellaneous).getByText('Drawer adjustment')).toBeInTheDocument();
    const registers = screen.getByRole('region', { name: 'By register' });
    const rows = within(registers).getAllByRole('row').slice(1);
    expect(rows.map((r) => within(r).getAllByRole('cell')[0].textContent)).toEqual([
      'R1POS Net',
      'R2POS Net',
    ]);
    expect(screen.getByRole('region', { name: 'By tender' })).toBeInTheDocument();
  });

  it('opens the Total audit trail from miscellaneous totals with the Store Day and total preselected', async () => {
    await open(detail({ totals: mixed }));

    const miscellaneous = screen.getByRole('region', { name: 'Miscellaneous' });
    const row = within(miscellaneous).getByRole('row', { name: /Drawer adjustment/ });
    const link = within(row).getByRole('link', { name: 'Total audit trail' });
    const target = new URL(link.getAttribute('href')!, 'http://localhost');

    expect(target.pathname).toBe('/totals');
    expect(target.searchParams.get('tab')).toBe('trail');
    expect(target.searchParams.get('store_id')).toBe('S1');
    expect(target.searchParams.get('date_from')).toBe('2026-10-01');
    expect(target.searchParams.get('date_to')).toBe('2026-10-01');
    expect(target.searchParams.get('total_name')).toBe('Drawer adjustment');
    expect(target.searchParams.get('level')).toBe('Store');
  });

  it('shows an exact declared/calculated match as balanced with no variance action', async () => {
    await open(
      detail({
        cases: [],
        totals: [
          total({
            calculated_amount: '100.00',
            declared_amount: '100.00',
            variance_amount: '0.00',
            outcome: 'Balanced',
          }),
        ],
        readiness: {
          ingest: { state: 'Complete', transactions: 5, detail: 'ok' },
          source_boundary: { ready: true, detail: 'POS Day Close event received' },
          audit: { state: 'Clean', open_cases: 0, unexplained_variances: 0, detail: 'clean' },
          export: { state: 'Not exported', records: 0, pending: 0, acknowledged: 0 },
          ready_to_close: true,
        },
        close_blockers: [],
      })
    );

    const balancing = screen.getByRole('region', { name: 'Balancing' });
    expect(within(balancing).getByText('Balanced')).toBeInTheDocument();
    expect(within(balancing).queryByRole('button', { name: 'Explain…' })).toBeNull();
  });

  it('shows unavailable comparison sides as missing instead of balanced zeroes', async () => {
    await open(
      detail({
        totals: [
          total({
            name: 'POS Control Declared',
            calculated_amount: '0.00',
            declared_amount: '0.00',
            variance_amount: null,
            comparison_status: 'MISSING_BOTH',
          }),
        ],
      })
    );

    const balancing = screen.getByRole('region', { name: 'Balancing' });
    expect(within(balancing).getAllByText('Missing')).toHaveLength(2);
    expect(within(balancing).getByText('Both sources unavailable')).toBeInTheDocument();
    expect(within(balancing).queryByText('Balanced')).toBeNull();
  });

  it('orders store totals by configured display group before total name', async () => {
    const laterGroup = total({
      id: 'z-sales',
      name: 'A Sales',
      level: 'Store',
      declared_amount: null,
      variance_amount: null,
      outcome: null,
      tolerance: undefined,
      display_group: 20,
    });
    const earlierGroup = total({
      id: 'a-sales',
      name: 'Z Sales',
      level: 'Store',
      declared_amount: null,
      variance_amount: null,
      outcome: null,
      tolerance: undefined,
      display_group: 10,
    });
    await open(detail({ totals: [laterGroup, earlierGroup] }));

    const store = screen.getByRole('region', { name: 'Other store totals' });
    const rows = within(store).getAllByRole('row').slice(1);
    expect(rows.map((row) => within(row).getAllByRole('cell')[0].textContent)).toEqual([
      'Z Sales',
      'A Sales',
    ]);
  });

  it('shows workbook POS, System Calc and system-required flags on the total row', async () => {
    await open(
      detail({
        totals: [
          total({
            name: 'OVRSHT_S',
            declared_amount: null,
            variance_amount: null,
            outcome: null,
            tolerance: undefined,
            category: 'Over/Short',
            reporting_category: 'Tender Type',
            corresponds_to_rtlog: true,
            system_calculated: true,
            required_by_system: true,
          }),
        ],
      })
    );

    const store = screen.getByRole('region', { name: 'Cash and over/short' });
    expect(
      within(store).getByText('Tender Type · POS value: Yes · System Calc: Yes · System required')
    ).toBeInTheDocument();
  });

  it('shows every group by default and lets the reviewer narrow the view', async () => {
    await open(detail({ totals: mixed }));
    expect(screen.getByRole('region', { name: 'Balancing' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'By register' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Miscellaneous' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'By register 2' }));
    expect(screen.getByRole('region', { name: 'By register' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Balancing' })).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Show all' }));
    expect(screen.getByRole('region', { name: 'Balancing' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Miscellaneous' })).toBeInTheDocument();
  });

  it('narrows to the groups with a variance when asked', async () => {
    await open(detail({ totals: mixed }));
    await userEvent.click(screen.getByRole('button', { name: 'Out of balance only' }));
    expect(screen.getByRole('region', { name: 'Balancing' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Other store totals' })).toBeNull();
    expect(screen.queryByRole('region', { name: 'By register' })).toBeNull();
  });

  it('collects what stands in the way of closure in one list, with the actions in the header', async () => {
    await open(
      detail({
        close_blockers: ['1 open case(s)'],
        store_day: { ...detail().store_day, totals_stale: true },
      })
    );
    const list = screen.getByRole('list', { name: 'Needs attention' });
    expect(screen.getByText('Needs attention (2)')).toBeInTheDocument();
    expect(
      within(list).getByText('Audit, reconciliation and totals review (1)')
    ).toBeInTheDocument();
    expect(within(list).getByText(/1 open case/)).toBeInTheDocument();
    expect(within(list).queryByText(/1 open case\(s\)/)).not.toBeInTheDocument();
    expect(
      screen.getByText(
        /variance findings remain follow-up and do not hold Store Day operational close/i
      )
    ).toBeInTheDocument();
    expect(within(list).getByText(/New data arrived/)).toBeInTheDocument();
    expect(within(list).queryByText(/1 variance needs an explanation/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review totals' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Re-total' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Review cases' })).toBeInTheDocument();
  });

  it('tells Finance after a re-total when Over/Short has no Accounted For total to balance against', async () => {
    let retotalAttempts = 0;
    await open(
      detail({ store_day: { ...detail().store_day, totals_stale: true } }),
      ME('finance', 'me'),
      {
        [`POST ${DAY}/retotal`]: () =>
          ++retotalAttempts === 1
            ? apiFailure('Re-total service is temporarily unavailable.', 503)
            : {
                store_day: detail().store_day,
                transactions: 5,
                totals_created: 9,
                warnings: [
                  'Over/Short has no Accounted For total configured, so it cannot balance.',
                ],
              },
      }
    );
    await userEvent.click(screen.getByRole('button', { name: 'Re-total' }));
    const dialog = await screen.findByRole('dialog', { name: 'Re-total Store Day' });
    expect(within(dialog).getByRole('button', { name: /^Re-total$/ })).toBeDisabled();
    await userEvent.type(screen.getByLabelText('Reason'), 'Late source feed was applied');
    await userEvent.click(within(dialog).getByRole('button', { name: /^Re-total$/ }));

    expect(await screen.findByText('Re-total service is temporarily unavailable.')).toBeVisible();
    expect(screen.getByRole('dialog', { name: 'Re-total Store Day' })).toBeVisible();
    expect(screen.getByLabelText('Reason')).toHaveValue('Late source feed was applied');
    expect(screen.queryByText('Re-totaled 5 transactions; 9 totals created.')).toBeNull();

    await userEvent.click(within(dialog).getByRole('button', { name: /^Re-total$/ }));

    expect(
      await screen.findByText('Re-totaled 5 transactions; 9 totals created.')
    ).toBeInTheDocument();
    expect(await screen.findByText(/Over\/Short has no Accounted For total/)).toBeInTheDocument();
    expect(calls('post', `${DAY}/retotal`).map(([, body]) => body)).toEqual([
      { reason: 'Late source feed was applied' },
      { reason: 'Late source feed was applied' },
    ]);
    expect(retotalAttempts).toBe(2);
  });

  it('locks Store Day history pagination while the next page is loading', async () => {
    const firstPage = Array.from({ length: 15 }, (_, index) => ({
      id: `history-${index + 1}`,
      event_type: 'AUDIT_REVIEWED',
      description: `Audit event ${index + 1}`,
      actor: 'auditor',
      created_at: '2026-10-01T12:00:00Z',
    }));
    let completeNextPage: (() => void) | undefined;
    const current = detail({
      history: firstPage,
      history_pagination: { total: 16, page: 1, pages: 2 },
    });
    await open(current, ME('analyst', 'auditor'), {
      [`GET ${DAY}`]: (config?: { params?: Record<string, unknown> }) => {
        const params = config?.params as Record<string, unknown> | undefined;
        if (params?.history_page === 2) {
          return new Promise((resolve) => {
            completeNextPage = () =>
              resolve({
                ...current,
                history: [
                  {
                    id: 'history-16',
                    event_type: 'AUDIT_REVIEWED',
                    description: 'Audit event 16',
                    actor: 'auditor',
                    created_at: '2026-10-01T12:00:00Z',
                  },
                ],
                history_pagination: { total: 16, page: 2, pages: 2 },
              });
          });
        }
        return current;
      },
    });

    await userEvent.click(screen.getByRole('tab', { name: /History/ }));
    const nextPage = screen.getByRole('button', { name: 'Load next 1 event' });
    await userEvent.click(nextPage);
    await waitFor(() => expect(nextPage).toBeDisabled());
    expect(nextPage).toHaveTextContent('Loading history…');
    await userEvent.click(nextPage);
    await waitFor(() =>
      expect(calls('get', DAY).filter((call) => call[1]?.params?.history_page === 2)).toHaveLength(
        1
      )
    );

    completeNextPage?.();
    expect(await screen.findByText('Audit event 16')).toBeInTheDocument();
  });
});

describe('Store Day audit-record downloads', () => {
  it('offers exports only when matching audit records are available', async () => {
    const download = vi.spyOn(csv, 'downloadCsv').mockImplementation(() => {});
    const closure = {
      id: 'close-1',
      requested_by: 'store-day-agent',
      evidence_basis: 'POS Day Close event received; totals version 1 current',
      status: 'Approved',
      reviewed_by: 'store-day-agent',
      review_reason: null,
      created_at: '2026-10-02T09:00:00Z',
    };
    const history = {
      id: 'event-1',
      event_type: 'AUDIT_REVIEWED',
      description: 'Sales totals reviewed',
      actor: 'auditor',
      created_at: '2026-10-01T12:00:00Z',
    };
    await open(detail({ closure_requests: [closure], history: [history] }), ME('finance'), {
      [`GET ${DAY}/sequence-gaps`]: {
        registers: [{ register_id: 'R1', missing: [4], count: 1, dismissed: [] }],
        pagination: { page: 1, page_size: 100, total: 1, pages: 1 },
      },
    });

    const user = userEvent.setup();
    await user.click(screen.getByRole('tab', { name: /Closure/ }));
    const closureExport = screen.getByRole('button', { name: 'Export closure history CSV' });
    expect(closureExport).toBeVisible();
    await user.click(closureExport);
    expect(download).toHaveBeenLastCalledWith(
      'S1-2026-10-01-closure-requests.csv',
      ['Requested at', 'Status', 'Requested by', 'Evidence basis', 'Reviewed by', 'Review reason'],
      [
        [
          '2026-10-02T09:00:00Z',
          'Approved',
          'Store Day Agent',
          'POS Day Close event received; totals version 1 current',
          'Store Day Agent',
          null,
        ],
      ]
    );

    await user.click(screen.getByRole('tab', { name: /History/ }));
    const historyExport = screen.getByRole('button', { name: 'Export loaded history CSV' });
    expect(historyExport).toBeVisible();
    await user.click(historyExport);
    expect(download).toHaveBeenLastCalledWith(
      'S1-2026-10-01-audit-history-loaded.csv',
      ['Recorded at', 'Event', 'Description', 'Actor'],
      [['2026-10-01T12:00:00Z', 'Audit reviewed', 'Sales totals reviewed', 'auditor']]
    );

    await user.click(screen.getByRole('tab', { name: /Missing transactions/ }));
    const gapsExport = screen.getByRole('button', { name: 'Export loaded gaps CSV' });
    expect(gapsExport).toBeVisible();
    await user.click(gapsExport);
    expect(download).toHaveBeenLastCalledWith(
      'S1-2026-10-01-missing-transactions-loaded.csv',
      ['Register', 'Transaction number', 'Status', 'Reason', 'Decided by', 'Decided at'],
      [['R1', 4, 'Needs review', '', '', '']]
    );
    download.mockRestore();
  });

  it('hides exports when the matching audit record list is empty', async () => {
    await open(detail(), ME('finance'), {
      [`GET ${DAY}/sequence-gaps`]: {
        registers: [],
        pagination: { page: 1, page_size: 100, total: 0, pages: 1 },
      },
    });

    await userEvent.click(screen.getByRole('tab', { name: /Closure/ }));
    expect(screen.getByText('No closure requests yet.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Export closure history CSV' })).toBeNull();

    await userEvent.click(screen.getByRole('tab', { name: /History/ }));
    expect(screen.getByText('No history yet.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Export loaded history CSV' })).toBeNull();

    await userEvent.click(screen.getByRole('tab', { name: /Missing transactions/ }));
    expect(screen.getByText('No missing transaction numbers were found.')).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Export loaded gaps CSV' })).toBeNull();
  });
});
