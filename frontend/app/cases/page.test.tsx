import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import CasesPage from '@/app/cases/page';
import { calls, renderAs } from '@/test/utils';

const casesUrl =
  '/api/action-center/cases?snoozed=all&stage=&page=1&page_size=50&sort=exposure&dir=desc';
const criticalCasesUrl =
  '/api/action-center/cases?snoozed=all&stage=&priority=Critical&page=1&page_size=50&sort=exposure&dir=desc';
const savedQueueUrl =
  '/api/action-center/cases?snoozed=all&stage=&q=R1&status=Open&priority=Critical&assignee=unassigned&store=STORE-1&date_from=2026-12-02&date_to=2026-12-02&page=2&page_size=25&sort=priority&dir=desc';
const sharedQueueUrl =
  '/api/action-center/cases?snoozed=all&stage=&q=R1&status=Open&priority=High&assignee=me&page=2&page_size=25&sort=evidence&dir=desc';
const unassignedCasesUrl =
  '/api/action-center/cases?snoozed=all&stage=&assignee=unassigned&page=1&page_size=50&sort=exposure&dir=desc';

it('explains that cases appear when an audit check finds an issue', async () => {
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: { items: [], total: 0, pages: 1 },
    'GET /api/action-center/facets?snoozed=all&stage=': { status: [] },
  });

  expect(await screen.findByText('No cases yet')).toBeVisible();
  expect(screen.getByText('Cases appear here when an audit check finds an issue.')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Review Store Days' })).toHaveAttribute(
    'href',
    '/store-days'
  );
});

it('shows the case business date with an unambiguous month name', async () => {
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'case-date-format',
          case_number: 'CASE-DATE-FORMAT',
          case_type: 'SKU_NOT_FOUND',
          store_id: 'STORE-1',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'High',
          amount: '8.00',
          exposure: '8.00',
          evidence: 60,
          business_date: '2026-10-01',
          investigation_status: 'Ready for Decision',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 1,
      pages: 1,
    },
    'GET /api/action-center/facets?snoozed=all&stage=': { status: [{ value: 'Open', count: 1 }] },
  });

  const caseLink = await screen.findByRole('link', { name: 'CASE-DATE-FORMAT' });
  expect(caseLink.closest('tr')).toHaveTextContent('Oct 1, 2026');
  expect(
    within(caseLink.closest('tr') as HTMLElement).getByRole('link', {
      name: 'Open Store Day STORE-1 on 2026-10-01',
    })
  ).toHaveAttribute('href', '/store-days/STORE-1/2026-10-01?tab=cases');
});

it('shows currency codes beside exception and exposure amounts in the case queue', async () => {
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'case-mixed-currency',
          case_number: 'CASE-CAD-1',
          case_type: 'TENDER_MISMATCH',
          store_id: 'STORE-CA',
          currency: 'CAD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'High',
          amount: '80.00',
          exposure: '95.00',
          evidence: 60,
          business_date: '2026-10-01',
          investigation_status: 'Ready for Decision',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
        {
          id: 'case-unknown-currency',
          case_number: 'CASE-CURRENCY-UNKNOWN',
          case_type: 'TENDER_MISMATCH',
          store_id: 'STORE-UNKNOWN',
          currency: null,
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '5.00',
          exposure: '5.00',
          evidence: 60,
          business_date: '2026-10-01',
          investigation_status: 'Ready for Decision',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 2,
      pages: 1,
    },
    'GET /api/action-center/facets?snoozed=all&stage=': { status: [{ value: 'Open', count: 1 }] },
  });

  const caseRow = (await screen.findByRole('link', { name: 'CASE-CAD-1' })).closest(
    'tr'
  ) as HTMLElement;
  expect(within(caseRow).getAllByText('CAD', { exact: true })).toHaveLength(2);
  expect(within(caseRow).getAllByText('CA$80.00')).toHaveLength(1);
  expect(caseRow.querySelector('.case-queue-amount')).toHaveClass('case-queue-amount');
  const unknownCurrencyRow = (
    await screen.findByRole('link', { name: 'CASE-CURRENCY-UNKNOWN' })
  ).closest('tr') as HTMLElement;
  expect(within(unknownCurrencyRow).getAllByText('Currency unknown')).toHaveLength(2);
  expect(within(unknownCurrencyRow).queryByText(/currency unknown\)/i)).not.toBeInTheDocument();
});

