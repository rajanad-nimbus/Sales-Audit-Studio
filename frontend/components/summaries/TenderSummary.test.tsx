import { screen, waitFor, within } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { TenderSummaryView as TenderSummaryPage } from '@/components/summaries/TenderSummary';
import { calls, ME, renderAs } from '@/test/utils';

const result = {
  items: [
    {
      tender_type: 'Cash',
      reconciliation_status: 'Matched',
      currency: 'USD',
      tender_count: 3,
      transaction_count: 2,
      received_amount: '12.00',
      refunded_amount: '2.00',
      net_amount: '10.00',
    },
  ],
  total: 1,
  page: 1,
  page_size: 50,
  pages: 1,
};

describe('Tender Summary report', () => {
  it('restores a shared URL, displays refunds, and preserves tender/currency drill-through', async () => {
    window.history.replaceState(
      null,
      '',
      '/tender-summary?store_id=S1&date_from=2026-10-01&date_to=2026-10-01&q=Cash&status=Matched'
    );
    await renderAs(<TenderSummaryPage />, ME('analyst', 'store.auditor'), {
      'GET /api/stores': ['S1'],
      'GET /api/me/saved-views/tender_summary': { views: [] },
      'GET /api/tender-summary': result,
    });

    await waitFor(() =>
      expect(calls('get', '/api/tender-summary').at(-1)?.[1]?.params).toMatchObject({
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-01',
        q: 'Cash',
        status: 'Matched',
      })
    );
    expect(screen.getByLabelText('From')).toHaveAttribute('max', '2026-10-01');
    expect(screen.getByLabelText('To')).toHaveAttribute('min', '2026-10-01');
    const row = screen.getByRole('row', { name: /Cash USD/ });
    expect(within(row).getByRole('link', { name: '2' })).toHaveAttribute(
      'href',
      '/transactions?tender_entry_type=Cash&currency=USD&store_id=S1&date_from=2026-10-01&date_to=2026-10-01&status=Matched'
    );
    expect(screen.getByText('Refunds')).toBeInTheDocument();
    expect(window.location.search).toContain('q=Cash');
    expect(window.location.search).toContain('status=Matched');
    window.history.replaceState(null, '', '/');
  });
});
