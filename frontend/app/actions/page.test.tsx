import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const { pushMock } = vi.hoisted(() => ({ pushMock: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: pushMock, replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/actions',
  useSearchParams: () => new URLSearchParams(),
}));
import ActionCenterPage from '@/app/actions/page';
import { apiFailure, calls, ME, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const assignmentResult = { action: 'assign', ok: 1, requested: 1, skipped_count: 0, skipped: [] };
const routes = (extra: Routes = {}): Routes => ({
  'GET /api/me/saved-views/action_center': { views: [] },
  'GET /api/action-center/facets?stage=open': {
    status: [],
    priority: [],
    case_type: [],
    store: [],
  },
  'GET /api/action-center/summary': {
    needs_decision: 0,
    sla_breached: 0,
    at_risk: 0,
    unassigned: 1,
    mine: 0,
    snoozed: 0,
    open_total: 1,
    open_exposure: '10.00',
    amounts_by_currency: [{ currency: 'USD', amount: '10.00' }],
    currency: 'USD',
    stale_amount_cases: 0,
    stores_affected: 1,
    closed: 0,
    straight_through_rate: null,
    by_day: [],
  },
  'GET /api/batch/status': { freshness: 'fresh', data_as_of: '2026-10-01T10:00:00Z' },
  'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
    items: [
      {
        id: 'case-1',
        case_number: 'CASE-1',
        case_type: 'Tax mismatch',
        store_id: 'S1',
        currency: 'USD',
        amount_needs_review: false,
        business_date: '2026-10-01',
        status: 'Open',
        priority: 'Normal',
        amount: '10.00',
        exposure: '10.00',
        evidence: 50,
        investigation_status: 'In Investigation',
        assigned_to: null,
        sla_due_at: null,
        sla_state: 'none',
        snoozed_until: null,
        age_hours: 1,
      },
    ],
    total: 1,
    pages: 1,
  },
  'GET /api/agent/eligible': { cases: [] },
  'GET /api/action-center/assignees': {
    items: [{ user_identifier: 'alice@example.test', display_name: 'Alice Auditor' }],
    total: 1,
  },
  'POST /api/action-center/bulk': assignmentResult,
  ...extra,
});

beforeEach(() => {
  pushMock.mockClear();
  localStorage.clear();
  sessionStorage.clear();
  window.history.replaceState(null, '', '/actions');
});

