import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';

const nav = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ ...nav, back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/transactions',
  useSearchParams: () => new URLSearchParams(),
}));
import TransactionsPage from '@/app/transactions/page';
import { apiFailure, calls, mockApi } from '@/test/utils';
import type { Routes } from '@/test/utils';

const row = (id: string, store: string) => ({
  id,
  business_date: '2026-10-01',
  event_timestamp: '2026-10-01T10:00:00Z',
  store_id: store,
  register_id: 'R1',
  source_system: 'POS',
  source_record_id: `src-${id}`,
  transaction_type: 'Sale',
  tender_type: 'Card',
  payment_reference: null,
  amount: '25.00',
  currency: 'USD',
  reconciliation_status: 'Matched',
  open_case_count: 0,
  item_count: 3,
  detail_status: 'Balanced',
  original_reference: null,
});
const routes = (extra: Routes = {}): Routes => ({
  'GET /api/transactions/facets': {
    stores: [],
    sources: [],
    types: [],
    tenders: [],
    statuses: [],
    detail_statuses: [],
    date_min: null,
    date_max: null,
  },
  'GET /api/transactions': {
    items: [{ ...row('t1', 'S1'), payment_reference: 'ORDER-101' }, row('t2', 'S2')],
    total: 1_250_000,
    page: 1,
    pages: 25_000,
    by_status: {},
    net_amount: '0',
  },
  ...extra,
});

