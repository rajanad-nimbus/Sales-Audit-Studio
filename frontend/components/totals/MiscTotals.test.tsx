import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { MiscTotalsView as MiscTotalsPage } from '@/components/totals/MiscTotals';
import { calls, renderAs, WithHeaders } from '@/test/utils';

describe('Miscellaneous Totals dimension drill-down', () => {
  it('does not repeat the parent page context inside the embedded tab', async () => {
    window.history.replaceState(null, '', '/totals?tab=misc');
    await renderAs(
      <MiscTotalsPage embedded />,
      { user: 'finance', role: 'finance', screens: [] },
      {}
    );

    expect(
      screen.queryByText('Configured miscellaneous totals by store day and category.')
    ).not.toBeInTheDocument();
    window.history.replaceState(null, '', '/');
  });

  it('loads the selected register and provides a return link to its summary', async () => {
    window.history.replaceState(
      null,
      '',
      '/misc-totals?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&level=Register&dimension=R1'
    );
    await renderAs(
      <MiscTotalsPage />,
      { user: 'finance', role: 'finance', screens: [] },
      {
        'GET /api/stores': ['S1'],
        'GET /api/me/saved-views/misc_totals': { views: [] },
        'GET /api/misc-totals': {
          items: [],
          total: 0,
          store_days: 1,
          stale_store_days: 0,
          page: 1,
          page_size: 50,
          pages: 1,
        },
      }
    );

    await waitFor(() =>
      expect(calls('get', '/api/misc-totals')[0][1]).toMatchObject({
        params: {
          store_id: 'S1',
          date_from: '2026-10-01',
          date_to: '2026-10-01',
          level: 'Register',
          dimension: 'R1',
          page: 1,
          page_size: 50,
        },
      })
    );
    expect(await screen.findByText('Showing register totals for R1.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Download CSV' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Business date from')).toHaveAttribute('max', '2026-10-01');
    expect(screen.getByLabelText('Business date to')).toHaveAttribute('min', '2026-10-01');
    expect(
      screen.getByRole('link', { name: 'Back to cashier / register summary' })
    ).toHaveAttribute(
      'href',
      '/summaries?tab=cashier&store_id=S1&business_date=2026-10-01&group_by=register'
    );
    window.history.replaceState(null, '', '/');
  });

  it('keeps currencies separate and shows stale total versions beside the Store Day link', async () => {
    window.history.replaceState(
      null,
      '',
      '/misc-totals?store_id=S1&date_from=2026-10-01&date_to=2026-10-01'
    );
    await renderAs(
      <MiscTotalsPage />,
      { user: 'finance', role: 'finance', screens: [] },
      {
        'GET /api/stores': ['S1'],
        'GET /api/me/saved-views/misc_totals': { views: [] },
        'GET /api/misc-totals': {
          items: [
            {
              store_id: 'S1',
              business_date: '2026-10-01',
              store_day_status: 'Closed',
              totals_stale: true,
              version: 2,
              total_name: 'Cash declared',
              reporting_category: 'Tender Type',
              level: 'Store',
              dimension: null,
              rollup_key: null,
              currency: 'USD',
              calculated_amount: '95.00',
              declared_amount: '100.00',
              variance_amount: '5.00',
              definition_revision: 3,
            },
            {
              store_id: 'S1',
              business_date: '2026-10-01',
              store_day_status: 'Closed',
              totals_stale: false,
              version: 2,
              total_name: 'Returns',
              reporting_category: 'Transaction Type',
              level: 'Store',
              dimension: null,
              rollup_key: null,
              currency: 'EUR',
              calculated_amount: '70.00',
              declared_amount: null,
              variance_amount: null,
              definition_revision: 4,
            },
          ],
          total: 2,
          store_days: 1,
          stale_store_days: 1,
          page: 1,
          page_size: 50,
          pages: 1,
        },
      }
    );

    const storeDayLinks = await screen.findAllByRole('link', { name: 'S1 · 2026-10-01' });
    expect(screen.getByText('Tender Type')).toBeVisible();
    expect(screen.getByText('Transaction Type')).toBeVisible();
    expect(screen.getByText('View configured totals by reporting category.')).toBeInTheDocument();
    expect(storeDayLinks).toHaveLength(2);
    storeDayLinks.forEach((link) =>
      expect(link).toHaveAttribute('href', '/store-days/S1/2026-10-01')
    );
    const totals = screen.getByRole('table');
    expect(within(totals).getByRole('columnheader', { name: 'Reporting category' })).toBeVisible();
    expect(within(totals).getByRole('columnheader', { name: 'Total' })).toBeVisible();
    const cashRow = within(totals).getByRole('row', { name: /Cash declared/ });
    const historyLink = within(cashRow).getByRole('link', {
      name: 'View audit trail for Cash declared',
    });
    expect(
      Object.fromEntries(new URLSearchParams(historyLink.getAttribute('href')!.split('?')[1]))
    ).toMatchObject({
      tab: 'trail',
      store_id: 'S1',
      date_from: '2026-10-01',
      date_to: '2026-10-01',
      total_name: 'Cash declared',
      level: 'Store',
    });
    expect(within(cashRow).getByText('Store')).toHaveClass('misc-total-meta');
    expect(cashRow).toHaveTextContent('Operationally closed · v2 · stale');
    expect(cashRow).toHaveTextContent('$95.00');
    expect(cashRow).toHaveTextContent('$100.00');
    expect(cashRow).toHaveTextContent('$5.00');
    const returnsRow = within(totals).getByRole('row', { name: /Returns/ });
    expect(returnsRow).toHaveTextContent('EUR');
    expect(returnsRow).toHaveTextContent('€70.00');
    expect(returnsRow).toHaveTextContent('Revision 4');
    expect(screen.getByText('Days needing re-total')).toBeInTheDocument();
    window.history.replaceState(null, '', '/');
  });

  it('searches miscellaneous totals by reporting category', async () => {
    window.history.replaceState(
      null,
      '',
      '/misc-totals?store_id=S1&date_from=2026-10-01&date_to=2026-10-01'
    );
    await renderAs(
      <MiscTotalsPage />,
      { user: 'finance', role: 'finance', screens: [] },
      {
        'GET /api/stores': ['S1'],
        'GET /api/me/saved-views/misc_totals': { views: [] },
        'GET /api/misc-totals': ({ params } = {}) => {
          const items =
            params?.q === 'Tax'
              ? [
                  {
                    store_id: 'S1',
                    business_date: '2026-10-01',
                    store_day_status: 'Auditing',
                    totals_stale: false,
                    version: 1,
                    total_name: 'Tax collected',
                    reporting_category: 'Tax',
                    level: 'Store',
                    dimension: null,
                    rollup_key: null,
                    currency: 'USD',
                    calculated_amount: '7.50',
                    declared_amount: '7.50',
                    variance_amount: '0.00',
                    definition_revision: 1,
                  },
                ]
              : [];
          return {
            items,
            total: items.length,
            store_days: items.length ? 1 : 0,
            stale_store_days: 0,
            page: 1,
            page_size: 50,
            pages: 1,
          };
        },
      }
    );

    const search = screen.getByLabelText('Total, reporting category, or dimension');
    expect(search.closest('label')).toHaveClass('misc-totals-search');
    expect(search).toHaveAttribute('placeholder', 'Search totals or categories');
    await userEvent.type(search, 'Tax');
    await userEvent.click(screen.getByRole('button', { name: 'View totals' }));
    await waitFor(() =>
      expect(calls('get', '/api/misc-totals').at(-1)?.[1]?.params).toMatchObject({ q: 'Tax' })
    );
    expect(await screen.findByRole('row', { name: /Tax collected/ })).toHaveTextContent('Tax');
    expect(new URLSearchParams(window.location.search).get('q')).toBe('Tax');
    window.history.replaceState(null, '', '/');
  });

  it('exports the current filtered totals only when result rows exist', async () => {
    window.history.replaceState(
      null,
      '',
      '/misc-totals?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&q=cash'
    );
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    await renderAs(
      <MiscTotalsPage />,
      { user: 'finance', role: 'finance', screens: [] },
      {
        'GET /api/stores': ['S1'],
        'GET /api/me/saved-views/misc_totals': { views: [] },
        'GET /api/misc-totals': ({ params } = {}) =>
          params?.format === 'csv'
            ? new WithHeaders(new Blob(['Cash declared,100.00']), {})
            : {
                items: [
                  {
                    store_id: 'S1',
                    business_date: '2026-10-01',
                    store_day_status: 'Closed',
                    totals_stale: false,
                    version: 2,
                    total_name: 'Cash declared',
                    level: 'Store',
                    dimension: null,
                    rollup_key: null,
                    currency: 'USD',
                    calculated_amount: '100.00',
                    declared_amount: '100.00',
                    variance_amount: '0.00',
                    definition_revision: 3,
                  },
                ],
                total: 1,
                store_days: 1,
                stale_store_days: 0,
                page: 1,
                page_size: 50,
                pages: 1,
              },
      }
    );

    await screen.findByText('Cash declared');
    expect(screen.queryByRole('button', { name: 'Download visible CSV' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    await waitFor(() => expect(calls('get', '/api/misc-totals')).toHaveLength(2));
    expect(calls('get', '/api/misc-totals')[1][1]).toMatchObject({
      params: {
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-01',
        q: 'cash',
        format: 'csv',
      },
      responseType: 'blob',
    });
    expect(click).toHaveBeenCalledOnce();
    click.mockRestore();
    window.history.replaceState(null, '', '/');
  });
});