it('shows overdue and at-risk SLA states in the case queue next to each next step', async () => {
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'case-overdue',
          case_number: 'CASE-OVERDUE',
          case_type: 'TENDER_MISMATCH',
          store_id: 'STORE-1',
          currency: 'USD',
          amount_needs_review: false,
          status: 'In Review',
          priority: 'High',
          amount: '80.00',
          exposure: '80.00',
          evidence: 100,
          business_date: '2026-12-01',
          investigation_status: 'Ready for Decision',
          assigned_to: 'auditor.one',
          sla_due_at: '2026-12-02T10:00:00Z',
          sla_state: 'breached',
          snoozed_until: null,
        },
        {
          id: 'case-at-risk',
          case_number: 'CASE-AT-RISK',
          case_type: 'PRODUCT_NOT_FOUND',
          store_id: 'STORE-2',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '24.00',
          exposure: '24.00',
          evidence: 50,
          business_date: '2026-12-01',
          investigation_status: 'In Progress',
          assigned_to: 'auditor.two',
          sla_due_at: '2026-12-08T10:00:00Z',
          sla_state: 'at_risk',
          snoozed_until: null,
        },
        {
          id: 'case-awaiting-source',
          case_number: 'CASE-AWAITING-SOURCE',
          case_type: 'PRODUCT_NOT_FOUND',
          store_id: 'STORE-3',
          currency: 'CAD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '24.00',
          exposure: '24.00',
          evidence: 50,
          business_date: '2026-12-01',
          investigation_status: 'Awaiting Evidence',
          assigned_to: 'auditor.three',
          sla_due_at: '2026-12-09T10:00:00Z',
          sla_state: 'ok',
          snoozed_until: null,
        },
      ],
      total: 3,
      pages: 1,
    },
    'GET /api/action-center/facets?snoozed=all&stage=': {
      status: [
        { value: 'In Review', count: 1 },
        { value: 'Open', count: 2 },
      ],
    },
  });

  const overdueLink = await screen.findByRole('link', { name: 'CASE-OVERDUE' });
  const overdueRow = overdueLink.closest('tr')!;
  expect(within(overdueRow).getByText('auditor.one')).toBeVisible();
  expect(within(overdueRow).getByText('SLA overdue')).toBeVisible();
  expect(within(overdueRow).getByText('Review recommendation')).toBeVisible();
  const atRiskLink = screen.getByRole('link', { name: 'CASE-AT-RISK' });
  const atRiskRow = atRiskLink.closest('tr')!;
  expect(within(atRiskRow).getByText('auditor.two')).toBeVisible();
  expect(within(atRiskRow).getByText('SLA due soon')).toBeVisible();
  expect(within(atRiskRow).getByText('Investigation in progress')).toBeVisible();
  expect(within(atRiskRow).queryByText('SLA overdue')).not.toBeInTheDocument();
  const awaitingSourceRow = screen
    .getByRole('link', { name: 'CASE-AWAITING-SOURCE' })
    .closest('tr')!;
  expect(within(awaitingSourceRow).getByText('Await source data')).toBeVisible();
  expect(within(awaitingSourceRow).queryByText('Complete evidence')).not.toBeInTheDocument();
});