describe('Action Center: case queue', () => {
  it('shows the currency beside amount and exposure in the mixed-currency worklist', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst', 'auditor@example.test'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-cad',
              case_number: 'CASE-CAD',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'CAD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '12.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 1,
          pages: 1,
        },
      })
    );

    const caseButton = await screen.findByRole('button', { name: 'Open CASE-CAD' });
    const row = caseButton.closest('tr') as HTMLElement;
    expect(within(row).getAllByText('CAD', { exact: true })).toHaveLength(2);
  });

  it('keeps a long owner identifier inside its cell and exposes the full value on hover', async () => {
    const owner = 'marcus.auditor@example.test';
    await renderAs(
      <ActionCenterPage />,
      ME('analyst', 'manager@example.test'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-1',
              case_number: 'CASE-1',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: owner,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 1,
          pages: 1,
        },
        'GET /api/action-center/cases?stage=open&assignee=unassigned&sort=sla&dir=asc&page=1&page_size=50':
          {
            items: [],
            total: 0,
            pages: 1,
          },
      })
    );

    const ownerCell = await screen.findByRole('cell', { name: owner });
    expect(ownerCell).toHaveClass('ac-owner');
    expect(ownerCell).toHaveAttribute('title', owner);
    const ownerFilter = screen.getByRole('combobox', { name: 'Owner' });
    expect(ownerFilter).toHaveDisplayValue('Anyone');
    expect(screen.getByRole('combobox', { name: 'Group by' })).toHaveDisplayValue('No grouping');
    await userEvent.selectOptions(ownerFilter, 'unassigned');
    const activeOwnerFilter = await screen.findByRole('button', { name: 'Remove filter Owner' });
    expect(activeOwnerFilter).toHaveTextContent('Owner: unassigned');
    await userEvent.click(activeOwnerFilter);
    expect(ownerFilter).toHaveDisplayValue('Anyone');
  });

  it('uses a readable label for register-event exception codes', async () => {
    const testRoutes = routes({
      'GET /api/action-center/facets?stage=open': {
        status: [],
        priority: [],
        case_type: [{ value: 'VOID_NO_ORIG', count: 1 }],
        store: [],
      },
      'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
        items: [
          {
            id: 'case-1',
            case_number: 'CASE-1',
            case_type: 'VOID_NO_ORIG',
            store_id: 'S1',
            currency: 'USD',
            amount_needs_review: false,
            business_date: '2026-10-01',
            status: 'Open',
            priority: 'Normal',
            amount: '10.00',
            exposure: '10.00',
            evidence: 50,
            investigation_status: 'In Investigation',
            assigned_to: null,
            sla_due_at: null,
            sla_state: 'none',
            snoozed_until: null,
            age_hours: 1,
          },
        ],
        total: 1,
        pages: 1,
      },
    });
    await renderAs(<ActionCenterPage />, ME('analyst'), testRoutes);

    expect(await screen.findByRole('row', { name: /Void without original/ })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'More filters' }));
    expect(
      within(screen.getByLabelText('Type')).getByRole('option', {
        name: 'Void without original (1)',
      })
    ).toBeInTheDocument();
  });

  it('shows evidence readiness and business date in the case row', async () => {
    await renderAs(<ActionCenterPage />, ME('analyst'), routes());

    const openCase = await screen.findByRole('button', { name: 'Open CASE-1' });
    expect(openCase).toHaveTextContent('2026-10-01');
    expect(openCase).toHaveTextContent('Investigation: In investigation');
    expect(openCase.querySelectorAll('small')).toHaveLength(1);
    expect(openCase.querySelector('.ac-case-number')).toHaveTextContent('CASE-1');
    const row = openCase.closest('tr');
    expect(row).not.toBeNull();
    const columns = screen.getByRole('table').querySelectorAll('col');
    expect(columns[2]).toHaveStyle({ width: '11%' });
    expect(columns[6]).toHaveStyle({ width: '7%' });
    expect(columns[8]).toHaveStyle({ width: '20%' });
    expect(row).toHaveTextContent('50%');
    expect(row).toHaveTextContent('Tax mismatch');
    expect(row?.querySelector('[data-label="Evidence"]')).toHaveTextContent('50%');
    expect(screen.getByRole('columnheader', { name: 'Evidence' })).toBeInTheDocument();

    await userEvent.click(openCase);
    expect(pushMock).toHaveBeenCalledWith('/cases/case-1');
  });

  it('offers a direct way to recover from an empty filtered queue', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/facets?stage=done': {
          status: [],
          priority: [],
          case_type: [],
          store: [],
        },
        'GET /api/action-center/cases?stage=done&sort=sla&dir=asc&page=1&page_size=50': {
          items: [],
          total: 0,
          pages: 1,
        },
      })
    );
    await screen.findByRole('button', { name: 'Open CASE-1' });

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Stage' }), 'done');
    expect(await screen.findByText('No cases match these filters.')).toBeInTheDocument();
    await userEvent.click(
      within(screen.getByText('No cases match these filters.').parentElement!).getByRole('button', {
        name: 'Clear filters',
      })
    );

    expect(screen.getByRole('combobox', { name: 'Stage' })).toHaveValue('open');
    expect(await screen.findByRole('button', { name: 'Open CASE-1' })).toBeInTheDocument();
  });

  it('saves and reapplies a named queue view with its filters', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/facets?stage=done': {
          status: [],
          priority: [],
          case_type: [],
          store: [],
        },
        'GET /api/action-center/cases?stage=done&sort=sla&dir=asc&page=1&page_size=50': {
          items: [],
          total: 0,
          pages: 1,
        },
        'PUT /api/me/saved-views/action_center': { views: [] },
      })
    );
    await screen.findByRole('button', { name: 'Open CASE-1' });

    await userEvent.click(screen.getByRole('button', { name: 'Saved views' }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Save current view' }));
    const nameDialog = screen.getByRole('dialog', { name: 'Name this Action Center view' });
    await userEvent.type(within(nameDialog).getByRole('textbox'), 'Needs follow-up');
    await userEvent.click(within(nameDialog).getByRole('button', { name: 'Save view' }));

    await waitFor(() => expect(calls('put', '/api/me/saved-views/action_center')).toHaveLength(1));
    expect(calls('put', '/api/me/saved-views/action_center')[0][1]).toMatchObject({
      views: [
        {
          name: 'Needs follow-up',
          f: { stage: 'open' },
          sort: { sort: 'sla', dir: 'asc' },
          groupBy: '',
          pageSize: 50,
        },
      ],
    });

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Stage' }), 'done');
    await screen.findByText('No cases match these filters.');
    await userEvent.click(screen.getByRole('button', { name: /Saved views/ }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Needs follow-up' }));

    expect(screen.getByRole('combobox', { name: 'Stage' })).toHaveValue('open');
    expect(await screen.findByRole('button', { name: 'Open CASE-1' })).toBeInTheDocument();
  });

  it('hides the previous queue while the selected stage is loading', async () => {
    let finishQueue!: (value: unknown) => void;
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/facets?stage=done': {
          status: [],
          priority: [],
          case_type: [],
          store: [],
        },
        'GET /api/action-center/cases?stage=done&sort=sla&dir=asc&page=1&page_size=50': () =>
          new Promise((resolve) => {
            finishQueue = resolve;
          }),
      })
    );
    await screen.findByRole('button', { name: 'Open CASE-1' });

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Stage' }), 'done');
    expect(screen.getByText(/Updating…/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Open CASE-1' })).not.toBeInTheDocument();
    expect(screen.getByText('Loading…')).toBeInTheDocument();

    await act(async () => {
      finishQueue({ items: [], total: 0, pages: 1 });
    });
    expect(await screen.findByText('No cases match these filters.')).toBeInTheDocument();
  });

  it('retries an Action Center queue request after it fails', async () => {
    let attempts = 0;
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': () =>
          attempts++ === 0
            ? apiFailure('temporary outage', 503)
            : {
                items: [
                  {
                    id: 'case-1',
                    case_number: 'CASE-1',
                    case_type: 'Tax mismatch',
                    store_id: 'S1',
                    currency: 'USD',
                    amount_needs_review: false,
                    business_date: '2026-10-01',
                    status: 'Open',
                    priority: 'Normal',
                    amount: '10.00',
                    exposure: '10.00',
                    evidence: 50,
                    investigation_status: 'In Investigation',
                    assigned_to: null,
                    sla_due_at: null,
                    sla_state: 'none',
                    snoozed_until: null,
                    age_hours: 1,
                  },
                ],
                total: 1,
                pages: 1,
              },
      })
    );

    expect(await screen.findByText('Could not load data.')).toBeInTheDocument();
    expect(screen.queryByText('No open cases.')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByRole('button', { name: 'Open CASE-1' })).toBeInTheDocument();
    expect(attempts).toBe(2);
  });

  it('offers filter recovery when a grouped queue is empty', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/facets?stage=done': {
          status: [],
          priority: [],
          case_type: [],
          store: [],
        },
        'GET /api/action-center/groups?stage=done&by=case_type': [],
      })
    );
    await screen.findByRole('button', { name: 'Open CASE-1' });
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Stage' }), 'done');
    await userEvent.selectOptions(screen.getByLabelText('Group by'), 'case_type');

    expect(await screen.findByText('No groups match these filters.')).toBeInTheDocument();
    await userEvent.click(
      within(screen.getByText('No groups match these filters.').parentElement!).getByRole(
        'button',
        {
          name: 'Clear filters',
        }
      )
    );
    expect(screen.getByRole('combobox', { name: 'Stage' })).toHaveValue('open');
  });

  it('uses a queue-specific empty message when no cases need action', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [],
          total: 0,
          pages: 1,
        },
      })
    );

    expect(await screen.findByText('No cases need action.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
  });

  it('runs a bulk investigation and shows why a selected case was skipped', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'POST /api/action-center/bulk': {
          action: 'investigate',
          ok: 1,
          requested: 2,
          skipped_count: 1,
          skipped: [
            {
              case_id: 'case-2',
              case_number: 'CASE-2',
              reason: 'no exception records to investigate',
            },
          ],
        },
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-1',
              case_number: 'CASE-1',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 50,
              investigation_status: 'Pending',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
            {
              id: 'case-2',
              case_number: 'CASE-2',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 0,
              investigation_status: 'Pending',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 2,
          pages: 1,
        },
      })
    );
    await screen.findByRole('button', { name: 'Open CASE-1' });
    expect(document.querySelector('.cc-live')).toHaveTextContent('2 matching cases');

    await userEvent.keyboard('x');
    expect(screen.getByLabelText('Select CASE-1')).toBeChecked();
    await userEvent.click(screen.getByLabelText('Select CASE-2'));
    const bulkActions = screen.getByText('2 selected').closest('.ac-bulk');
    expect(bulkActions).not.toBeNull();
    expect(
      within(bulkActions as HTMLElement).getByRole('button', { name: 'Investigate' })
    ).toBeVisible();
    expect(
      within(bulkActions as HTMLElement).queryByRole('button', { name: /approve|resolve|close/i })
    ).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('This applies to 2 cases');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(1));
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'investigate',
      ids: ['case-1', 'case-2'],
    });
    const result = await screen.findByRole('status', { name: 'Bulk action result' });
    expect(result).toHaveTextContent('Investigation: 1 of 2 cases investigated, 1 skipped.');
    const skipped = within(result).getByRole('region', { name: 'Skipped cases' });
    expect(skipped).toHaveTextContent(
      'Open skipped case CASE-2: no exception records to investigate'
    );
    expect(within(skipped).getByRole('link', { name: 'Open skipped case CASE-2' })).toHaveAttribute(
      'href',
      '/cases/case-2#records'
    );
  });

  it('lets an auditor snooze and restore a case from the Snoozed quick view', async () => {
    let snoozed = false;
    const snoozedCase = {
      id: 'case-snoozed',
      case_number: 'CASE-SNOOZED',
      case_type: 'Tender mismatch',
      store_id: 'S1',
      currency: 'USD',
      amount_needs_review: false,
      business_date: '2026-10-01',
      status: 'Open',
      priority: 'Normal',
      amount: '10.00',
      exposure: '10.00',
      evidence: 2,
      investigation_status: 'In Investigation',
      assigned_to: null,
      sla_due_at: null,
      sla_state: 'none',
      snoozed_until: '2026-10-02T12:00:00Z',
      age_hours: 1,
    };
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/facets?stage=open&snoozed=only': {
          status: [],
          priority: [],
          case_type: [],
          store: [],
        },
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': () => ({
          items: snoozed ? [] : [snoozedCase],
          total: snoozed ? 0 : 1,
          pages: 1,
        }),
        'GET /api/action-center/cases?stage=open&snoozed=only&sort=sla&dir=asc&page=1&page_size=50':
          () => ({
            items: snoozed ? [snoozedCase] : [],
            total: snoozed ? 1 : 0,
            pages: 1,
          }),
        'POST /api/action-center/bulk': (config) => {
          const action = (config?.data as { action: string }).action;
          snoozed = action === 'snooze';
          return {
            action,
            ok: 1,
            requested: 1,
            skipped_count: 0,
            skipped: [],
          };
        },
      })
    );

    await screen.findByRole('button', { name: 'Open CASE-SNOOZED' });
    await userEvent.click(screen.getByLabelText('Select CASE-SNOOZED'));
    expect(screen.getByRole('button', { name: 'Snooze 24h' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Unsnooze' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Snooze 24h' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    expect(await screen.findByRole('status', { name: 'Bulk action result' })).toHaveTextContent(
      'Snooze: 1 of 1 case snoozed.'
    );
    expect(await screen.findByText('No cases need action.')).toBeInTheDocument();

    await userEvent.click(await screen.findByRole('button', { name: 'Snoozed' }));
    await screen.findByRole('button', { name: 'Open CASE-SNOOZED' });
    await userEvent.click(screen.getByLabelText('Select CASE-SNOOZED'));
    expect(screen.getByRole('button', { name: 'Unsnooze' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Snooze 24h' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Unsnooze' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('This applies to 1 case.');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(2));
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'snooze',
      params: { hours: 24 },
      ids: ['case-snoozed'],
    });
    expect(calls('post', '/api/action-center/bulk')[1][1]).toMatchObject({
      action: 'unsnooze',
      params: {},
      ids: ['case-snoozed'],
    });
    expect(await screen.findByRole('status', { name: 'Bulk action result' })).toHaveTextContent(
      'Unsnooze: 1 of 1 case unsnoozed.'
    );
    expect(await screen.findByText('No cases match these filters.')).toBeInTheDocument();
  });

  it('preserves selected cases on earlier pages when selecting the next page', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-1',
              case_number: 'CASE-1',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 2,
          pages: 2,
        },
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=2&page_size=50': {
          items: [
            {
              id: 'case-2',
              case_number: 'CASE-2',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '20.00',
              exposure: '20.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 2,
          pages: 2,
        },
        'POST /api/action-center/bulk': {
          action: 'investigate',
          ok: 2,
          requested: 2,
          skipped_count: 0,
          skipped: [],
        },
      })
    );

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await screen.findByRole('button', { name: 'Open CASE-2' });
    await userEvent.click(screen.getByLabelText('Select page'));

    expect(document.querySelector('.ac-bulk')).toHaveTextContent('2 selected');
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(1));
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'investigate',
      ids: ['case-1', 'case-2'],
    });
  });

  it('confirms all matching cases using the current filters instead of page IDs', async () => {
    let finishBulk!: (value: unknown) => void;
    const pendingBulk = new Promise((resolve) => {
      finishBulk = resolve;
    });
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-1',
              case_number: 'CASE-1',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 2,
          pages: 1,
        },
        'POST /api/action-center/bulk': () => pendingBulk,
      })
    );

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Select all 2 matching' }));
    expect(document.querySelector('.ac-bulk')).toHaveTextContent(
      '2 selected· all matching the current filters'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }));
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'This applies to 2 cases matching your current filters.'
    );
    expect(screen.getByRole('dialog')).toHaveTextContent(
      'Completed cases save independently; failed cases are listed for individual retry.'
    );
    expect(screen.getByRole('dialog')).not.toHaveTextContent('$5,000');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    expect(screen.getByRole('button', { name: 'Investigating…' })).toBeDisabled();

    await act(async () => {
      finishBulk({
        action: 'investigate',
        ok: 2,
        requested: 2,
        skipped_count: 0,
        skipped: [],
      });
    });

    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(1));
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'investigate',
      select_all: { stage: 'open' },
    });
    expect(calls('post', '/api/action-center/bulk')[0][1]).not.toHaveProperty('ids');
  });

  it('makes a capped bulk run clear that later matching cases were not processed', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-1',
              case_number: 'CASE-1',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 201,
          pages: 5,
        },
        'POST /api/action-center/bulk': {
          action: 'investigate',
          ok: 200,
          requested: 200,
          skipped_count: 0,
          skipped: [],
          truncated: true,
          limits: { agent_actions: 200, bulk: 1000 },
        },
      })
    );

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Select all 201 matching' }));
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    const result = await screen.findByRole('status', { name: 'Bulk action result' });
    expect(result).toHaveTextContent(/Only the first 200 cases were included/);
    expect(result).toHaveTextContent(/Cases beyond that limit were not processed/);
    expect(result).toHaveTextContent(/Narrow the filters before starting another batch/);
    expect(result).not.toHaveTextContent('Run again for the rest');
  });

  it('continues a capped bulk action with a confirmed batch that excludes prior case IDs', async () => {
    const processed = ['case-1', 'case-2'];
    let batch = 0;
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': {
          items: [
            {
              id: 'case-1',
              case_number: 'CASE-1',
              case_type: 'Tax mismatch',
              store_id: 'S1',
              currency: 'USD',
              amount_needs_review: false,
              business_date: '2026-10-01',
              status: 'Open',
              priority: 'Normal',
              amount: '10.00',
              exposure: '10.00',
              evidence: 50,
              investigation_status: 'In Investigation',
              assigned_to: null,
              sla_due_at: null,
              sla_state: 'none',
              snoozed_until: null,
              age_hours: 1,
            },
          ],
          total: 3,
          pages: 1,
        },
        'POST /api/action-center/bulk': () =>
          batch++ === 0
            ? {
                action: 'investigate',
                ok: 2,
                requested: 2,
                skipped_count: 0,
                skipped: [],
                truncated: true,
                limits: { agent_actions: 2, bulk: 1000 },
                batch_ids: processed,
              }
            : {
                action: 'investigate',
                ok: 1,
                requested: 1,
                skipped_count: 0,
                skipped: [],
                truncated: false,
                limits: { agent_actions: 2, bulk: 1000 },
                batch_ids: ['case-3'],
              },
      })
    );

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Select all 3 matching' }));
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    const firstResult = await screen.findByRole('status', { name: 'Bulk action result' });
    expect(firstResult).toHaveTextContent('Only the first 2 cases were included.');
    await userEvent.click(screen.getByRole('button', { name: 'Continue with next batch' }));
    expect(screen.getByRole('dialog')).toHaveTextContent('2 cases already processed');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(2));
    expect(calls('post', '/api/action-center/bulk')[1][1]).toMatchObject({
      action: 'investigate',
      select_all: { stage: 'open' },
      exclude_ids: processed,
    });
    expect(screen.getByRole('status', { name: 'Bulk action result' })).toHaveTextContent(
      'Investigation: 1 of 1 case investigated'
    );
    expect(screen.queryByRole('button', { name: 'Continue with next batch' })).toBeNull();
  });

  it('shows skipped reasons and agent proposals without expanding a panel', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('finance'),
      routes({
        'GET /api/agent/eligible': {
          count: 2,
          truncated: true,
          cases: [
            {
              case_id: 'case-2',
              case_number: 'CASE-2',
              case_type: 'TIMING_DIFFERENCE',
              amount: '24.00',
              exposure: '80.00',
              currency: 'USD',
              disposition: 'Timing',
              confidence: 'High',
              finding: 'Processor refund settled after cutoff in the next cycle',
              evidence_ids: [
                'bd1f883b-c45a-406d-8434-e2f882374a1d',
                '778697f1-9f19-4f94-9e21-66b806d81bf0',
              ],
            },
          ],
        },
        'POST /api/action-center/bulk': {
          action: 'approve',
          ok: 0,
          requested: 1,
          skipped_count: 1,
          skipped: [
            {
              case_id: 'case-2',
              case_number: 'CASE-2',
              reason: 'Evidence review is incomplete.',
            },
          ],
        },
      })
    );
    expect(await screen.findByRole('region', { name: 'Agent-proposed cases' })).toHaveTextContent(
      'CASE-2'
    );
    expect(screen.getByRole('heading', { name: 'Action Center' }).parentElement).toHaveTextContent(
      '1 matching case · 2 agent proposals'
    );
    const proposalTable = screen.getByRole('table', { name: 'Agent-proposed cases' });
    expect(within(proposalTable).getByText('Timing difference')).toBeVisible();
    expect(within(proposalTable).getByText('Timing')).toBeVisible();
    expect(within(proposalTable).getByText('High')).toBeVisible();
    expect(
      within(proposalTable).getByRole('columnheader', { name: 'Financial impact' })
    ).toBeVisible();
    expect(
      within(proposalTable).getByText('Processor refund settled after cutoff in the next cycle')
    ).toBeVisible();
    const citedRecords = within(proposalTable).getByLabelText(
      '2 cited records: bd1f883b-c45a-406d-8434-e2f882374a1d, 778697f1-9f19-4f94-9e21-66b806d81bf0'
    );
    expect(citedRecords).toHaveTextContent('2 cited records');
    expect(citedRecords).toHaveAttribute(
      'title',
      'bd1f883b-c45a-406d-8434-e2f882374a1d\n778697f1-9f19-4f94-9e21-66b806d81bf0'
    );
    expect(
      within(proposalTable).queryByText('bd1f883b-c45a-406d-8434-e2f882374a1d', {
        exact: true,
      })
    ).not.toBeInTheDocument();
    expect(
      within(proposalTable).queryByText('778697f1-9f19-4f94-9e21-66b806d81bf0', {
        exact: true,
      })
    ).not.toBeInTheDocument();
    const proposalRow = within(proposalTable).getByRole('row', { name: /CASE-2/ });
    expect(within(proposalRow).getByText('Exception amount')).toBeVisible();
    expect(within(proposalRow).getByText('Exposure')).toBeVisible();
    expect(within(proposalRow).getByText('$24.00')).toBeVisible();
    expect(within(proposalRow).getByText('$80.00')).toBeVisible();
    expect(
      within(proposalTable).getByRole('link', { name: 'CASE-2 · Open case evidence' })
    ).toHaveAttribute('href', '/cases/case-2#records');
    expect(screen.getByText(/Showing 1 of 2 eligible cases/)).toHaveTextContent(
      'Approval applies only to the cases shown below.'
    );
    expect(screen.getByRole('button', { name: 'Approve 1 shown' })).toBeVisible();

    await userEvent.click(screen.getByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Approve 1 shown' }));
    const confirmation = screen.getByRole('dialog');
    expect(confirmation).toHaveTextContent('This applies to 1 case.');
    expect(confirmation).toHaveTextContent(
      'Approval starts a separate workflow for each case. It does not close cases'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'approve',
      ids: ['case-2'],
    });
    const skipped = await screen.findByRole('region', { name: 'Skipped cases' });
    expect(skipped).toHaveTextContent('Open skipped case CASE-2: Evidence review is incomplete.');
    expect(within(skipped).getByRole('link', { name: 'Open skipped case CASE-2' })).toHaveAttribute(
      'href',
      '/cases/case-2#records'
    );
    const result = screen.getByRole('status', { name: 'Bulk action result' });
    expect(result).toHaveTextContent('Recommendation approval: 0 of 1 case approved, 1 skipped.');
    expect(within(result).getByRole('region', { name: 'Skipped cases' })).toBeVisible();
    expect(within(result).getByRole('button', { name: 'Dismiss' })).toBeVisible();
  });

  it('removes an approved agent proposal after the Action Center refreshes eligibility', async () => {
    let eligibilityReads = 0;
    await renderAs(
      <ActionCenterPage />,
      ME('finance'),
      routes({
        'GET /api/agent/eligible': () => {
          eligibilityReads += 1;
          return eligibilityReads === 1
            ? {
                count: 1,
                truncated: false,
                cases: [
                  {
                    case_id: 'proposed-case-1',
                    case_number: 'CASE-PROPOSED-1',
                    case_type: 'ITEM_NOT_FOUND',
                    amount: '24.00',
                    currency: 'USD',
                    disposition: 'Manual Review',
                    confidence: 'High',
                    finding: 'Receipt confirms the corrected Product code.',
                    evidence_ids: ['receipt-1'],
                  },
                ],
              }
            : { count: 0, truncated: false, cases: [] };
        },
        'POST /api/action-center/bulk': {
          action: 'approve',
          ok: 1,
          requested: 1,
          skipped_count: 0,
          skipped: [],
        },
      })
    );

    const proposals = await screen.findByRole('region', { name: 'Agent-proposed cases' });
    expect(within(proposals).getByText('CASE-PROPOSED-1')).toBeVisible();
    expect(within(proposals).getByText('Unavailable')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Approve 1 shown' }));
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    const result = await screen.findByRole('status', { name: 'Bulk action result' });
    expect(result).toHaveTextContent(
      'Recommendation approval: 1 of 1 case approved. Approved cases remain open until their action and required validation are complete.'
    );
    await waitFor(() => expect(calls('get', '/api/agent/eligible')).toHaveLength(2));
    await waitFor(() =>
      expect(screen.queryByRole('region', { name: 'Agent-proposed cases' })).not.toBeInTheDocument()
    );
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'approve',
      ids: ['proposed-case-1'],
    });
  });

  it('keeps Finance approval proposals off the Sales Auditor Action Center', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/agent/eligible': {
          count: 1,
          truncated: false,
          cases: [
            {
              case_id: 'finance-only-proposal',
              case_number: 'CASE-FINANCE-ONLY',
              case_type: 'ITEM_NOT_FOUND',
              amount: '24.00',
              currency: 'USD',
              disposition: 'Manual Review',
              confidence: 'High',
              finding: 'Receipt confirms the corrected Product code.',
              evidence_ids: ['receipt-1'],
            },
          ],
        },
      })
    );

    await screen.findByRole('button', { name: 'Open CASE-1' });
    expect(screen.queryByRole('region', { name: 'Agent-proposed cases' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Approve .* shown/ })).not.toBeInTheDocument();
    expect(calls('get', '/api/agent/eligible')).toHaveLength(0);
  });

  it('shows proposal lookup failure and lets Finance retry it', async () => {
    let attempts = 0;
    const testRoutes = routes({
      'GET /api/agent/eligible': () => {
        attempts += 1;
        return attempts === 1
          ? apiFailure('temporary service failure', 503)
          : {
              count: 0,
              truncated: false,
              cases: [],
            };
      },
    });
    await renderAs(<ActionCenterPage />, ME('finance'), testRoutes);

    const failure = await screen.findByRole('alert');
    expect(failure).toHaveTextContent('Could not load agent approval proposals');
    expect(failure).not.toHaveTextContent('no proposals');
    await userEvent.click(within(failure).getByRole('button', { name: 'Retry proposals' }));
    await waitFor(() => expect(calls('get', '/api/agent/eligible')).toHaveLength(2));
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('explains when proposal lookup is blocked by unavailable audit configuration', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('finance'),
      routes({
        'GET /api/agent/eligible': apiFailure(
          'Sales Audit configuration is unavailable: Ontology context refresh failed.',
          503
        ),
      })
    );

    const failure = await screen.findByRole('alert');
    expect(failure).toHaveTextContent(
      'Agent approval proposals are unavailable because Sales Audit configuration could not be verified.'
    );
    expect(within(failure).getByRole('link', { name: 'Review System Health' })).toHaveAttribute(
      'href',
      '/diagnostics/health'
    );
    expect(within(failure).getByRole('button', { name: 'Retry proposals' })).toBeEnabled();
  });

  it('closes the bulk confirmation with Escape', async () => {
    await renderAs(<ActionCenterPage />, ME('analyst'), routes());
    await screen.findByRole('button', { name: 'Open CASE-1' });
    await userEvent.click(screen.getByLabelText('Select CASE-1'));
    const openConfirmation = screen.getByRole('button', { name: 'Investigate' });
    await userEvent.click(openConfirmation);
    expect(screen.getByRole('dialog', { name: 'Investigate' })).toBeInTheDocument();

    await userEvent.keyboard('{Escape}');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(openConfirmation).toHaveFocus();
  });

  it('keeps bulk-confirmation keyboard focus inside the dialog', async () => {
    await renderAs(<ActionCenterPage />, ME('analyst'), routes());
    await screen.findByRole('button', { name: 'Open CASE-1' });
    await userEvent.click(screen.getByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Investigate' }));

    const dialog = screen.getByRole('dialog', { name: 'Investigate' });
    const cancel = within(dialog).getByRole('button', { name: 'Cancel' });
    const confirm = within(dialog).getByRole('button', { name: 'Confirm' });
    expect(dialog).toHaveAttribute('aria-describedby', 'bulk-confirmation-description');
    expect(cancel).toHaveFocus();

    await userEvent.tab({ shift: true });
    expect(confirm).toHaveFocus();
    await userEvent.tab();
    expect(cancel).toHaveFocus();
  });

  it('opens the highlighted case with Enter and avoids double navigation on a focused control', async () => {
    await renderAs(<ActionCenterPage />, ME('analyst'), routes());
    const openCase = await screen.findByRole('button', { name: 'Open CASE-1' });

    await userEvent.keyboard('j');
    await userEvent.keyboard('{Enter}');
    expect(pushMock).toHaveBeenCalledTimes(1);
    expect(pushMock).toHaveBeenCalledWith('/cases/case-1');

    pushMock.mockClear();
    openCase.focus();
    await userEvent.keyboard('{Enter}');
    expect(pushMock).toHaveBeenCalledTimes(1);
  });

  it('does not send a Sales Auditor to restricted Imports for a stale batch', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/batch/status': {
          freshness: 'stale',
          data_as_of: '2026-10-01T10:00:00Z',
          hours_since_success: 0,
        },
      })
    );
    const warning = (await screen.findByText(/Batch data may be out of date\./)).closest('.alert');
    expect(warning).not.toBeNull();
    expect(warning).toHaveTextContent(
      'Batch data may be out of date. Ask Finance or IT to review this batch.'
    );
    expect(warning?.querySelector('a')).toBeNull();
  });

  it('routes Finance to System Health and administrators to Imports for stale batch recovery', async () => {
    const batchStale = {
      'GET /api/batch/status': {
        freshness: 'stale',
        data_as_of: '2026-10-01T10:00:00Z',
        hours_since_success: 0,
      },
    };

    const financeView = await renderAs(<ActionCenterPage />, ME('finance'), routes(batchStale));
    const financeWarning = (await screen.findByText(/Batch data may be out of date\./)).closest(
      '.alert'
    ) as HTMLElement;
    expect(
      within(financeWarning!).getByRole('link', { name: 'Open System Health' })
    ).toHaveAttribute('href', '/diagnostics/health');
    financeView.unmount();

    await renderAs(<ActionCenterPage />, ME('admin'), routes(batchStale));
    const adminWarning = (await screen.findByText(/Batch data may be out of date\./)).closest(
      '.alert'
    ) as HTMLElement;
    expect(within(adminWarning!).getByRole('link', { name: 'Open Imports' })).toHaveAttribute(
      'href',
      '/imports'
    );
  });

  it('drills into cases from a grouped result', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/groups?stage=open&by=case_type': [
          {
            key: 'Tax mismatch',
            count: 1,
            amount: '10.00',
            exposure: '10.00',
            currency: 'USD',
            stale_amount_cases: 0,
            breached: 0,
            oldest_hours: 1,
          },
        ],
        'GET /api/action-center/facets?stage=open&case_type=Tax+mismatch': {
          status: [],
          priority: [],
          case_type: [{ value: 'Tax mismatch', count: 1 }],
          store: [],
        },
        'GET /api/action-center/cases?stage=open&case_type=Tax+mismatch&sort=sla&dir=asc&page=1&page_size=50':
          {
            items: [
              {
                id: 'case-1',
                case_number: 'CASE-1',
                case_type: 'Tax mismatch',
                store_id: 'S1',
                currency: 'USD',
                amount_needs_review: false,
                business_date: '2026-10-01',
                status: 'Open',
                priority: 'Normal',
                amount: '10.00',
                exposure: '10.00',
                evidence: 50,
                investigation_status: 'In Investigation',
                assigned_to: null,
                sla_due_at: null,
                sla_state: 'none',
                snoozed_until: null,
                age_hours: 1,
              },
            ],
            total: 1,
            pages: 1,
          },
      })
    );
    await userEvent.selectOptions(screen.getByLabelText('Group by'), 'case_type');
    await userEvent.click(await screen.findByRole('row', { name: /Tax mismatch/ }));

    expect(await screen.findByRole('button', { name: 'Open CASE-1' })).toBeInTheDocument();
    expect(
      calls(
        'get',
        '/api/action-center/cases?stage=open&case_type=Tax+mismatch&sort=sla&dir=asc&page=1&page_size=50'
      )
    ).toHaveLength(1);
  });

  it('applies a queue count shortcut and exposes the active table sort', async () => {
    const decisionRows = {
      items: [],
      total: 0,
      pages: 1,
    };
    await renderAs(
      <ActionCenterPage />,
      ME('analyst'),
      routes({
        'GET /api/action-center/facets?stage=decision': {
          status: [],
          priority: [],
          case_type: [],
          store: [],
        },
        'GET /api/action-center/cases?stage=decision&sort=exposure&dir=desc&page=1&page_size=50':
          decisionRows,
        'GET /api/action-center/cases?stage=decision&sort=exposure&dir=asc&page=1&page_size=50':
          decisionRows,
      })
    );
    await userEvent.click(
      screen.getByText('Needs decision', { selector: 'small' }).closest('button')!
    );

    await waitFor(() =>
      expect(
        calls(
          'get',
          '/api/action-center/cases?stage=decision&sort=exposure&dir=desc&page=1&page_size=50'
        )
      ).toHaveLength(1)
    );
    expect(screen.getByRole('columnheader', { name: 'Exposure ↓' })).toHaveAttribute(
      'aria-sort',
      'descending'
    );

    await userEvent.click(screen.getByRole('button', { name: 'Exposure ↓' }));
    await waitFor(() =>
      expect(
        calls(
          'get',
          '/api/action-center/cases?stage=decision&sort=exposure&dir=asc&page=1&page_size=50'
        )
      ).toHaveLength(1)
    );
    expect(screen.getByRole('columnheader', { name: 'Exposure ↑' })).toHaveAttribute(
      'aria-sort',
      'ascending'
    );
  });
});

