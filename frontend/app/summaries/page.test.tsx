import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import SummariesPage from './page';
import { calls, ME, renderAs } from '@/test/utils';

const empty = { items: [], total: 0, page: 1, page_size: 50, pages: 1, totals_by_currency: [] };

describe('Summaries', () => {
  it('opens the requested tab and carries the store and dates to the next tab', async () => {
    window.history.replaceState(
      null,
      '',
      '/summaries?tab=item&store_id=S1&date_from=2026-10-01&date_to=2026-10-03'
    );
    await renderAs(<SummariesPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/me/saved-views/item_summary': { views: [] },
      'GET /api/me/saved-views/tender_summary': { views: [] },
      'GET /api/me/saved-views/register_summary': { views: [] },
      'GET /api/item-summary': empty,
      'GET /api/tender-summary': empty,
      'GET /api/register-summary': { ...empty, store_id: 'S1', business_date: '2026-10-01', group_by: 'register' },
    });
    expect(await screen.findByRole('heading', { name: 'Summaries' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Products' })).toHaveAttribute('aria-selected', 'true');
    await waitFor(() => expect(calls('get', '/api/item-summary').length).toBeGreaterThan(0));

    await userEvent.click(screen.getByRole('tab', { name: 'Tenders' }));
    expect(window.location.search).toContain('tab=tender');
    expect(window.location.search).toContain('store_id=S1');
    expect(window.location.search).toContain('date_from=2026-10-01');
    expect(window.location.search).toContain('date_to=2026-10-03');
    await waitFor(() =>
      expect(calls('get', '/api/tender-summary').at(-1)?.[1]?.params).toMatchObject({
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-03',
      })
    );

    await userEvent.click(screen.getByRole('tab', { name: 'Cashiers & registers' }));
    expect(window.location.search).toContain('tab=cashier');
    expect(window.location.search).toContain('business_date=2026-10-01');
    window.history.replaceState(null, '', '/');
  });
});