it('opens a shared case queue scoped to the imported stores and business date', async () => {
  localStorage.clear();
  window.history.replaceState(
    null,
    '',
    '/cases?store=S1%2CS2&date_from=2026-10-01&date_to=2026-10-01'
  );
  const scopedUrl =
    '/api/action-center/cases?snoozed=all&stage=&store=S1%2CS2&date_from=2026-10-01&date_to=2026-10-01&page=1&page_size=50&sort=exposure&dir=desc';
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${scopedUrl}`]: { items: [], total: 0, pages: 1 },
    'GET /api/action-center/facets?snoozed=all&stage=': { status: [] },
  });

  expect(await screen.findByRole('textbox', { name: 'Store IDs' })).toHaveValue('S1,S2');
  expect(screen.getByLabelText('Business date from')).toHaveValue('2026-10-01');
  expect(screen.getByLabelText('Business date to')).toHaveValue('2026-10-01');
  await waitFor(() => expect(calls('get', scopedUrl)).toHaveLength(1));
  expect(window.location.search).toContain('store=S1%2CS2');
  expect(window.location.search).toContain('date_from=2026-10-01');
  expect(window.location.search).toContain('date_to=2026-10-01');
});

it('filters the case queue by priority and recovers from an empty result', async () => {
  const user = userEvent.setup();
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'case-1',
          case_number: 'DEMO-SC-0123456789ABCDEF0123456789',
          case_type: 'ITEM_NOT_FOUND',
          store_id: 'DEMO-STORE-LOCATION-2067844A9D1CF805',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '12.00',
          exposure: '12.00',
          evidence: 50,
          business_date: '2026-12-02',
          investigation_status: 'Not Started',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 1,
      pages: 1,
    },
    [`GET ${criticalCasesUrl}`]: { items: [], total: 0, pages: 1 },
    'GET /api/action-center/facets?snoozed=all&stage=': {
      status: [{ value: 'Open', count: 1 }],
    },
  });

  const caseLink = await screen.findByRole('link', {
    name: 'DEMO-SC-0123456789ABCDEF0123456789',
  });
  expect(screen.getByRole('columnheader', { name: 'Owner' })).toBeVisible();
  expect(caseLink).toHaveAttribute('title', 'DEMO-SC-0123456789ABCDEF0123456789');
  expect(caseLink.closest('tr')?.querySelector('.case-queue-store')).toHaveAttribute(
    'title',
    'DEMO-STORE-LOCATION-2067844A9D1CF805'
  );
  expect(caseLink.closest('tr')?.querySelector('.case-queue-store')).toHaveTextContent(
    'DEMO-STORE-LOCATION-2067844A9D1CF805'
  );
  expect(within(caseLink.closest('tr')!).getByText('Unassigned')).toBeVisible();
  const evidenceProgress = within(caseLink.closest('tr')!).getByRole('progressbar', {
    name: 'Evidence completeness',
  });
  expect(evidenceProgress).toHaveAttribute('aria-valuenow', '50');
  expect(caseLink.closest('tr')).toHaveTextContent('50%');
  expect(evidenceProgress.parentElement).toHaveAttribute('title', 'Evidence completeness: 50%');
  await user.click(screen.getByRole('button', { name: 'Critical' }));
  expect(await screen.findByText('No cases found')).toBeInTheDocument();
  expect(screen.getByText('Nothing matches this view.')).toBeInTheDocument();
  expect(calls('get', criticalCasesUrl)).toHaveLength(1);

  await user.click(screen.getByRole('button', { name: 'Clear filters' }));
  await waitFor(() => expect(calls('get', casesUrl)).toHaveLength(2));
  expect(
    await screen.findByRole('link', { name: 'DEMO-SC-0123456789ABCDEF0123456789' })
  ).toBeInTheDocument();
});

it('filters the case queue to unassigned work and shares that owner filter in the URL', async () => {
  const user = userEvent.setup();
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'assigned-case',
          case_number: 'CASE-ASSIGNED',
          case_type: 'TENDER_MISMATCH',
          store_id: 'STORE-1',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '10.00',
          exposure: '10.00',
          evidence: 50,
          business_date: '2026-12-02',
          investigation_status: 'Not Started',
          assigned_to: 'auditor.one',
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 1,
      pages: 1,
    },
    [`GET ${unassignedCasesUrl}`]: { items: [], total: 0, pages: 1 },
    'GET /api/action-center/facets?snoozed=all&stage=': { status: [] },
  });

  expect(await screen.findByText('CASE-ASSIGNED')).toBeVisible();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Owner' }), 'unassigned');

  expect(await screen.findByText('No cases found')).toBeVisible();
  expect(calls('get', unassignedCasesUrl)).toHaveLength(1);
  expect(window.location.search).toContain('assignee=unassigned');
  await user.click(screen.getByRole('button', { name: 'Clear filters' }));
  await waitFor(() => expect(calls('get', casesUrl)).toHaveLength(2));
  expect(screen.getByRole('combobox', { name: 'Owner' })).toHaveValue('');
});

it('labels Finance posting records as references and links to audited totals', async () => {
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'finance-reference-1',
          case_number: 'FIN-REF-001',
          case_type: 'GL_VARIANCE',
          store_id: 'STORE-1',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'High',
          amount: '100.00',
          exposure: '100.00',
          evidence: 60,
          business_date: '2026-12-02',
          investigation_status: 'Not Started',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 1,
      pages: 1,
    },
    'GET /api/action-center/facets?snoozed=all&stage=': {
      status: [{ value: 'Open', count: 1 }],
    },
  });

  const row = await screen.findByRole('row', { name: /FIN-REF-001/ });
  expect(within(row).getAllByRole('cell')[1]).toHaveTextContent('—');
  expect(row).toHaveTextContent('Finance posting reference');
  expect(row).toHaveTextContent('Reference only');
  expect(row).toHaveTextContent('External');
  expect(row).not.toHaveTextContent('Unassigned');
  expect(row).not.toHaveTextContent('$100.00');
  expect(within(row).getByRole('link', { name: 'Open audited totals exports' })).toHaveAttribute(
    'href',
    '/exports?dataset=audited_totals'
  );
  expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
});

it('does not show the previous case queue while a changed filter is loading', async () => {
  const user = userEvent.setup();
  localStorage.clear();
  let finish!: (value: unknown) => void;
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'case-1',
          case_number: 'SA-20261203-001',
          case_type: 'ITEM_NOT_FOUND',
          store_id: 'STORE-1',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '12.00',
          exposure: '12.00',
          evidence: 50,
          business_date: '2026-12-02',
          investigation_status: 'Not Started',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 1,
      pages: 1,
    },
    [`GET ${criticalCasesUrl}`]: () =>
      new Promise((resolve) => {
        finish = resolve;
      }),
    'GET /api/action-center/facets?snoozed=all&stage=': {
      status: [{ value: 'Open', count: 1 }],
    },
  });

  expect(await screen.findByText('SA-20261203-001')).toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Critical' }));
  expect(await screen.findByRole('status', { name: 'Loading cases' })).toBeInTheDocument();
  expect(screen.queryByText('SA-20261203-001')).not.toBeInTheDocument();

  finish({ items: [], total: 0, pages: 1 });
  expect(await screen.findByText('No cases found')).toBeInTheDocument();
});

it('applies a saved audit queue with its search, status, priority, sort and page settings', async () => {
  localStorage.clear();
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': {
      views: [
        {
          name: 'R1 critical open cases',
          params: {
            q: 'R1',
            status: 'Open',
            priority: 'Critical',
            assignee: 'unassigned',
            store: 'STORE-1',
            date_from: '2026-12-02',
            date_to: '2026-12-02',
            sort: 'priority',
            dir: 'desc',
            page: '2',
            page_size: '25',
          },
        },
      ],
    },
    [`GET ${casesUrl}`]: {
      items: [
        {
          id: 'case-default',
          case_number: 'SA-20261203-001',
          case_type: 'ITEM_NOT_FOUND',
          store_id: 'STORE-1',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Normal',
          amount: '12.00',
          exposure: '12.00',
          evidence: 50,
          business_date: '2026-12-02',
          investigation_status: 'Not Started',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 1,
      pages: 1,
    },
    [`GET ${savedQueueUrl}`]: {
      items: [
        {
          id: 'case-saved',
          case_number: 'SA-20261203-042',
          case_type: 'MISSING_ITEM',
          store_id: 'STORE-42',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'Critical',
          amount: '20.00',
          exposure: '20.00',
          evidence: 25,
          business_date: '2026-12-02',
          investigation_status: 'Not Started',
          assigned_to: null,
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 26,
      pages: 2,
    },
    'GET /api/action-center/facets?snoozed=all&stage=': {
      status: [{ value: 'Open', count: 26 }],
    },
  });

  await screen.findByText('SA-20261203-001');
  await userEvent.click(screen.getByRole('button', { name: /Saved views/ }));
  await userEvent.click(screen.getByRole('menuitem', { name: 'R1 critical open cases' }));

  expect(await screen.findByText('SA-20261203-042')).toBeInTheDocument();
  expect(screen.getByRole('searchbox', { name: 'Search cases' })).toHaveValue('R1');
  expect(screen.getByRole('combobox', { name: 'Status' })).toHaveValue('Open');
  expect(screen.getByRole('combobox', { name: 'Owner' })).toHaveValue('unassigned');
  expect(screen.getByRole('textbox', { name: 'Store IDs' })).toHaveValue('STORE-1');
  expect(screen.getByLabelText('Business date from')).toHaveValue('2026-12-02');
  expect(screen.getByLabelText('Business date to')).toHaveValue('2026-12-02');
  expect(screen.getByRole('button', { name: 'Critical' })).toHaveAttribute('aria-pressed', 'true');
  expect(calls('get', savedQueueUrl)).toHaveLength(1);
  expect(window.location.search).toContain('page=2');
  expect(window.location.search).toContain('page_size=25');
});

it('restores the full case queue state from a shared URL', async () => {
  localStorage.clear();
  window.history.replaceState(
    null,
    '',
    '/cases?q=R1&status=Open&priority=High&assignee=me&sort=evidence&dir=desc&page=2&page_size=25'
  );
  await renderAs(<CasesPage />, undefined, {
    'GET /api/me/saved-views/cases': { views: [] },
    [`GET ${sharedQueueUrl}`]: {
      items: [
        {
          id: 'case-shared',
          case_number: 'SA-20261203-043',
          case_type: 'ITEM_NOT_FOUND',
          store_id: 'STORE-43',
          currency: 'USD',
          amount_needs_review: false,
          status: 'Open',
          priority: 'High',
          amount: '18.00',
          exposure: '18.00',
          evidence: 75,
          business_date: '2026-12-02',
          investigation_status: 'In Review',
          assigned_to: 'auditor',
          sla_due_at: null,
          snoozed_until: null,
        },
      ],
      total: 60,
      pages: 3,
    },
    'GET /api/action-center/facets?snoozed=all&stage=': {
      status: [{ value: 'Open', count: 60 }],
    },
  });

  expect(await screen.findByText('SA-20261203-043')).toBeInTheDocument();
  expect(screen.getByRole('row', { name: /SA-20261203-043/ })).toHaveTextContent('auditor');
  expect(screen.getByRole('searchbox', { name: 'Search cases' })).toHaveValue('R1');
  expect(screen.getByRole('combobox', { name: 'Status' })).toHaveValue('Open');
  expect(screen.getByRole('combobox', { name: 'Owner' })).toHaveValue('me');
  expect(screen.getByRole('button', { name: 'High' })).toHaveAttribute('aria-pressed', 'true');
  expect(calls('get', sharedQueueUrl)).toHaveLength(1);
  expect(window.location.search).toContain('sort=evidence');
  expect(window.location.search).toContain('dir=desc');
  expect(window.location.search).toContain('page=2');
  expect(window.location.search).toContain('page_size=25');
  window.history.replaceState(null, '', '/cases');
});
