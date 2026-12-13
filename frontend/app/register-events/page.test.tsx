import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import RegisterEventsPage from '@/app/register-events/page';
import { notifyDataChanged } from '@/lib/sync';
import { apiFailure, calls, ME, mockApi, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const event = (id: string, type: string, over: object = {}) => ({
  id,
  business_date: '2026-10-01',
  event_time: '2026-10-01T09:05:00Z',
  store_id: 'S1',
  register_id: 'R3',
  cashier_id: 'amy',
  event_type: type,
  sub_type: null,
  transaction_number: '7',
  original_transaction_number: null,
  reason_code: null,
  amount: null,
  currency: 'USD',
  audit_code: null,
  ...over,
});
const context = (id: string) => ({
  event_id: id,
  store_id: 'S1',
  register_id: 'R3',
  business_date: '2026-10-01',
  earlier_not_shown: false,
  later_not_shown: true,
  events: [
    {
      id: 'before',
      event_time: '2026-10-01T09:00:00Z',
      event_type: 'open',
      sub_type: null,
      transaction_number: '1',
      amount: null,
      currency: 'USD',
      audit_code: null,
      cashier_id: 'amy',
    },
    {
      id,
      event_time: '2026-10-01T09:05:00Z',
      event_type: 'void',
      sub_type: null,
      transaction_number: '7',
      amount: null,
      currency: 'USD',
      audit_code: 'VOID_NO_ORIG',
      cashier_id: 'amy',
    },
  ],
});
/** The table row with this event type, ignoring the summary tiles above the table. */
const rowOf = async (type: string) => {
  await screen.findAllByRole('table');
  const [table] = screen.getAllByRole('table');
  return within(table).getByText(type).closest('tr') as HTMLElement;
};

const routes = (extra: Routes = {}): Routes => ({
  'GET /api/register-events/facets': { stores: [], types: [], date_min: null, date_max: null },
  'GET /api/register-events': {
    items: [
      event('e1', 'void', { audit_code: 'VOID_NO_ORIG' }),
      event('e2', 'no_sale', { transaction_number: '52', audit_code: 'NOSALE_EXCESS' }),
    ],
    total: 480_000,
    page: 1,
    pages: 9_600,
    by_type: { void: 1, no_sale: 1 },
    flagged: 1,
  },
  'GET /api/register-events/e1/context': context('e1'),
  'GET /api/register-events/e2/context': {
    event_id: 'e2',
    store_id: 'S1',
    register_id: 'R3',
    business_date: '2026-10-01',
    earlier_not_shown: false,
    later_not_shown: false,
    events: [
      {
        id: 'open',
        event_time: '2026-10-01T09:00:00Z',
        event_type: 'open',
        sub_type: null,
        transaction_number: '1',
        amount: null,
        currency: 'USD',
        audit_code: null,
        cashier_id: 'amy',
      },
      {
        id: 'e2',
        event_time: '2026-10-01T09:05:00Z',
        event_type: 'no_sale',
        sub_type: null,
        transaction_number: '52',
        amount: '0.00',
        currency: 'USD',
        audit_code: 'NOSALE_EXCESS',
        cashier_id: 'amy',
      },
      {
        id: 'close',
        event_time: '2026-10-01T09:10:00Z',
        event_type: 'close',
        sub_type: null,
        transaction_number: '53',
        amount: null,
        currency: 'USD',
        audit_code: null,
        cashier_id: 'amy',
      },
    ],
  },
  ...extra,
});

describe('Register Events page: opening a row in place', () => {
  it('links an unfiltered empty state to the Imports recovery flow', async () => {
    const user = userEvent.setup();
    mockApi(
      routes({
        'GET /api/register-events': {
          items: [],
          total: 0,
          page: 1,
          pages: 1,
          by_type: {},
          flagged: 0,
        },
      })
    );
    render(<RegisterEventsPage />);

    expect(await screen.findByText('No register events match')).toBeInTheDocument();
    expect(
      screen.getByText(/Register events appear after a POS log is ingested through Imports/)
    ).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Imports' })).toHaveAttribute('href', '/imports');
    expect(screen.queryByRole('button', { name: 'Clear filters' })).not.toBeInTheDocument();
    expect(screen.queryByText('0 total')).not.toBeInTheDocument();

    await user.selectOptions(screen.getByRole('combobox', { name: 'Audit result' }), '1');
    expect(await screen.findByText('Try clearing a filter.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Clear filters' })).toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Open Imports' })).not.toBeInTheDocument();
  });

  it('keeps all event filters in one labelled group', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    await screen.findAllByText('Void');
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();

    const filters = screen.getByRole('region', { name: 'Register event filters' });
    expect(
      within(filters).getByRole('searchbox', { name: 'Search register events' })
    ).toBeInTheDocument();
    expect(within(filters).getByLabelText('From business date')).toBeInTheDocument();
    expect(within(filters).getByLabelText('To business date')).toBeInTheDocument();
  });

  it('keeps deep-linked Store and event filters visible when there are no matching events', async () => {
    window.history.replaceState(
      null,
      '',
      '/register-events?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&register_id=R3&event_type=day_close'
    );
    mockApi(
      routes({
        'GET /api/register-events/facets': {
          stores: [],
          types: [],
          date_min: null,
          date_max: null,
        },
        'GET /api/register-events': {
          items: [],
          total: 0,
          page: 1,
          pages: 1,
          by_type: {},
          flagged: 0,
        },
      })
    );
    render(<RegisterEventsPage />);

    expect(await screen.findByText('No register events match')).toBeVisible();
    expect(screen.getByRole('combobox', { name: 'Store' })).toHaveValue('S1');
    expect(screen.getByLabelText('Register ID')).toHaveValue('R3');
    expect(screen.getByLabelText('From business date')).toHaveValue('2026-10-01');
    expect(screen.getByLabelText('To business date')).toHaveValue('2026-10-01');
    expect(screen.getByRole('button', { name: /Day close/ })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(screen.getByRole('button', { name: /All events/ })).toHaveAttribute(
      'aria-pressed',
      'false'
    );
    await waitFor(() =>
      expect(calls('get', '/api/register-events').at(-1)?.[1]?.params).toMatchObject({
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-01',
        register_id: 'R3',
        event_type: 'day_close',
      })
    );
  });

  it('combines the flagged-only and event-type filters, then clears them together', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    await screen.findAllByText('Void');

    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Audit result' }), '1');
    await userEvent.click(screen.getByRole('button', { name: /Void/ }));
    await waitFor(() =>
      expect(calls('get', '/api/register-events').at(-1)?.[1]?.params).toMatchObject({
        flagged: true,
        event_type: 'void',
      })
    );

    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    await waitFor(() => {
      const params = calls('get', '/api/register-events').at(-1)?.[1]?.params;
      expect(params).not.toHaveProperty('flagged');
      expect(params).not.toHaveProperty('event_type');
    });
  });

  it('loads nothing about surrounding events until a row is opened', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    await screen.findAllByText('Void');
    expect(calls('get', '/api/register-events/e1/context')).toHaveLength(0);
  });

  it('opens a row to show what happened on that register just before and after', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    const row = await rowOf('Void');

    await userEvent.click(row);
    expect(await screen.findByText('S1 · R3 · 2026-10-01')).toBeInTheDocument();
    const timeline = screen.getAllByRole('listitem');
    expect(within(timeline[0]).getByText('Open')).toBeInTheDocument();
    expect(within(timeline[1]).getByText(/▶ Void/)).toBeInTheDocument();
    expect(screen.getByText('Later events on this register are not shown.')).toBeInTheDocument();
    expect(calls('get', '/api/register-events/e1/context')).toHaveLength(1);
  });

  it('keeps the audit error link working without opening the row', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    const row = await rowOf('Void');
    const link = within(row).getByRole('link');
    expect(link).toHaveAttribute('href', '/audit-errors/VOID_NO_ORIG');
    await userEvent.click(link);
    expect(calls('get', '/api/register-events/e1/context')).toHaveLength(0);
  });

  it('shows a no-sale POS event in register context without treating it as a sale transaction', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    const row = await rowOf('No-sale');
    expect(within(row).getByText('52')).toBeInTheDocument();
    expect(within(row).getByRole('link')).toHaveAttribute('href', '/audit-errors/NOSALE_EXCESS');

    await userEvent.click(row);
    const timeline = await screen.findAllByRole('listitem');
    expect(within(timeline[0]).getByText('Open')).toBeInTheDocument();
    expect(within(timeline[1]).getByText(/▶ No-sale/)).toBeInTheDocument();
    expect(within(timeline[1]).getByText(/POS transaction number 52/)).toBeInTheDocument();
    expect(within(timeline[2]).getByText('Close')).toBeInTheDocument();
  });

  it('closes the open row when clicked again, and opens one at a time', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    const first = await rowOf('Void');
    await userEvent.click(first);
    await screen.findByText('S1 · R3 · 2026-10-01');

    const second = await rowOf('No-sale');
    await userEvent.click(second);
    const timeline = await screen.findAllByRole('listitem');
    expect(within(timeline[1]).getByText(/▶ No-sale/)).toBeInTheDocument();
    expect(within(timeline[2]).getByText('Close')).toBeInTheDocument();
    expect(calls('get', '/api/register-events/e2/context')).toHaveLength(1);
    await userEvent.click(second);
    await waitFor(() => expect(screen.queryAllByRole('listitem')).toHaveLength(0));
  });

  it('shows one page of a very large result with the real total', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    await screen.findAllByText('Void');
    expect(screen.getByText(/1–50 of 480,000/)).toBeInTheDocument();
  });

  it('keeps store, register, cashier, POS reference, and audit result together in the row', async () => {
    mockApi(routes());
    render(<RegisterEventsPage />);
    const row = await rowOf('Void');
    expect(within(row).getByText('S1')).toBeInTheDocument();
    expect(within(row).getByText('R3 · amy')).toBeInTheDocument();
    expect(within(row).getByText('7')).toBeInTheDocument();
    expect(within(row).getByRole('link', { name: 'Void without original' })).toHaveAttribute(
      'href',
      '/audit-errors/VOID_NO_ORIG'
    );
  });

  it('keeps an approved correction visible while refreshing the resolved event in the queue', async () => {
    let approved = false;
    const paidOut = () =>
      event('paid-out-1', 'paid_out', {
        transaction_number: '51',
        amount: '20.00',
        reason_code: approved ? 'PETTY_CASH' : null,
        audit_code: approved ? null : 'PAIDOUT_REASON_REQ',
      });
    const currentContext = () => ({
      event_id: 'paid-out-1',
      store_id: 'S1',
      register_id: 'R3',
      business_date: '2026-10-01',
      earlier_not_shown: false,
      later_not_shown: false,
      events: [
        { ...event('open', 'open'), transaction_number: '0', event_time: '2026-10-01T09:00:00Z' },
        paidOut(),
        { ...event('close', 'close'), transaction_number: '0', event_time: '2026-10-01T09:10:00Z' },
      ],
    });
    await renderAs(
      <RegisterEventsPage />,
      ME('finance', 'finance.checker'),
      routes({
        'GET /api/register-events': () => ({
          items: [paidOut()],
          total: 1,
          page: 1,
          pages: 1,
          by_type: { paid_out: 1 },
          flagged: approved ? 0 : 1,
        }),
        'GET /api/register-events/paid-out-1/context': currentContext,
        'GET /api/register-events/paid-out-1/detail-corrections': () => ({
          items: [
            {
              id: 'adjustment-1',
              proposed_values: {
                before: { reason_code: null },
                after: { reason_code: 'PETTY_CASH' },
              },
              rationale: 'Verified against the register journal.',
              status: approved ? 'Approved' : 'Proposed',
              proposed_by: 'finance.maker',
              reviewed_by: approved ? 'finance.checker' : null,
            },
          ],
        }),
        'POST /api/register-events/detail-corrections/adjustment-1/approve': () => {
          approved = true;
          notifyDataChanged();
          return { status: 'Approved' };
        },
      })
    );

    await userEvent.click(await rowOf('Paid out'));
    const listReadsBeforeApproval = calls('get', '/api/register-events').length;
    await userEvent.click(await screen.findByRole('button', { name: 'Approve' }));

    expect(await screen.findByText('Register-event correction approved.')).toBeInTheDocument();
    expect(await screen.findByText(/Reviewed by finance\.checker/)).toBeInTheDocument();
    await waitFor(() =>
      expect(calls('get', '/api/register-events').length).toBeGreaterThan(listReadsBeforeApproval)
    );
    const refreshedRow = await rowOf('Paid out');
    expect(within(refreshedRow).getByText('PETTY_CASH')).toBeInTheDocument();
    expect(within(refreshedRow).queryByRole('link')).not.toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Register-event corrections' })).toBeVisible();
    expect(screen.getByText('Approved')).toBeVisible();
  });

  it('hides stale rows after a filtered request fails and restores them on retry', async () => {
    let failedSearch = false;
    mockApi(
      routes({
        'GET /api/register-events': (config) => {
          const query = (config?.params as { q?: string } | undefined)?.q;
          if (query === 'fail' && !failedSearch) {
            failedSearch = true;
            return apiFailure('Temporary register-event outage', 503);
          }
          return {
            items: [event('e1', 'void', { audit_code: 'VOID_NO_ORIG' })],
            total: 1,
            page: 1,
            pages: 1,
            by_type: { void: 1 },
            flagged: 1,
          };
        },
      })
    );
    render(<RegisterEventsPage />);
    await rowOf('Void');

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search register events' }), 'fail');
    expect(await screen.findByText('Could not load register events.')).toBeInTheDocument();
    expect(screen.queryByRole('table')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await rowOf('Void')).toBeInTheDocument();
    expect(screen.queryByText('Could not load register events.')).not.toBeInTheDocument();
  });
});
