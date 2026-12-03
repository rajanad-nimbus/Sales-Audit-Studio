import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { RegisterSummaryView as RegisterSummaryPage } from '@/components/summaries/RegisterSummary';
import { calls, ME, renderAs } from '@/test/utils';

const summary = {
  store_id: 'S1',
  business_date: '2026-10-01',
  group_by: 'register',
  items: [
    {
      dimension: 'R1',
      currency: 'USD',
      transaction_count: 3,
      exception_count: 1,
      unbalanced_count: 1,
      sales_amount: '100.00',
      return_amount: '0.00',
      net_amount: '100.00',
      register_event_count: 1,
      flagged_event_count: 1,
      cash_declaration_count: 1,
      out_of_balance_count: 1,
      short_amount: '5.00',
      over_amount: '0.00',
    },
  ],
  total: 1,
  page: 1,
  page_size: 50,
  pages: 1,
};

describe('Cashier / Register Summary drill-downs', () => {
  it('lets an assigned Sales Auditor review summary dimensions and their audit links', async () => {
    window.history.replaceState(
      null,
      '',
      '/register-summary?store_id=S1&business_date=2026-10-01&group_by=register'
    );
    await renderAs(
      <RegisterSummaryPage />,
      ME('analyst', 'store.auditor'),
      {
        'GET /api/stores': ['S1'],
        'GET /api/me/saved-views/register_summary': { views: [] },
        'GET /api/register-summary': summary,
      }
    );

    await waitFor(() =>
      expect(calls('get', '/api/register-summary').at(-1)?.[1]?.params).toMatchObject({
        store_id: 'S1',
        business_date: '2026-10-01',
        group_by: 'register',
      })
    );
    expect(
      await screen.findByRole('link', { name: 'View miscellaneous totals for register R1' })
    ).toHaveAttribute(
      'href',
      '/misc-totals?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&level=Register&dimension=R1'
    );
    const auditActions = screen.getByRole('table', { name: 'Continue Store Day audit' });
    expect(within(auditActions).getAllByRole('row')).toHaveLength(4);
    expect(screen.getByRole('link', { name: 'Review short cash for register R1' })).toHaveAttribute(
      'href',
      '/cash-office?over_short_group=register&over_short_store=S1&over_short_start=2026-10-01&over_short_end=2026-10-01&over_short_register=R1'
    );
    window.history.replaceState(null, '', '/');
  });

  it('carries the selected register into miscellaneous totals and cash review', async () => {
    window.history.replaceState(
      null,
      '',
      '/register-summary?store_id=S1&business_date=2026-10-01&group_by=register'
    );
    await renderAs(
      <RegisterSummaryPage />,
      { user: 'finance', role: 'finance', screens: [] },
      {
        'GET /api/stores': ['S1'],
        'GET /api/me/saved-views/register_summary': { views: [] },
        'GET /api/register-summary': summary,
      }
    );

    expect(
      await screen.findByRole('link', { name: 'View miscellaneous totals for register R1' })
    ).toHaveAttribute(
      'href',
      '/misc-totals?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&level=Register&dimension=R1'
    );
    expect(
      screen.getByRole('link', { name: 'Review short cash for register R1' })
    ).toHaveAttribute(
      'href',
      '/cash-office?over_short_group=register&over_short_store=S1&over_short_start=2026-10-01&over_short_end=2026-10-01&over_short_register=R1'
    );
    expect(
      screen.getByRole('link', {
        name: 'Review 1 out-of-balance cash declarations for register R1',
      })
    ).toBeInTheDocument();
    window.history.replaceState(null, '', '/');
  });
});
