import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { Suspense, useState } from 'react';
import AuditErrorPage from '@/app/audit-errors/[code]/page';
import { ME, apiFailure, calls, renderAs } from '@/test/utils';
import type { Routes } from '@/test/utils';

const navigation = vi.hoisted(() => ({ search: '' }));
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn(), refresh: vi.fn() }),
  usePathname: () => '/audit-errors/UNMATCHED_SALE',
  useSearchParams: () => new URLSearchParams(navigation.search),
}));

const errorType = (code: string, over: object = {}) => ({
  code,
  label: `${code} label`,
  family: 'Transaction Audit',
  description: `${code} means something`,
  form: null,
  tab: null,
  recommended_solution: null,
  known_causes: [],
  resolution: null,
  open_count: 0,
  total_count: 0,
  latest_at: null,
  open_by_currency: [],
  ...over,
});
const caseRow = (n: number) => ({
  id: `c${n}`,
  case_number: `C-${n}`,
  status: 'Open',
  store_id: `S${n}`,
  business_date: '2026-10-01',
  amount: '10.00',
  currency: 'USD',
  priority: 'Normal',
  errors: 1,
});
const OVERVIEW = {
  items: [
    errorType('UNMATCHED_SALE', {
      open_count: 4,
      total_count: 120,
      latest_at: '2026-10-09T10:00:00Z',
    }),
    errorType('TAX_MISMATCH', { open_count: 0, total_count: 3 }),
    errorType('NEVER_RAISED'),
  ],
  open_total: 4,
  open_types: 1,
  window_days: 90,
};
const casesPage = (items: object[], hasMore = false, page = 1) => ({
  items,
  page,
  page_size: 25,
  has_more: hasMore,
});
const CASES = '/api/audit-errors/UNMATCHED_SALE/cases';
const routes = (extra: Routes = {}): Routes => ({
  'GET /api/audit-errors': OVERVIEW,
  [`GET ${CASES}`]: casesPage([caseRow(1), caseRow(2)]),
  ...extra,
});
const caseParams = () => calls('get', CASES).at(-1)?.[1]?.params;
const open = (r: Routes = {}, code = 'UNMATCHED_SALE', me = ME('finance')) => {
  const value = { code };
  const params = Object.assign(Promise.resolve(value), { status: 'fulfilled' as const, value });
  return renderAs(
    <Suspense fallback="loading">
      <AuditErrorPage params={params} />
    </Suspense>,
    me,
    routes(r)
  );
};

beforeEach(() => {
  navigation.search = '';
});

