import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import { ItemSummaryView as ItemSummaryPage } from '@/components/summaries/ItemSummary';
import { calls, ME, renderAs } from '@/test/utils';

const result = {
  items: [
    {
      item_code: 'SKU-1',
      reconciliation_status: 'Matched',
      description: 'Tea',
      currency: 'USD',
      transaction_count: 2,
      sold_quantity: '2.000',
      returned_quantity: '1.000',
      net_quantity: '1.000',
      sold_amount: '12.00',
      returned_amount: '2.00',
      net_sales: '10.00',
      net_tax: '0.80',
    },
  ],
  total: 1,
  page: 1,
  page_size: 50,
  pages: 1,
  totals_by_currency: [
    {
      currency: 'USD',
      sold_amount: '12.00',
      returned_amount: '2.00',
      net_sales: '10.00',
      net_tax: '0.80',
    },
  ],
};

describe('Product Summary', () => {
  it('restores a shared URL, displays returns, and keeps the product drill-through scope', async () => {
    window.history.replaceState(
      null,
      '',
      '/item-summary?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&item_type=ITEM&q=Tea&status=Matched'
    );
    await renderAs(<ItemSummaryPage />, ME('analyst', 'store.auditor'), {
      'GET /api/stores': ['S1'],
      'GET /api/me/saved-views/item_summary': { views: [] },
      'GET /api/item-summary': result,
    });

    expect(screen.getByRole('heading', { name: 'Product Summary' })).toBeInTheDocument();
    expect(screen.getByRole('textbox', { name: 'Product or description' })).toBeInTheDocument();
    await waitFor(() =>
      expect(calls('get', '/api/item-summary').at(-1)?.[1]?.params).toMatchObject({
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-01',
        item_type: 'ITEM',
        q: 'Tea',
        status: 'Matched',
      })
    );
    expect(await screen.findByText('SKU-1')).toBeInTheDocument();
    expect(screen.getByText('Units returned')).toBeInTheDocument();
    const row = screen.getByRole('row', { name: /SKU-1 Tea/ });
    expect(within(row).getByRole('link', { name: '2' })).toHaveAttribute(
      'href',
      '/transactions?item_code=SKU-1&store_id=S1&date_from=2026-10-01&date_to=2026-10-01&currency=USD&item_type=ITEM&status=Matched'
    );
    expect(window.location.search).toContain('item_type=ITEM');
    expect(window.location.search).toContain('status=Matched');
    window.history.replaceState(null, '', '/');
  });

  it('sends edited search filters and updates the shareable URL when applied', async () => {
    window.history.replaceState(null, '', '/item-summary');
    await renderAs(<ItemSummaryPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/me/saved-views/item_summary': { views: [] },
      'GET /api/item-summary': result,
    });

    const search = screen.getByRole('textbox', { name: 'Product or description' });
    const user = userEvent.setup();
    await user.type(search, '  Tea  ');
    await user.click(screen.getByRole('button', { name: 'View summary' }));
    await waitFor(() => expect(calls('get', '/api/item-summary')).toHaveLength(1));
    expect(calls('get', '/api/item-summary')[0][1]?.params).toMatchObject({ q: 'Tea', page: 1 });
    expect(window.location.search).toBe('?q=Tea');
    window.history.replaceState(null, '', '/');
  });
});