describe('Transactions page: opening a row', () => {
  it('keeps the no-data state focused on recovery instead of repeating zero counts', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [],
          total: 0,
          page: 1,
          pages: 0,
          by_status: {},
          net_amount: '0',
        },
      })
    );
    render(<TransactionsPage />);

    expect(await screen.findByText('No transactions loaded', { exact: true })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Go to Imports' })).toHaveAttribute('href', '/imports');
    expect(screen.queryByText('0 total')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /All transactions/ })).not.toBeInTheDocument();
  });

  it('goes to the transaction page when a row is clicked, without expanding it in place', async () => {
    nav.push.mockClear();
    mockApi(routes());
    render(<TransactionsPage />);
    const first = (await screen.findAllByText('S1'))[0].closest('tr') as HTMLElement;

    await userEvent.click(first);
    expect(nav.push).toHaveBeenCalledWith('/transactions/t1');
    expect(first).not.toHaveAttribute('aria-expanded');
    expect(calls('get', '/api/transactions/t1/brief')).toHaveLength(0);
  });

  it('shows the POS transaction number beside the register when the source sent one', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [{ ...row('t1', 'S1'), transaction_number: '134' }],
          total: 1,
          page: 1,
          pages: 1,
          by_status: {},
          net_amount: '0',
        },
      })
    );
    render(<TransactionsPage />);
    const link = await screen.findByRole('link', { name: 't1' });
    const tableRow = link.closest('tr') as HTMLElement;
    expect(within(tableRow).getByText('Register R1 · No. 134 · Cashier —')).toBeInTheDocument();
  });

  it('shows the transaction ID in the list and links it to the transaction', async () => {
    mockApi(routes());
    render(<TransactionsPage />);
    expect(
      screen.queryByText('Find a transaction, review its details, and investigate related cases.')
    ).not.toBeInTheDocument();
    const link = await screen.findByRole('link', { name: 't1' });
    expect(link).toHaveAttribute('href', '/transactions/t1');
    expect(screen.getByRole('columnheader', { name: 'Transaction ID' })).toBeInTheDocument();
    expect(screen.queryByText('1,250,000 total')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /download.*transactions/i })
    ).not.toBeInTheDocument();
    const row = link.closest('tr') as HTMLElement;
    expect(screen.getByRole('columnheader', { name: 'Store context' })).toBeVisible();
    expect(within(row).getByText('Register R1 · Cashier —')).toBeInTheDocument();
    expect(
      within(row).getByRole('link', { name: 'Open Store Day S1 on 2026-10-01' })
    ).toHaveAttribute('href', '/store-days/S1/2026-10-01');
    expect(within(row).getByText('POS')).toBeInTheDocument();
    expect(within(row).getByText('Payment ref ORDER-101')).toBeVisible();
    const sourceRow = (await screen.findByRole('link', { name: 't2' })).closest(
      'tr'
    ) as HTMLElement;
    expect(within(sourceRow).getByText('Source record src-t2')).toBeVisible();
    expect(screen.getByRole('columnheader', { name: 'Type / source' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Reference' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Salesperson' })).not.toBeInTheDocument();
  });

  it('shows every recorded tender type for split-tender transactions', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [{ ...row('split-1', 'S1'), tender_types: ['Card', 'Cash'] }],
          total: 1,
          page: 1,
          pages: 1,
          by_status: { Matched: 1 },
          net_amount: '25.00',
        },
      })
    );
    render(<TransactionsPage />);

    const transaction = await screen.findByRole('link', { name: 'split-1' });
    const transactionRow = transaction.closest('tr') as HTMLElement;
    expect(within(transactionRow).getByText('Card + Cash')).toBeVisible();
    expect(within(transactionRow).queryByText('Card', { exact: true })).not.toBeInTheDocument();
  });

  it('shows each transaction currency in the amount cell for a mixed-currency queue', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [row('usd-1', 'S1'), { ...row('cad-1', 'S2'), currency: 'CAD' }],
          total: 2,
          page: 1,
          pages: 1,
          by_status: { Matched: 2 },
          net_amount: '0',
        },
      })
    );
    render(<TransactionsPage />);

    const cadRow = (await screen.findByRole('link', { name: 'cad-1' })).closest(
      'tr'
    ) as HTMLElement;
    const amountCell = within(cadRow).getByText('CAD').closest('td') as HTMLElement;
    expect(amountCell).toHaveTextContent('CAD');
    expect(amountCell).toHaveTextContent('$25.00');
    expect(screen.getByLabelText('Currency')).toHaveValue('');
    expect(screen.getByLabelText('Currency')).toHaveAttribute('placeholder', 'ISO code');
    expect(screen.getByText('Select currency to show net')).toBeVisible();
  });

  it('offers and applies a tender filter for a secondary split-tender type', async () => {
    mockApi(
      routes({
        'GET /api/transactions/facets': {
          stores: [],
          sources: [],
          types: [],
          tenders: ['Card', 'Cash'],
          statuses: [],
          detail_statuses: [],
          date_min: null,
          date_max: null,
        },
        'GET /api/transactions': {
          items: [{ ...row('split-1', 'S1'), tender_types: ['Card', 'Cash'] }],
          total: 1,
          page: 1,
          pages: 1,
          by_status: { Matched: 1 },
          net_amount: '25.00',
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findByRole('link', { name: 'split-1' });
    await userEvent.click(screen.getByRole('button', { name: 'More filters' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Tender' }), 'Cash');

    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        tender_type: 'Cash',
      })
    );
  });

  it('opens the Store Day link without also triggering transaction row navigation', async () => {
    mockApi(routes());
    render(<TransactionsPage />);

    const row = (await screen.findByRole('link', { name: 't1' })).closest('tr') as HTMLElement;
    await userEvent.click(
      within(row).getByRole('link', { name: 'Open Store Day S1 on 2026-10-01' })
    );

    expect(nav.push).not.toHaveBeenCalled();
  });

  it('keeps long transaction IDs complete and grouped at their hyphens', async () => {
    const transactionId = 'DEMO-TX-2067844A9D1CF805-01';
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [row(transactionId, 'DEMO-2067844A9D1CF805')],
          total: 1,
          page: 1,
          pages: 1,
          by_status: { Matched: 1 },
          net_amount: '25.00',
        },
      })
    );
    render(<TransactionsPage />);

    const link = await screen.findByRole('link', { name: transactionId });
    expect(link).toHaveTextContent(transactionId);
    expect(link).toHaveAttribute('href', `/transactions/${transactionId}`);
    expect(link).toHaveClass('transaction-list-id');
  });

  it('uses generic product wording while keeping transaction identifiers explicit', async () => {
    mockApi(routes());
    render(<TransactionsPage />);
    await screen.findByRole('link', { name: 't1' });

    expect(screen.getByRole('searchbox', { name: 'Search transactions' })).toHaveAttribute(
      'placeholder',
      'ID, cashier, vendor, invoice, or payment ref'
    );
    await userEvent.click(screen.getByRole('button', { name: /More filters/ }));
    const productCode = screen.getByRole('textbox', { name: 'Product code' });
    expect(productCode).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Product type' })).toBeInTheDocument();
    await userEvent.type(productCode, 'SKU-1');
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        item_code: 'SKU-1',
      })
    );
  });

  it('still shows one page of a million-row result, with the real total', async () => {
    mockApi(routes());
    render(<TransactionsPage />);
    await screen.findAllByText('Sale');
    expect(screen.getByText(/1–50 of 1,250,000/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /All transactions/ })).toHaveTextContent('1,250,000');
    expect(within(document.body).getAllByRole('row').length).toBeLessThanOrEqual(3);
  });
});