describe('Audit Error page: the error itself', () => {
  it('ignores a delayed response for a previously selected error', async () => {
    let finishFirst!: (value: unknown) => void;
    let call = 0;
    const param = (code: string) => {
      const value = { code };
      return Object.assign(Promise.resolve(value), { status: 'fulfilled', value }) as Promise<{
        code: string;
      }>;
    };
    function SwitchError() {
      const [code, setCode] = useState('UNMATCHED_SALE');
      return (
        <>
          <button onClick={() => setCode('TAX_MISMATCH')}>Change error</button>
          <Suspense fallback="loading">
            <AuditErrorPage params={param(code)} />
          </Suspense>
        </>
      );
    }
    await renderAs(
      <SwitchError />,
      ME('finance'),
      routes({
        'GET /api/audit-errors': () =>
          ++call === 1
            ? new Promise((resolve) => {
                finishFirst = resolve;
              })
            : OVERVIEW,
        'GET /api/audit-errors/TAX_MISMATCH/cases': casesPage([]),
      })
    );
    await waitFor(() => expect(call).toBe(1));
    await userEvent.click(screen.getByRole('button', { name: 'Change error' }));
    expect(await screen.findByRole('heading', { name: 'TAX_MISMATCH label' })).toBeInTheDocument();
    finishFirst(OVERVIEW);
    await waitFor(() =>
      expect(screen.getByRole('heading', { name: 'TAX_MISMATCH label' })).toBeInTheDocument()
    );
    expect(screen.queryByRole('heading', { name: 'UNMATCHED_SALE label' })).not.toBeInTheDocument();
  });
  it('shows what the error means and its counts, on its own page', async () => {
    await open();
    expect(
      await screen.findByRole('heading', { name: 'UNMATCHED_SALE label' })
    ).toBeInTheDocument();
    expect(screen.getByText('UNMATCHED_SALE · Transaction Audit')).toBeInTheDocument();
    expect(screen.getByText('UNMATCHED_SALE means something')).toBeInTheDocument();
    expect(screen.getByText('4 open')).toBeInTheDocument();
    expect(screen.getByText('Raised, 90 days')).toBeInTheDocument();
    expect(calls('get', '/api/audit-errors')[0][1]).toEqual({ params: { days: 90 } });
    expect(screen.getByRole('link', { name: '← All Audit Errors' })).toHaveAttribute(
      'href',
      '/audit-errors'
    );
  });

  it('carries the repeating-pattern Store and register context into the case list', async () => {
    navigation.search = '?store=S1&register=R7';
    await open();

    expect(await screen.findByText(/From the repeating pattern at Store S1, register R7/)).toBeVisible();
    expect(screen.getByLabelText('Filter cases by store')).toHaveValue('S1');
    await waitFor(() => expect(caseParams()).toMatchObject({ store: 'S1' }));
  });

  it('shows evidence-led Product remedies and the audit close gate for Product-not-found', async () => {
    const overview = {
      ...OVERVIEW,
      items: [
        errorType('SKU_NOT_FOUND', {
          label: 'Product not found',
          description:
            'No matching Product was found in the Product table snapshot applied during this audit. This does not establish whether a Product was valid on the business date.',
          form: 'Transaction Detail',
          tab: 'Item',
          recommended_solution: 'Select a Product -> rerun audit -> close',
          known_causes: ['Incorrect Product code', 'Product missing or inactive'],
        }),
      ],
    };
    await open(
      {
        'GET /api/audit-errors': overview,
        'GET /api/audit-errors/SKU_NOT_FOUND/cases': casesPage([]),
      },
      'SKU_NOT_FOUND',
      ME('admin', 'tester', {
        screens: [
          {
            key: 'foundation',
            path: '/foundation',
            label: 'Foundation Data',
            group: 'Store Day Audit',
            allowed: true,
            roles: ['admin'],
          },
          {
            key: 'corrections',
            path: '/corrections',
            label: 'Transaction Corrections',
            group: 'Investigate & Correct',
            allowed: true,
            roles: ['admin'],
          },
        ],
      })
    );

    expect(
      await screen.findByText(
        /No matching Product was found in the Product table snapshot applied during this audit/
      )
    ).toBeVisible();
    expect(screen.queryByText(/not in the active Product table/i)).not.toBeInTheDocument();

    expect(await screen.findByRole('heading', { name: 'Product resolution paths' })).toBeVisible();
    const table = screen
      .getAllByRole('table')
      .find((candidate) =>
        within(candidate).queryByRole('columnheader', { name: 'Evidence condition' })
      );
    expect(table).toBeDefined();
    expect(within(table!).getByRole('columnheader', { name: 'Evidence condition' })).toBeVisible();
    expect(within(table!).getByRole('columnheader', { name: 'Next action' })).toBeVisible();
    expect(within(table!).getByText('POS code conflicts with receipt evidence')).toBeVisible();
    expect(within(table!).getByText(/independent reviewer must approve/)).toBeVisible();
    expect(
      within(table!).getByText(/Have the Product steward create it in ERP and sync it/)
    ).toBeVisible();
    expect(
      within(table!).getByText(/recover the code before choosing replacement or setup/)
    ).toBeVisible();
    expect(
      screen.getByText(/every linked transaction passes a fresh audit, the Store Day is re-totaled/)
    ).toBeVisible();
    expect(screen.queryByText('Select a Product → rerun audit → close')).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Open Product data' })).toHaveAttribute(
      'href',
      '/foundation?tab=products'
    );
    expect(screen.getByRole('link', { name: 'Review affected cases' })).toHaveAttribute(
      'href',
      '#audit-error-cases'
    );
    expect(
      screen.queryByRole('link', { name: 'Propose Product code correction' })
    ).not.toBeInTheDocument();
  });

  it('shows missing-tender cases as waiting for synchronized source detail', async () => {
    const recommendation =
      'Wait for synchronized POS tender detail or linked payment records. Keep the case open until source data is available. Add a tender only when synchronized source evidence verifies the row and an authorized review approves it; then re-audit.';
    const overview = {
      ...OVERVIEW,
      items: [
        errorType('TENDER_MISSING', {
          label: 'Missing Tender',
          description: 'A nonzero sale has no tender detail rows.',
          recommended_solution: recommendation,
        }),
      ],
    };
    await open(
      {
        'GET /api/audit-errors': overview,
        'GET /api/audit-errors/TENDER_MISSING/cases': casesPage([]),
      },
      'TENDER_MISSING',
      ME('finance')
    );

    expect(await screen.findByRole('heading', { name: 'Missing Tender' })).toBeVisible();
    expect(screen.getByText(/A nonzero sale has no tender detail rows/)).toBeVisible();
    expect(screen.getByText(recommendation)).toBeVisible();
    expect(screen.queryByText(/request the source tender detail/i)).not.toBeInTheDocument();
  });

  it('lets read-only case reviewers inspect Product-not-found cases without correction access', async () => {
    const overview = {
      ...OVERVIEW,
      items: [
        errorType('SKU_NOT_FOUND', {
          label: 'Product not found',
          form: 'Transaction Detail',
          open_count: 1,
        }),
      ],
    };
    await open(
      {
        'GET /api/audit-errors': overview,
        'GET /api/audit-errors/SKU_NOT_FOUND/cases': casesPage([caseRow(17)]),
      },
      'SKU_NOT_FOUND',
      ME('viewer', 'reviewer', {
        screens: [
          {
            key: 'audit-errors',
            path: '/audit-errors',
            label: 'Audit Errors',
            group: 'Audit',
            allowed: true,
            roles: ['finance'],
          },
          {
            key: 'cases',
            path: '/cases',
            label: 'Cases',
            group: 'Audit',
            allowed: true,
            roles: ['finance'],
          },
        ],
      })
    );

    expect(await screen.findByRole('link', { name: 'Review affected cases' })).toHaveAttribute(
      'href',
      '#audit-error-cases'
    );
    expect(await screen.findByText('C-17')).toBeVisible();
    expect(
      screen.queryByRole('button', { name: 'Open Transaction Corrections' })
    ).not.toBeInTheDocument();
  });

  it('labels no-sale explanations as unconfirmed and avoids implying motive', async () => {
    const overview = {
      ...OVERVIEW,
      items: [
        errorType('NOSALE_EXCESS', {
          label: 'Excessive No-Sales',
          known_causes: [
            'Recorded operational reason (requires corroboration)',
            'Unexplained repeated drawer openings (requires human review)',
          ],
        }),
      ],
    };
    await open({ 'GET /api/audit-errors': overview }, 'NOSALE_EXCESS');

    expect(await screen.findByText('Possible explanations · unconfirmed')).toBeInTheDocument();
    expect(screen.getByText(/requires corroboration/)).toBeInTheDocument();
    expect(screen.queryByText(/theft|fraud|training/i)).not.toBeInTheDocument();
  });

  it('returns to the filtered error queue from the detail page', async () => {
    navigation.search = 'show=all&days=365&family=Transaction+Audit&q=UNMATCHED_SALE';
    await open();

    expect(await screen.findByRole('link', { name: '← All Audit Errors' })).toHaveAttribute(
      'href',
      '/audit-errors?show=all&days=365&family=Transaction+Audit&q=UNMATCHED_SALE'
    );
  });

  it('says so when the code is not a known error', async () => {
    await open({}, 'NOPE');
    expect(
      await screen.findByText('There is no audit error with the code NOPE.')
    ).toBeInTheDocument();
    expect(calls('get', '/api/audit-errors/NOPE/cases')).toHaveLength(0);
  });

  it('shows why the error could not be loaded', async () => {
    await open({ 'GET /api/audit-errors': apiFailure('nope', 403) });
    expect(await screen.findByText('Your role cannot view audit errors.')).toBeInTheDocument();
  });
});

