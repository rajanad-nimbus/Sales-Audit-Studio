import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import AuditPage from './page';
import { ME, renderAs } from '@/test/utils';

describe('Audit & Activity', () => {
  it('shows the audit views as tabs and keeps the chosen tab in the URL', async () => {
    window.history.replaceState(null, '', '/audit?tab=agents');
    await renderAs(<AuditPage />, ME('finance'), {});
    expect(await screen.findByRole('heading', { name: 'Audit & Activity' })).toBeInTheDocument();
    expect(
      screen.queryByText('Append-only. Each event is chained to the one before it.')
    ).not.toBeInTheDocument();
    expect(screen.queryByText(/Browse every event, see what agents did/)).not.toBeInTheDocument();
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual([
      'Events',
      'Agent activity',
      'Summary',
      'Integrity',
    ]);
    expect(screen.getByRole('tab', { name: 'Agent activity' })).toHaveAttribute(
      'aria-selected',
      'true'
    );
    await userEvent.click(screen.getByRole('tab', { name: 'Integrity' }));
    expect(window.location.search).toBe('?tab=integrity');
    expect(screen.getByRole('tab', { name: 'Integrity' })).toHaveAttribute('aria-selected', 'true');
    window.history.replaceState(null, '', '/');
  });

  it('preserves Agent activity filters when the reviewer opens another audit view', async () => {
    window.history.replaceState(
      null,
      '',
      '/audit?tab=agents&agent=specialists&q=SKU-17&alerts_only=1'
    );
    await renderAs(<AuditPage />, ME('finance'), {
      'GET /api/agent/config': { settings: { investigator_enabled: true }, llm_key_configured: true },
      'GET /api/me/saved-views/activity': { views: [] },
      'GET /api/audit/activity/page': { items: [], next_before_seq: null, has_more: false },
    });

    expect(await screen.findByRole('combobox', { name: 'Who' })).toHaveValue('specialists');
    expect(screen.getByRole('searchbox', { name: 'Search activity' })).toHaveValue('SKU-17');
    const needsAttention = screen.getByRole('checkbox', { name: /Needs attention only/ });
    expect(needsAttention).toBeChecked();

    await userEvent.click(screen.getByRole('tab', { name: 'Integrity' }));
    const params = new URLSearchParams(window.location.search);
    expect(params.get('tab')).toBe('integrity');
    expect(params.get('agent')).toBe('specialists');
    expect(params.get('q')).toBe('SKU-17');
    expect(params.get('alerts_only')).toBe('1');

    await userEvent.click(screen.getByRole('tab', { name: 'Agent activity' }));
    expect(await screen.findByRole('combobox', { name: 'Who' })).toHaveValue('specialists');
    expect(screen.getByRole('searchbox', { name: 'Search activity' })).toHaveValue('SKU-17');
    expect(screen.getByRole('checkbox', { name: /Needs attention only/ })).toBeChecked();
    window.history.replaceState(null, '', '/');
  });
});