describe('Transaction status summaries', () => {
  it('explains that an exception may come from an audit finding or source mismatch', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [{ ...row('t-reconciliation-error', 'S1'), reconciliation_status: 'Exception' }],
          total: 1,
          page: 1,
          pages: 1,
          by_status: { Exception: 1 },
          net_amount: '25.00',
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findByRole('link', { name: 't-reconciliation-error' });

    const exceptionTile = screen.getByRole('button', { name: /Exception/ });
    expect(
      within(exceptionTile).getByText('Audit finding or source mismatch needs review')
    ).toBeVisible();
    expect(within(exceptionTile).queryByText('Raised as cases')).not.toBeInTheDocument();
  });

  it('shows unresolved audit cases separately from transaction status', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [
            { ...row('t-with-case', 'S1'), reconciliation_status: 'Matched', open_case_count: 2 },
            { ...row('t-clear', 'S1'), reconciliation_status: 'Exception', open_case_count: 0 },
          ],
          total: 2,
          page: 1,
          pages: 1,
          by_status: { Matched: 1, Exception: 1 },
          net_amount: '50.00',
        },
      })
    );
    render(<TransactionsPage />);

    const matchedRow = (await screen.findByRole('link', { name: 't-with-case' })).closest(
      'tr'
    ) as HTMLElement;
    expect(screen.getByRole('columnheader', { name: 'Transaction status' })).toBeVisible();
    expect(screen.getByRole('columnheader', { name: 'Audit cases' })).toBeVisible();
    expect(within(matchedRow).getByText('Matched')).toBeVisible();
    const caseLink = within(matchedRow).getByRole('link', { name: '2 open audit cases' });
    expect(caseLink).toHaveAttribute('href', '/transactions/t-with-case#transaction-related');
    expect(within(matchedRow).getByText('2 open')).toBeVisible();

    const exceptionRow = screen.getByRole('link', { name: 't-clear' }).closest('tr') as HTMLElement;
    expect(within(exceptionRow).getByText('Exception')).toBeVisible();
    expect(within(exceptionRow).getByText('None')).toBeVisible();
    expect(within(exceptionRow).queryByText(/open audit case/)).not.toBeInTheDocument();
  });

  it('explains timing states and keeps their source status for filtering', async () => {
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [
            { ...row('t-late', 'S1'), reconciliation_status: 'SettledNextCycle' },
            { ...row('t-delayed', 'S1'), reconciliation_status: 'Delayed' },
          ],
          total: 2,
          page: 1,
          pages: 1,
          by_status: { SettledNextCycle: 1, Delayed: 1 },
          net_amount: '0',
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findByRole('link', { name: 't-late' });

    const nextCycle = screen.getByRole('button', { name: /Settled next cycle/ });
    expect(within(nextCycle).getByText('Expected in next settlement cycle')).toBeVisible();
    const delayed = screen.getByRole('button', { name: /Delayed/ });
    expect(within(delayed).getByText('Source reports a delay')).toBeVisible();

    await userEvent.click(nextCycle);
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        status: 'SettledNextCycle',
      })
    );
  });
});