describe('Audit Error page: its cases', () => {
  it('opens on the open cases, a page of 25, and shows them in a nested table', async () => {
    await open();

    expect(await screen.findByText('C-1')).toBeInTheDocument();
    expect(screen.getByText('UNMATCHED_SALE means something')).toBeInTheDocument();
    expect(caseParams()).toEqual({ limit: 25, status: 'open', store: undefined, page: 1 });
    expect(calls('get', CASES)).toHaveLength(1);
  });

  it('shows and links the complete transaction ID for an affected case', async () => {
    const transactionId = '37e868de-0d4b-4820-bb14-35f52be84e1a';
    await open({
      [`GET ${CASES}`]: casesPage([{ ...caseRow(7), transaction_ids: [transactionId] }]),
    });

    const transaction = await screen.findByRole('link', {
      name: `Open transaction ${transactionId}`,
    });
    expect(transaction).toHaveAttribute('href', `/transactions/${transactionId}`);
    expect(transaction).toHaveTextContent(transactionId);
  });

  it('shows every returned linked transaction in a case row without a disclosure control', async () => {
    const transactionIds = ['tx-1', 'tx-2', 'tx-3', 'tx-4', 'tx-5'];
    await open({
      [`GET ${CASES}`]: casesPage([{ ...caseRow(9), transaction_ids: transactionIds }]),
    });

    const row = (await screen.findByText('C-9')).closest('tr') as HTMLElement;
    expect(within(row).getAllByRole('link', { name: /Open transaction/ })).toHaveLength(5);
    expect(row.querySelector('details, summary')).toBeNull();
    expect(within(row).getByRole('link', { name: 'Open transaction tx-5' })).toHaveAttribute(
      'href',
      '/transactions/tx-5'
    );
  });

  it('labels when the server has more linked transactions than it returned', async () => {
    const transactionIds = Array.from({ length: 20 }, (_, index) => `tx-${index + 1}`);
    await open({
      [`GET ${CASES}`]: casesPage([
        { ...caseRow(10), transaction_ids: transactionIds, transactions_truncated: true },
      ]),
    });

    const row = (await screen.findByText('C-10')).closest('tr') as HTMLElement;
    expect(within(row).getAllByRole('link', { name: /Open transaction/ })).toHaveLength(20);
    expect(within(row).getByText('Showing first 20 of 20+ linked transactions')).toBeVisible();
  });

  it('states explicitly when a case has no linked transaction', async () => {
    await open({ [`GET ${CASES}`]: casesPage([caseRow(11)]) }, 'UNMATCHED_SALE', ME('finance'));

    const row = await screen.findByRole('row', { name: /C-11/ });
    expect(within(row).getByText('No linked transaction')).toBeVisible();
  });

  it('opens an error that has no open cases on every case, not an empty open list', async () => {
    await open(
      {
        'GET /api/audit-errors/TAX_MISMATCH/cases': casesPage([
          { ...caseRow(7), status: 'Closed' },
        ]),
      },
      'TAX_MISMATCH'
    );

    expect(await screen.findByText('C-7')).toBeInTheDocument();
    expect(calls('get', '/api/audit-errors/TAX_MISMATCH/cases')[0][1]?.params).toMatchObject({
      status: 'all',
    });
  });

  it('switches between open, closed and all cases on the server', async () => {
    await open();
    await screen.findByText('C-1');

    await userEvent.click(screen.getByRole('button', { name: 'Closed' }));
    await waitFor(() => expect(caseParams()).toMatchObject({ status: 'closed', page: 1 }));
    await userEvent.click(screen.getByRole('button', { name: 'All' }));
    await waitFor(() => expect(caseParams()).toMatchObject({ status: 'all' }));
    await userEvent.click(screen.getByRole('button', { name: 'Open' }));
    await waitFor(() => expect(caseParams()).toMatchObject({ status: 'open' }));
  });

  it('filters by store after a pause, and starts again from the first page', async () => {
    await open({ [`GET ${CASES}`]: casesPage([caseRow(1)], true) });
    await screen.findByText('C-1');
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(caseParams()).toMatchObject({ page: 2 }));
    const before = calls('get', CASES).length;

    await userEvent.type(screen.getByLabelText('Filter cases by store'), 'S12');
    await waitFor(() => expect(caseParams()).toMatchObject({ store: 'S12', page: 1 }));
    expect(calls('get', CASES).length - before).toBeLessThanOrEqual(2); // three keystrokes, one search
  });

  it('pages through the cases with no total to count', async () => {
    await open({
      [`GET ${CASES}`]: (config) => {
        const page = (config?.params as { page: number }).page;
        return casesPage([caseRow(page * 10)], page < 3, page);
      },
    });
    await screen.findByText('C-10');
    expect(screen.getByText('Page 1')).toBeInTheDocument();

    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('C-20')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('C-30')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
    await userEvent.click(screen.getByRole('button', { name: 'Previous' }));
    expect(await screen.findByText('C-20')).toBeInTheDocument();
  });

  it('shows no paging control when everything fits on one page', async () => {
    await open();
    await screen.findByText('C-1');
    expect(screen.queryByRole('button', { name: 'Next' })).not.toBeInTheDocument();
  });

  it('says how to widen the list when the filters leave nothing', async () => {
    await open({ [`GET ${CASES}`]: casesPage([]) });
    expect(await screen.findByText('No cases match these filters')).toBeInTheDocument();
    expect(screen.getByText(/Try another status/)).toBeInTheDocument();
  });

  it('retries a failed case list without losing the error summary', async () => {
    let attempts = 0;
    await open({
      [`GET ${CASES}`]: () =>
        attempts++ === 0 ? apiFailure('boom', 500) : casesPage([caseRow(3)]),
    });
    expect(await screen.findByText('Could not load the cases for this error.')).toBeInTheDocument();
    expect(screen.getByText('UNMATCHED_SALE means something')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('C-3')).toBeInTheDocument();
    expect(calls('get', CASES)).toHaveLength(2);
  });
});

