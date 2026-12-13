import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import SystemStatusPage from './page';
import { ME, renderAs } from '@/test/utils';

describe('System Health', () => {
  it('puts health and data feeds on tabs', async () => {
    window.history.replaceState(null, '', '/diagnostics/health');
    await renderAs(<SystemStatusPage />, ME('it'), {});
    expect(await screen.findByRole('heading', { name: 'System Health' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Health' })).toHaveAttribute('aria-selected', 'true');
    expect(
      await screen.findByText(
        'The database, the daily batch, the data feeds and the work waiting. Refreshes every minute.'
      )
    ).toBeInTheDocument();
    expect(screen.getAllByText(/The database, the daily batch/)).toHaveLength(1);
    await userEvent.click(screen.getByRole('tab', { name: 'Data feeds' }));
    expect(window.location.search).toBe('?tab=feeds');
    window.history.replaceState(null, '', '/');
  });
});
