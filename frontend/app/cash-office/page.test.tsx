import { describe, expect, it, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import CashOfficePage from './page';
import { apiFailure, calls, ME, renderAs, WithHeaders } from '@/test/utils';

const emptyReport = {
  has_more: false,
  page: 1,
  page_size: 50,
  rows: [],
  totals: { declarations: 0, short: '0.00', over: '0.00' },
};

describe('Cash Office role boundaries', () => {
  it('shows currency-qualified control and deposit amounts in history', async () => {
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': new WithHeaders(
        [
          {
            id: 'control-1',
            store_id: 'S1',
            business_date: '2026-10-01',
            currency: 'USD',
            register_id: 'R1',
            tender_type: 'Cash',
            declared_cash: '78',
            paid_out: '0',
            safe_drop: '0',
            expected_amount: '200',
            variance_amount: '122',
            status: 'Over/Short',
          },
        ],
        {}
      ),
      'GET /api/cash-controls/deposits': new WithHeaders(
        [
          {
            id: 'deposit-1',
            store_id: 'S1',
            business_date: '2026-10-01',
            currency: 'USD',
            deposit_reference: 'DEP-1',
            deposited_amount: '75',
            expected_amount: '78',
            variance_amount: '3',
            status: 'Over/Short',
          },
        ],
        {}
      ),
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
    });
    expect(await screen.findByText('$200.00')).toBeInTheDocument();
    expect(screen.getAllByText('$78.00')).toHaveLength(2);
    expect(screen.getByText('$122.00')).toBeInTheDocument();
    expect(screen.getByText('$75.00')).toBeInTheDocument();
    expect(screen.getByText('$3.00')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
    expect(
      within(
        screen
          .getByRole('heading', { name: 'Cash controls' })
          .closest('section.card') as HTMLElement
      ).queryByText(/currency unknown/i)
    ).not.toBeInTheDocument();
    expect(
      within(
        screen
          .getByRole('heading', { name: 'Banked deposits' })
          .closest('section.card') as HTMLElement
      ).queryByText(/currency unknown/i)
    ).not.toBeInTheDocument();
  });
  it('shows an explicit loading state instead of an empty cash controls table', async () => {
    let finish!: (value: unknown) => void;
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
      'GET /api/cash-controls/deposits': new WithHeaders([], {}),
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
    });
    const controlsCard = (await screen.findByRole('heading', { name: 'Cash controls' })).closest(
      'section.card'
    );
    expect(controlsCard).not.toBeNull();
    expect(await within(controlsCard as HTMLElement).findByRole('status')).toHaveTextContent(
      'Loading cash controls'
    );
    expect(within(controlsCard as HTMLElement).queryByRole('table')).not.toBeInTheDocument();

    finish(new WithHeaders([], {}));
    await waitFor(() =>
      expect(within(controlsCard as HTMLElement).queryByRole('status')).not.toBeInTheDocument()
    );
    expect(within(controlsCard as HTMLElement).getByRole('table')).toBeInTheDocument();
  });
  it('shows a readable validation error and allows a retry', async () => {
    const validationError = Object.assign(new Error('invalid'), {
      response: {
        data: { detail: [{ loc: ['body', 'declared_cash'], msg: 'must be non-negative' }] },
      },
    });
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'POST /api/cash-controls': validationError,
    });
    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.clear(screen.getByLabelText('Declared cash'));
    await userEvent.type(screen.getByLabelText('Declared cash'), '-1');
    await userEvent.click(screen.getByRole('button', { name: 'Calculate control' }));
    expect(await screen.findByText(/must be non-negative/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Calculate control' })).toBeEnabled();
  });
  it('retries only the failed cash-history panel and keeps loaded deposits visible', async () => {
    let controlRequests = 0;
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': () => {
        controlRequests += 1;
        return controlRequests === 1
          ? apiFailure('Cash controls are temporarily unavailable.', 503)
          : new WithHeaders(
              [
                {
                  id: 'control-recovered',
                  store_id: 'S1',
                  business_date: '2026-10-01',
                  currency: 'USD',
                  register_id: 'R1',
                  cashier_id: null,
                  tender_type: 'Cash',
                  declared_cash: '90',
                  paid_out: '0',
                  safe_drop: '0',
                  expected_amount: '100',
                  variance_amount: '10',
                  status: 'Over/Short',
                },
              ],
              {}
            );
      },
      'GET /api/cash-controls/deposits': new WithHeaders(
        [
          {
            id: 'deposit-retained',
            store_id: 'S1',
            business_date: '2026-10-01',
            deposit_reference: 'DEP-RETAINED',
            bank_account: null,
            deposited_amount: '90',
            expected_amount: '90',
            variance_amount: '0',
            status: 'Balanced',
          },
        ],
        {}
      ),
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
    });

    const controls = screen.getByRole('heading', { name: 'Cash controls' }).closest('section.card');
    expect(controls).not.toBeNull();
    expect(
      await within(controls as HTMLElement).findByText(/Unable to load cash controls/)
    ).toBeVisible();
    expect(await screen.findByText('DEP-RETAINED')).toBeVisible();
    expect(calls('get', '/api/cash-controls/deposits')).toHaveLength(1);

    await userEvent.click(within(controls as HTMLElement).getByRole('button', { name: 'Retry' }));

    expect(await within(controls as HTMLElement).findByText('$10.00')).toBeVisible();
    expect(
      within(controls as HTMLElement).queryByText(/Unable to load cash controls/)
    ).not.toBeInTheDocument();
    expect(screen.getByText('DEP-RETAINED')).toBeVisible();
    expect(controlRequests).toBe(2);
    expect(calls('get', '/api/cash-controls/deposits')).toHaveLength(1);
  });
  it('restores shared cash-history filters and copies the same scoped link', async () => {
    window.history.replaceState(
      null,
      '',
      '/cash-office?cash_store=S1&cash_start=2026-10-01&cash_end=2026-10-03'
    );
    const originalClipboard = navigator.clipboard;
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });
    try {
      await renderAs(<CashOfficePage />, ME('finance'), {
        'GET /api/stores': ['S1'],
        'GET /api/lookups/registers': [],
        'GET /api/lookups/cashiers': [],
        'GET /api/cash-controls': new WithHeaders([], {}),
        'GET /api/cash-controls/deposits': new WithHeaders([], {}),
        'GET /api/cash-controls/over-short': emptyReport,
        'GET /api/vouchers': [],
        'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      });

      await screen.findByRole('heading', { name: 'Cash controls' });
      const controlsRequest = calls('get', '/api/cash-controls')[0][1] as {
        params?: Record<string, string>;
      };
      const depositsRequest = calls('get', '/api/cash-controls/deposits')[0][1] as {
        params?: Record<string, string>;
      };
      expect(controlsRequest.params).toMatchObject({
        store_id: 'S1',
        start_date: '2026-10-01',
        end_date: '2026-10-03',
      });
      expect(depositsRequest.params).toMatchObject(controlsRequest.params ?? {});

      await userEvent.click(screen.getByRole('button', { name: 'Copy history link' }));
      expect(writeText).toHaveBeenCalledOnce();
      const copiedLink = new URL(String(writeText.mock.calls[0]?.[0]));
      expect(copiedLink.searchParams.get('cash_store')).toBe('S1');
      expect(copiedLink.searchParams.get('cash_start')).toBe('2026-10-01');
      expect(copiedLink.searchParams.get('cash_end')).toBe('2026-10-03');
      expect(copiedLink.searchParams.get('over_short_group')).toBe('store');
      expect(await screen.findByText('Cash history link copied.')).toBeVisible();
    } finally {
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true,
        value: originalClipboard,
      });
      window.history.replaceState(null, '', '/');
    }
  });
  it('locks a bank deposit while it is being recorded', async () => {
    let finish!: (value: unknown) => void;
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'POST /api/cash-controls/deposits': () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    });
    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.type(screen.getByLabelText('Deposit reference'), 'DEP-1');
    await userEvent.click(screen.getByRole('button', { name: 'Record deposit' }));
    expect(screen.getByRole('button', { name: 'Recording…' })).toBeDisabled();
    expect(calls('post', '/api/cash-controls/deposits')).toHaveLength(1);
    finish({ status: 'Balanced', variance_amount: '0' });
    expect(await screen.findByRole('button', { name: 'Record deposit' })).toBeInTheDocument();
  });
  it('locks a cash declaration while it is being recorded', async () => {
    let finish!: (value: unknown) => void;
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'POST /api/cash-controls': () =>
        new Promise((resolve) => {
          finish = resolve;
        }),
    });
    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.click(screen.getByRole('button', { name: 'Calculate control' }));
    expect(screen.getByRole('button', { name: 'Calculating…' })).toBeDisabled();
    expect(calls('post', '/api/cash-controls')).toHaveLength(1);
    finish({ status: 'Balanced', variance_amount: '0' });
    expect(await screen.findByRole('button', { name: 'Calculate control' })).toBeEnabled();
  });
  it('lets an auditor review Over/Short and vouchers without loading finance-only cash history', async () => {
    await renderAs(<CashOfficePage />, ME('viewer', 'auditor.one'), {
      'GET /api/stores': ['S1'],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
    });

    expect(await screen.findByRole('heading', { name: 'Over / short' })).toBeInTheDocument();
    expect(await screen.findByRole('heading', { name: 'Vouchers' })).toBeInTheDocument();
    expect(screen.getByText('Review cash over/short and voucher balances.')).toBeVisible();
    expect(
      screen.queryByText('Declare cash, record deposits, and review variances.')
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Declare cash' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Cash controls' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Banked deposits' })).not.toBeInTheDocument();

    await waitFor(() => {
      expect(calls('get', '/api/cash-controls/over-short')).toHaveLength(1);
      expect(calls('get', '/api/vouchers')).toHaveLength(1);
    });
    expect(calls('get', '/api/cash-controls')).toHaveLength(0);
    expect(calls('get', '/api/cash-controls/deposits')).toHaveLength(0);
  });

  it('records a drawer declaration and bank deposit, then presents both reconciliation outcomes', async () => {
    const routes = {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [{ code: 'R1', name: 'Front register' }],
      'GET /api/lookups/cashiers': [{ code: 'C1', name: 'Cashier One' }],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'GET /api/vouchers/retired': [],
      'POST /api/cash-controls': {
        id: 'control-1',
        status: 'Over/Short',
        variance_amount: '10.00',
      },
      'POST /api/cash-controls/deposits': {
        id: 'deposit-1',
        status: 'Balanced',
        variance_amount: '0.00',
      },
    };
    await renderAs(<CashOfficePage />, ME('finance'), routes);

    expect(
      screen.getByText('Compare POS cash tenders with declared cash + paid-outs + safe drops.')
    ).toBeInTheDocument();
    const store = screen.getAllByRole('combobox', { name: 'Store' })[0];
    await userEvent.click(store);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Register' }), 'R1');
    await userEvent.keyboard('{Enter}');
    await userEvent.type(screen.getByRole('combobox', { name: 'Cashier' }), 'C1');
    await userEvent.keyboard('{Enter}');
    await userEvent.clear(screen.getByLabelText('Declared cash'));
    await userEvent.type(screen.getByLabelText('Declared cash'), '110');
    await userEvent.clear(screen.getByLabelText('Paid-out'));
    await userEvent.type(screen.getByLabelText('Paid-out'), '10');
    await userEvent.clear(screen.getByLabelText('Safe drop'));
    await userEvent.type(screen.getByLabelText('Safe drop'), '20');
    await userEvent.click(screen.getByRole('button', { name: 'Calculate control' }));

    await waitFor(() => expect(calls('post', '/api/cash-controls')).toHaveLength(1));
    expect(calls('post', '/api/cash-controls')[0][1]).toMatchObject({
      store_id: 'S1',
      register_id: 'R1',
      cashier_id: 'C1',
      tender_type: 'Cash',
      declared_cash: '110',
      paid_out: '10',
      safe_drop: '20',
    });
    expect(calls('post', '/api/cash-controls')[0][1]).toMatchObject({
      store_id: 'S1',
      register_id: 'R1',
      cashier_id: 'C1',
      tender_type: 'Cash',
      declared_cash: '110',
      paid_out: '10',
      safe_drop: '20',
    });

    await userEvent.type(screen.getByLabelText('Deposit reference'), 'DEP-1');
    await userEvent.clear(screen.getByLabelText('Deposited amount'));
    await userEvent.type(screen.getByLabelText('Deposited amount'), '120');
    await userEvent.type(screen.getByLabelText('Bank account (optional)'), 'OPERATING');
    await userEvent.click(screen.getByRole('button', { name: 'Record deposit' }));

    await waitFor(() => expect(calls('post', '/api/cash-controls/deposits')).toHaveLength(1));
    expect(await screen.findByText(/Balanced: deposit variance/)).toBeInTheDocument();
    expect(calls('post', '/api/cash-controls/deposits')[0][1]).toMatchObject({
      store_id: 'S1',
      deposit_reference: 'DEP-1',
      deposited_amount: '120',
      bank_account: 'OPERATING',
    });
    await waitFor(() =>
      expect(
        calls('get', '/api/cash-controls').filter(
          (call) => !(call[1] as { params?: { store_id?: string } } | undefined)?.params?.store_id
        )
      ).toHaveLength(3)
    );
  });

  it('shows the store day cash position from the latest count per register', async () => {
    await renderAs(<CashOfficePage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'GET /api/vouchers/retired': [],
      'GET /api/cash-controls/position': {
        currency: 'USD',
        declarations: 1,
        expected_amount: '100.00',
        accounted_amount: '95.00',
        variance_amount: '5.00',
        to_bank_amount: '95.00',
        banked_amount: '60.00',
        left_to_bank_amount: '35.00',
      },
    });
    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    const panel = await screen.findByRole('region', { name: 'Store day cash position' });
    expect(within(panel).getByText('Short by')).toBeInTheDocument();
    expect(within(panel).getByText('$5.00')).toBeInTheDocument();
    expect(within(panel).getByText('$35.00')).toBeInTheDocument();
    expect(within(panel).getByText(/a recount replaces the earlier one/)).toBeInTheDocument();
  });

  it('lets Finance recount a register and shows the latest balanced count without losing history', async () => {
    const routes = {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [{ code: 'R1', name: 'Front register' }],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'GET /api/vouchers/retired': [],
      'POST /api/cash-controls': {
        id: 'first-count',
        status: 'Over/Short',
        variance_amount: '10.00',
        expected_amount: '130.00',
      },
    };
    await renderAs(<CashOfficePage />, ME('finance'), routes);

    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.type(screen.getByRole('combobox', { name: 'Register' }), 'R1');
    await userEvent.keyboard('{Enter}');
    const declaredCash = screen.getByLabelText('Declared cash');
    for (const [amount, outcome] of [
      ['120', /Over\/Short: drawer variance 10 \(currency unknown\)/],
      ['130', /Over\/Short: drawer variance 10 \(currency unknown\)/],
    ] as const) {
      await userEvent.clear(declaredCash);
      await userEvent.type(declaredCash, amount);
      await userEvent.click(screen.getByRole('button', { name: 'Calculate control' }));
      expect(await screen.findByText(outcome)).toBeInTheDocument();
    }
    expect(calls('post', '/api/cash-controls')).toHaveLength(2);
    expect(calls('post', '/api/cash-controls').map(([, body]) => body)).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ register_id: 'R1', declared_cash: '120' }),
        expect.objectContaining({ register_id: 'R1', declared_cash: '130' }),
      ])
    );
  });

  it('records a store-wide declaration and reconciling deposit for multiple registers', async () => {
    const routes = {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'GET /api/vouchers/retired': [],
      'POST /api/cash-controls': {
        id: 'store-count',
        status: 'Balanced',
        variance_amount: '0.00',
      },
      'POST /api/cash-controls/deposits': {
        id: 'store-deposit',
        status: 'Balanced',
        variance_amount: '0.00',
      },
    };
    await renderAs(<CashOfficePage />, ME('finance'), routes);

    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.clear(screen.getByLabelText('Declared cash'));
    await userEvent.type(screen.getByLabelText('Declared cash'), '330');
    await userEvent.click(screen.getByRole('button', { name: 'Calculate control' }));
    expect(await screen.findByText('Balanced: drawer variance 0')).toBeInTheDocument();
    expect(calls('post', '/api/cash-controls')[0][1]).toMatchObject({
      store_id: 'S1',
      register_id: null,
      declared_cash: '330',
    });

    await userEvent.type(screen.getByLabelText('Deposit reference'), 'DEP-STORE');
    await userEvent.clear(screen.getByLabelText('Deposited amount'));
    await userEvent.type(screen.getByLabelText('Deposited amount'), '330');
    await userEvent.click(screen.getByRole('button', { name: 'Record deposit' }));
    expect(await screen.findByText('Balanced: deposit variance 0')).toBeInTheDocument();
    expect(calls('post', '/api/cash-controls/deposits')[0][1]).toMatchObject({
      store_id: 'S1',
      deposit_reference: 'DEP-STORE',
      deposited_amount: '330',
    });
  });

  it('accepts a deposit before a declaration and reports the later reconciliation', async () => {
    const routes = {
      'GET /api/stores': ['S1'],
      'GET /api/lookups/registers': [],
      'GET /api/lookups/cashiers': [],
      'GET /api/cash-controls': [],
      'GET /api/cash-controls/deposits': [],
      'GET /api/cash-controls/over-short': emptyReport,
      'GET /api/vouchers': [],
      'GET /api/vouchers/summary': { outstanding: {}, expired: {} },
      'GET /api/vouchers/retired': [],
      'POST /api/cash-controls/deposits': {
        id: 'deposit-first',
        status: 'Over/Short',
        variance_amount: '-130.00',
      },
      'POST /api/cash-controls': {
        id: 'count-after-deposit',
        status: 'Balanced',
        variance_amount: '0.00',
      },
    };
    await renderAs(<CashOfficePage />, ME('finance'), routes);

    await userEvent.click(screen.getAllByRole('combobox', { name: 'Store' })[0]);
    await userEvent.click(await screen.findByRole('option', { name: 'S1' }));
    await userEvent.type(screen.getByLabelText('Deposit reference'), 'DEP-EARLY');
    await userEvent.clear(screen.getByLabelText('Deposited amount'));
    await userEvent.type(screen.getByLabelText('Deposited amount'), '130');
    await userEvent.click(screen.getByRole('button', { name: 'Record deposit' }));
    expect(
      await screen.findByText(/Over\/Short: deposit variance -130 \(currency unknown\)/)
    ).toBeInTheDocument();

    await userEvent.clear(screen.getByLabelText('Declared cash'));
    await userEvent.type(screen.getByLabelText('Declared cash'), '130');
    await userEvent.click(screen.getByRole('button', { name: 'Calculate control' }));
    expect(await screen.findByText('Balanced: drawer variance 0')).toBeInTheDocument();
    expect(calls('post', '/api/cash-controls/deposits')).toHaveLength(1);
    expect(calls('post', '/api/cash-controls')).toHaveLength(1);
  });
});