describe('Audit Error page: downstream export impact', () => {
  const destinations = [
    { name: 'Oracle GL', enabled: true },
    { name: 'Store Ledger', enabled: true },
    { name: 'Legacy Archive', enabled: false },
  ];

  it('lets an administrator save exactly which destinations an open error blocks', async () => {
    await open(
      {
        'GET /api/exports/destinations': destinations,
        'PUT /api/audit-errors/UNMATCHED_SALE/export-impact': {},
      },
      'UNMATCHED_SALE',
      ME('admin')
    );

    const oracle = await screen.findByRole('checkbox', { name: 'Oracle GL' });
    const storeLedger = screen.getByRole('checkbox', { name: 'Store Ledger' });
    const archive = screen.getByRole('checkbox', { name: 'Legacy Archive (disabled)' });
    expect(oracle).toBeChecked();
    expect(storeLedger).toBeChecked();
    expect(archive).toBeChecked();

    await userEvent.click(storeLedger);
    await userEvent.click(archive);
    await userEvent.click(screen.getByRole('button', { name: 'Save export impact' }));

    await waitFor(() =>
      expect(calls('put', '/api/audit-errors/UNMATCHED_SALE/export-impact')[0][1]).toEqual({
        destinations: ['Oracle GL'],
      })
    );
    expect(await screen.findByText('Export impact saved.')).toBeInTheDocument();
    expect(screen.getByText(/Selected destinations are blocked/)).toBeInTheDocument();
  });

  it('lets an administrator retry when export destinations cannot be loaded', async () => {
    let attempts = 0;
    await open(
      {
        'GET /api/exports/destinations': () =>
          ++attempts === 1 ? apiFailure('Destination service unavailable', 503) : destinations,
      },
      'UNMATCHED_SALE',
      ME('admin')
    );

    expect(await screen.findByText('Could not load export destinations.')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Retry destination load' }));
    expect(await screen.findByRole('checkbox', { name: 'Oracle GL' })).toBeChecked();
    expect(attempts).toBe(2);
  });

  it('keeps an empty destination list from saving a no-block export policy', async () => {
    await open(
      {
        'GET /api/exports/destinations': [],
        'PUT /api/audit-errors/UNMATCHED_SALE/export-impact': {},
      },
      'UNMATCHED_SALE',
      ME('admin')
    );

    expect(await screen.findByText('No export destinations are configured.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save export impact' })).toBeDisabled();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(calls('put', '/api/audit-errors/UNMATCHED_SALE/export-impact')).toHaveLength(0);
  });

  it('keeps the policy marked as unsaved when saving export impact fails', async () => {
    await open(
      {
        'GET /api/exports/destinations': destinations,
        'PUT /api/audit-errors/UNMATCHED_SALE/export-impact': apiFailure(
          'Policy save unavailable',
          503
        ),
      },
      'UNMATCHED_SALE',
      ME('admin')
    );

    await screen.findByRole('checkbox', { name: 'Oracle GL' });
    await userEvent.click(screen.getByRole('button', { name: 'Save export impact' }));

    expect(await screen.findByText('Could not save export impact.')).toBeInTheDocument();
    expect(screen.getByText(/No impact policy is saved/)).toBeInTheDocument();
    expect(screen.queryByText('Export impact saved.')).not.toBeInTheDocument();
  });

  it('shows the saved policy to Finance without allowing it to be changed', async () => {
    await open({}, 'UNMATCHED_SALE', ME('finance'));

    expect(await screen.findByText(/No impact policy is configured/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Save export impact' })).not.toBeInTheDocument();
    expect(calls('get', '/api/exports/destinations')).toHaveLength(0);
  });
});