describe('Action Center: Sales Auditor assignment', () => {
  it('lets a Sales Auditor assign a case to a verified teammate', async () => {
    await renderAs(<ActionCenterPage />, ME('analyst', 'auditor.one'), routes());

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Assign to teammate' }));
    const assignee = screen.getByLabelText('Assign cases to');
    await waitFor(() => expect(assignee).toContainHTML('Alice Auditor'));
    await userEvent.selectOptions(assignee, 'alice@example.test');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(1));
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'assign',
      params: { assignee: 'alice@example.test' },
    });
  });

  it('clears stale search results while loading and assigns to the selected verified auditor', async () => {
    let resolveSearch: ((value: unknown) => void) | undefined;
    await renderAs(
      <ActionCenterPage />,
      ME('analyst', 'manager@example.test'),
      routes({
        'GET /api/action-center/assignees': (config) => {
          if (config?.params?.q === 'mar')
            return new Promise((resolve) => {
              resolveSearch = resolve;
            });
          return {
            items: [{ user_identifier: 'alice@example.test', display_name: 'Alice Auditor' }],
            total: 1,
          };
        },
      })
    );

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Assign to teammate' }));
    const select = screen.getByLabelText('Assign cases to');
    await waitFor(() => expect(select).toContainHTML('Alice Auditor'));

    await userEvent.type(screen.getByLabelText('Search verified Sales Auditors'), 'mar');
    expect(await screen.findByText('Loading verified Sales Auditors…')).toBeInTheDocument();
    expect(select).not.toContainHTML('Alice Auditor');
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled();
    await waitFor(() => expect(resolveSearch).toBeTypeOf('function'));

    await act(async () => {
      resolveSearch?.({
        items: [{ user_identifier: 'marcus@example.test', display_name: 'Marcus Manager' }],
        total: 1,
      });
    });
    await waitFor(() => expect(select).toContainHTML('Marcus Manager'));
    await userEvent.selectOptions(select, 'marcus@example.test');
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    await waitFor(() => expect(calls('post', '/api/action-center/bulk')).toHaveLength(1));
    expect(calls('post', '/api/action-center/bulk')[0][1]).toMatchObject({
      action: 'assign',
      params: { assignee: 'marcus@example.test' },
      ids: ['case-1'],
    });
  });

  it('reassigns an owned case and refreshes the queue with the new owner', async () => {
    let owner = 'alice@example.test';
    let assignmentAttempts = 0;
    const ownedCase = {
      id: 'case-1',
      case_number: 'CASE-1',
      case_type: 'Tax mismatch',
      store_id: 'S1',
      currency: 'USD',
      amount_needs_review: false,
      business_date: '2026-10-01',
      status: 'Open',
      priority: 'Normal',
      amount: '10.00',
      exposure: '10.00',
      evidence: 50,
      investigation_status: 'In Investigation',
      assigned_to: owner,
      sla_due_at: null,
      sla_state: 'none',
      snoozed_until: null,
      age_hours: 1,
    };
    await renderAs(
      <ActionCenterPage />,
      ME('analyst', 'manager@example.test'),
      routes({
        'GET /api/action-center/summary': {
          needs_decision: 0,
          sla_breached: 0,
          at_risk: 0,
          unassigned: 0,
          mine: 0,
          snoozed: 0,
          open_total: 1,
          open_exposure: '10.00',
          amounts_by_currency: [{ currency: 'USD', amount: '10.00' }],
          currency: 'USD',
          stale_amount_cases: 0,
          stores_affected: 1,
          closed: 0,
          straight_through_rate: null,
          by_day: [],
        },
        'GET /api/action-center/cases?stage=open&sort=sla&dir=asc&page=1&page_size=50': () => ({
          items: [{ ...ownedCase, assigned_to: owner }],
          total: 1,
          pages: 1,
        }),
        'GET /api/action-center/assignees': {
          items: [
            { user_identifier: 'alice@example.test', display_name: 'Alice Auditor' },
            { user_identifier: 'bob@example.test', display_name: 'Bob Auditor' },
          ],
          total: 2,
        },
        'POST /api/action-center/bulk': (config) => {
          if (assignmentAttempts++ === 0)
            return apiFailure('Case assignment service is temporarily unavailable.', 503);
          const body = config?.data as {
            action: string;
            ids: string[];
            params: { assignee: string };
          };
          owner = body.params.assignee;
          return assignmentResult;
        },
      })
    );

    await screen.findByText('alice@example.test');
    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Assign to teammate' }));
    const select = await screen.findByLabelText('Assign cases to');
    await waitFor(() => expect(select).toContainHTML('Bob Auditor'));
    await userEvent.selectOptions(select, 'bob@example.test');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(
      await screen.findByText('Case assignment service is temporarily unavailable.')
    ).toBeInTheDocument();
    expect(screen.getByText('alice@example.test')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Assign to teammate' })).toBeEnabled();

    await userEvent.click(screen.getByRole('button', { name: 'Assign to teammate' }));
    const retryAssignee = await screen.findByLabelText('Assign cases to');
    await waitFor(() => expect(retryAssignee).toContainHTML('Bob Auditor'));
    await userEvent.selectOptions(retryAssignee, 'bob@example.test');
    await userEvent.click(screen.getByRole('button', { name: 'Confirm' }));

    expect(await screen.findByText('bob@example.test')).toBeInTheDocument();
    expect(screen.queryByText('alice@example.test')).not.toBeInTheDocument();
    expect(calls('post', '/api/action-center/bulk').at(-1)?.[1]).toMatchObject({
      action: 'assign',
      ids: ['case-1'],
      params: { assignee: 'bob@example.test' },
    });
    expect(calls('post', '/api/action-center/bulk')).toHaveLength(2);
  });

  it('shows lookup failure and removes the previous teammate from the choices', async () => {
    await renderAs(
      <ActionCenterPage />,
      ME('analyst', 'manager@example.test'),
      routes({
        'GET /api/action-center/assignees': (config) => {
          if (config?.params?.q === 'fail') throw apiFailure('Lookup unavailable', 503);
          return {
            items: [{ user_identifier: 'alice@example.test', display_name: 'Alice Auditor' }],
            total: 1,
          };
        },
      })
    );

    await userEvent.click(await screen.findByLabelText('Select CASE-1'));
    await userEvent.click(screen.getByRole('button', { name: 'Assign to teammate' }));
    const select = screen.getByLabelText('Assign cases to');
    await waitFor(() => expect(select).toContainHTML('Alice Auditor'));
    await userEvent.type(screen.getByLabelText('Search verified Sales Auditors'), 'fail');

    expect(await screen.findByText('Could not load verified Sales Auditors.')).toBeInTheDocument();
    expect(select).not.toContainHTML('Alice Auditor');
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled();
  });
});
