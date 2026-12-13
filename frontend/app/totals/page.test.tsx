import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import TotalsReviewPage from './page';
import { calls, ME, renderAs } from '@/test/utils';

const empty = { items: [], total: 0, page: 1, page_size: 50, pages: 1 };

describe('Totals Review', () => {
  it('opens the requested tab and carries the store and dates to the audit trail', async () => {
    window.history.replaceState(
      null,
      '',
      '/totals?tab=misc&store_id=S1&date_from=2026-10-01&date_to=2026-10-02&level=Register&dimension=R1'
    );
    await renderAs(<TotalsReviewPage />, ME('finance'), {
      'GET /api/stores': ['S1'],
      'GET /api/misc-totals': empty,
      'GET /api/total-history': empty,
      'GET /api/me/saved-views/misc_totals': { views: [] },
      'GET /api/me/saved-views/total_history': { views: [] },
    });
    expect(await screen.findByRole('heading', { name: 'Totals Review' })).toBeInTheDocument();
    expect(
      screen.queryByText(/Store Day totals show the full store-date set/)
    ).not.toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Store Day totals' })).toHaveAttribute(
      'href',
      '/store-days?store_id=S1&date_from=2026-10-01&date_to=2026-10-02&tab=days'
    );
    expect(
      screen.queryByText('Configured miscellaneous totals by store day and category.')
    ).not.toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Miscellaneous totals' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    await waitFor(() => expect(calls('get', '/api/misc-totals').length).toBeGreaterThan(0));
    expect(calls('get', '/api/misc-totals')[0][1]?.params).toMatchObject({
      store_id: 'S1',
      date_from: '2026-10-01',
      date_to: '2026-10-02',
      level: 'Register',
      dimension: 'R1',
    });

    await userEvent.click(screen.getByRole('tab', { name: 'Total audit trail' }));
    expect(
      screen.queryByText('Review total versions, who re-totaled, and why.')
    ).not.toBeInTheDocument();
    expect(window.location.search).toContain('tab=trail');
    expect(window.location.search).toContain('store_id=S1');
    expect(window.location.search).toContain('date_from=2026-10-01');
    expect(window.location.search).toContain('date_to=2026-10-02');
    expect(window.location.search).toContain('level=Register');
    expect(window.location.search).toContain('dimension=R1');
    await waitFor(() =>
      expect(calls('get', '/api/total-history').at(-1)?.[1]?.params).toMatchObject({
        store_id: 'S1',
        date_from: '2026-10-01',
        date_to: '2026-10-02',
        level: 'Register',
        dimension: 'R1',
      })
    );
    window.history.replaceState(null, '', '/');
  });
});