describe('Transaction filters', () => {
  it('shows net sales only for a selected currency and clears it with the filter', async () => {
    window.history.replaceState(null, '', '/transactions');
    mockApi(
      routes({
        'GET /api/transactions': (config) => {
          const params = config?.params as Record<string, string | number> | undefined;
          return {
            items: [row('t1', 'S1')],
            total: 1,
            page: 1,
            pages: 1,
            by_status: { Matched: 1 },
            net_amount: params?.currency === 'USD' ? '25.00' : '1500.00',
          };
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findByRole('link', { name: 't1' });
    expect(screen.getByText('Select currency to show net')).toBeInTheDocument();
    const currency = screen.getByRole('textbox', { name: 'Currency' });
    expect(currency).toBeVisible();

    await userEvent.type(currency, 'USD');
    expect(await screen.findByText('Net $25.00')).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get('currency')).toBe('USD');
    expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
      currency: 'USD',
    });

    await userEvent.clear(currency);
    expect(await screen.findByText('Select currency to show net')).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).has('currency')).toBe(false);
    window.history.replaceState(null, '', '/transactions');
  });

  it('sorts and pages matching transactions on the server', async () => {
    window.history.replaceState(null, '', '/transactions');
    mockApi(
      routes({
        'GET /api/me/saved-views/transactions': { views: [] },
        'GET /api/transactions': (config) => {
          const params = config?.params as Record<string, string | number> | undefined;
          return {
            items: [row('t1', 'S1')],
            total: 80,
            page: Number(params?.page ?? 1),
            pages: Math.ceil(80 / Number(params?.page_size ?? 50)),
            by_status: {},
            net_amount: '25.00',
          };
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findAllByText('Sale');

    await userEvent.click(screen.getByRole('button', { name: 'Amount' }));
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        sort: 'amount',
        dir: 'desc',
        page: 1,
      })
    );
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Rows per page' }), '25');
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        sort: 'amount',
        dir: 'desc',
        page: 1,
        page_size: 25,
      })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        sort: 'amount',
        page: 2,
        page_size: 25,
      })
    );
    await userEvent.click(screen.getByRole('button', { name: 'Previous' }));
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({ page: 1 })
    );
    window.history.replaceState(null, '', '/transactions');
  });

  it('retries a failed transaction search with the active filters intact', async () => {
    window.history.replaceState(null, '', '/transactions?store_id=S1&status=Exception');
    let attempts = 0;
    mockApi(
      routes({
        'GET /api/me/saved-views/transactions': { views: [] },
        'GET /api/transactions': () =>
          attempts++ === 0
            ? apiFailure('temporary outage', 503)
            : {
                items: [{ ...row('t-recovered', 'S1'), reconciliation_status: 'Exception' }],
                total: 1,
                page: 1,
                pages: 1,
                by_status: { Exception: 1 },
                net_amount: '25.00',
              },
      })
    );
    render(<TransactionsPage />);

    expect(await screen.findByText('Could not load transactions.')).toBeInTheDocument();
    expect(screen.queryByRole('status', { name: 'Loading transactions' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('S1')).toBeInTheDocument();
    expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
      store_id: 'S1',
      status: 'Exception',
    });
    window.history.replaceState(null, '', '/transactions');
  });

  it('opens advanced filters when applying a saved view that uses them', async () => {
    window.history.replaceState(null, '', '/transactions');
    mockApi(
      routes({
        'GET /api/me/saved-views/transactions': {
          views: [
            {
              name: 'Exceptions by cashier',
              f: { status: 'Exception', cashier_id: 'C7' },
              sort: { sort: 'amount', dir: 'desc' },
              pageSize: 25,
            },
          ],
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findAllByText('Sale');
    await userEvent.click(screen.getByRole('button', { name: /Saved views/ }));
    await userEvent.click(screen.getByRole('menuitem', { name: 'Exceptions by cashier' }));

    expect(screen.getByRole('textbox', { name: 'Cashier ID' })).toHaveValue('C7');
    expect(screen.getByRole('button', { name: 'Fewer filters (1 active)' })).toHaveAttribute(
      'aria-expanded',
      'true'
    );
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        status: 'Exception',
        cashier_id: 'C7',
        sort: 'amount',
        dir: 'desc',
        page_size: 25,
      })
    );
    window.history.replaceState(null, '', '/transactions');
  });

  it('replaces old rows with a loading state while a new filter is being applied', async () => {
    let requestCount = 0;
    let finish!: (value: unknown) => void;
    const result = {
      items: [row('t1', 'S1'), row('t2', 'S2')],
      total: 2,
      page: 1,
      pages: 1,
      by_status: { Matched: 2 },
      net_amount: '50.00',
    };
    mockApi(
      routes({
        'GET /api/transactions': () =>
          requestCount++ === 0
            ? result
            : new Promise((resolve) => {
                finish = resolve;
              }),
      })
    );
    render(<TransactionsPage />);
    expect(await screen.findByText('S1')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: /Matched/ }));
    expect(await screen.findByRole('status', { name: 'Loading transactions' })).toBeInTheDocument();
    expect(screen.queryByText('S1')).not.toBeInTheDocument();

    finish({
      items: [row('t3', 'S3')],
      total: 1,
      page: 1,
      pages: 1,
      by_status: { Matched: 1 },
      net_amount: '25.00',
    });
    expect(await screen.findByText('S3')).toBeInTheDocument();
  });

  it('restores reconciliation status from a summary drill-through URL', async () => {
    window.history.replaceState(
      null,
      '',
      '/transactions?item_code=SKU-1&store_id=S1&currency=USD&status=Unmatched'
    );
    const unmatched = { ...row('t-unmatched', 'S1'), reconciliation_status: 'Unmatched' };
    mockApi(
      routes({
        'GET /api/transactions': {
          items: [unmatched],
          total: 1,
          page: 1,
          pages: 1,
          by_status: { Unmatched: 1 },
          net_amount: '25.00',
        },
      })
    );
    render(<TransactionsPage />);

    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        item_code: 'SKU-1',
        store_id: 'S1',
        currency: 'USD',
        status: 'Unmatched',
      })
    );
    expect(window.location.search).toContain('status=Unmatched');
    expect(screen.getByRole('button', { name: /Unmatched/ })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(await screen.findByRole('link', { name: 't-unmatched' })).toHaveAttribute(
      'href',
      '/transactions/t-unmatched'
    );
    window.history.replaceState(null, '', '/transactions');
  });

  it('reveals specialist filters and keeps their active count visible when collapsed', async () => {
    window.history.replaceState(null, '', '/transactions');
    mockApi(routes());
    render(<TransactionsPage />);
    await screen.findAllByText('Sale');
    expect(screen.queryByRole('textbox', { name: 'Register ID' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'More filters' }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Register ID' }), 'R1');
    await userEvent.click(screen.getByRole('button', { name: 'Fewer filters (1 active)' }));
    expect(screen.getByRole('button', { name: 'More filters (1 active)' })).toHaveAttribute(
      'aria-expanded',
      'false'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(screen.getByRole('button', { name: 'More filters' })).toBeInTheDocument();
    window.history.replaceState(null, '', '/transactions');
  });

  it('reveals specialist filters supplied in a shared URL', async () => {
    window.history.replaceState(null, '', '/transactions?register_id=R1');
    mockApi(routes());
    render(<TransactionsPage />);
    expect(await screen.findByRole('textbox', { name: 'Register ID' })).toHaveValue('R1');
    expect(screen.getByRole('button', { name: 'Fewer filters (1 active)' })).toHaveAttribute(
      'aria-expanded',
      'true'
    );
    window.history.replaceState(null, '', '/transactions');
  });

  it('filters open audit cases independently from reconciliation status', async () => {
    window.history.replaceState(null, '', '/transactions');
    const withCase = { ...row('t-audit-case', 'S1'), open_case_count: 1 };
    const withoutCase = row('t-no-audit-case', 'S1');
    mockApi(
      routes({
        'GET /api/transactions': (config) => {
          const params = config?.params as Record<string, string | number> | undefined;
          const items =
            params?.audit_case === 'open'
              ? [withCase]
              : params?.audit_case === 'none'
                ? [withoutCase]
                : [withCase, withoutCase];
          return {
            items,
            total: items.length,
            page: 1,
            pages: 1,
            by_status: { Matched: items.length },
            net_amount: '25.00',
          };
        },
      })
    );
    render(<TransactionsPage />);
    await screen.findByRole('link', { name: 't-no-audit-case' });
    await userEvent.click(screen.getByRole('button', { name: 'More filters' }));
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Audit cases' }), 'open');

    expect(await screen.findByRole('link', { name: 't-audit-case' })).toBeInTheDocument();
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        audit_case: 'open',
      })
    );
    expect(screen.queryByRole('link', { name: 't-no-audit-case' })).not.toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get('audit_case')).toBe('open');
    await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Audit cases' }), 'none');
    expect(await screen.findByRole('link', { name: 't-no-audit-case' })).toBeInTheDocument();
    await waitFor(() =>
      expect(calls('get', '/api/transactions').at(-1)?.[1]?.params).toMatchObject({
        audit_case: 'none',
      })
    );
    expect(screen.queryByRole('link', { name: 't-audit-case' })).not.toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).get('audit_case')).toBe('none');
    await userEvent.click(screen.getByRole('button', { name: 'Clear filters' }));
    expect(await screen.findByRole('link', { name: 't-no-audit-case' })).toBeInTheDocument();
    expect(new URLSearchParams(window.location.search).has('audit_case')).toBe(false);
    window.history.replaceState(null, '', '/transactions');
  });
});
