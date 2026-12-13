import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it } from 'vitest';
import AuditPage from './page';
import { calls, ME, renderAs } from '@/test/utils';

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
      'GET /api/agent/config': {
        settings: { investigator_enabled: true },
        llm_key_configured: true,
      },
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

  it('restores Events filters when the reviewer switches audit views', async () => {
    window.history.replaceState(
      null,
      '',
      '/audit?tab=events&event_q=CASE-42&event_type=CASE_CREATED&event_actor=auditor&event_from=2026-12-01&event_to=2026-12-12'
    );
    await renderAs(<AuditPage />, ME('finance'), {
      'GET /api/audit/page?event_type=CASE_CREATED&actor=auditor&q=CASE-42&date_from=2026-12-01&date_to=2026-12-12&page=1&page_size=50':
        {
          items: [],
          total: 0,
          pages: 1,
          event_types: ['CASE_CREATED'],
        },
      'GET /api/audit/verify': {
        checked: 0,
        intact: true,
        broken_events: 0,
        first_broken_seq: null,
        head_hash: null,
        head_seq: 0,
      },
      'GET /api/diagnostics/integrity': {
        supported: true,
        from_seq: 0,
        checked: 0,
        intact: true,
        broken_events: 0,
        first_broken_seq: null,
        next_seq: null,
        done: true,
        head_seq: 0,
        head_hash: null,
        first_seq: null,
        verified_at: '2026-12-12T00:00:00Z',
        note: 'No audit events.',
      },
    });

    expect(await screen.findByLabelText('Search')).toHaveValue('CASE-42');
    expect(screen.getByLabelText('Event type')).toHaveValue('CASE_CREATED');
    expect(screen.getByLabelText('Actor')).toHaveValue('auditor');
    expect(screen.getByLabelText('From date')).toHaveValue('2026-12-01');
    expect(screen.getByLabelText('To date')).toHaveValue('2026-12-12');

    await userEvent.click(screen.getByRole('tab', { name: 'Integrity' }));
    const params = new URLSearchParams(window.location.search);
    expect(params.get('event_q')).toBe('CASE-42');
    expect(params.get('event_type')).toBe('CASE_CREATED');
    expect(params.get('event_actor')).toBe('auditor');
    expect(params.get('event_from')).toBe('2026-12-01');
    expect(params.get('event_to')).toBe('2026-12-12');

    await userEvent.click(screen.getByRole('tab', { name: 'Events' }));
    expect(await screen.findByLabelText('Search')).toHaveValue('CASE-42');
    expect(screen.getByLabelText('Event type')).toHaveValue('CASE_CREATED');
    expect(screen.getByLabelText('Actor')).toHaveValue('auditor');
    expect(
      calls(
        'get',
        '/api/audit/page?event_type=CASE_CREATED&actor=auditor&q=CASE-42&date_from=2026-12-01&date_to=2026-12-12&page=1&page_size=50'
      )
    ).toHaveLength(2);
    window.history.replaceState(null, '', '/');
  });

  it('keeps a user-selected Events filter when switching audit views', async () => {
    window.history.replaceState(null, '', '/audit?tab=events&q=agent-search');
    await renderAs(<AuditPage />, ME('finance'), {
      'GET /api/audit/page?page=1&page_size=50': {
        items: [],
        total: 0,
        pages: 1,
        event_types: ['CASE_CREATED'],
      },
      'GET /api/audit/page?event_type=CASE_CREATED&page=1&page_size=50': {
        items: [],
        total: 0,
        pages: 1,
        event_types: ['CASE_CREATED'],
      },
      'GET /api/audit/verify': {
        checked: 0,
        intact: true,
        broken_events: 0,
        first_broken_seq: null,
        head_hash: null,
        head_seq: 0,
      },
      'GET /api/diagnostics/integrity': {
        supported: true,
        from_seq: 0,
        checked: 0,
        intact: true,
        broken_events: 0,
        first_broken_seq: null,
        next_seq: null,
        done: true,
        head_seq: 0,
        head_hash: null,
        first_seq: null,
        verified_at: '2026-12-12T00:00:00Z',
        note: 'No audit events.',
      },
    });

    expect(await screen.findByLabelText('Event type')).toHaveValue('');
    expect(screen.getByLabelText('Search')).toHaveValue('');
    await userEvent.selectOptions(screen.getByLabelText('Event type'), 'CASE_CREATED');
    expect(await screen.findByText('No events match the filters.')).toBeInTheDocument();

    let params = new URLSearchParams(window.location.search);
    expect(params.get('event_type')).toBe('CASE_CREATED');
    expect(params.get('q')).toBe('agent-search');
    expect(params.has('event_q')).toBe(false);

    await userEvent.click(screen.getByRole('tab', { name: 'Integrity' }));
    await userEvent.click(screen.getByRole('tab', { name: 'Events' }));
    expect(await screen.findByLabelText('Event type')).toHaveValue('CASE_CREATED');
    params = new URLSearchParams(window.location.search);
    expect(params.get('q')).toBe('agent-search');
    expect(params.get('event_type')).toBe('CASE_CREATED');
    expect(
      calls('get', '/api/audit/page?event_type=CASE_CREATED&page=1&page_size=50')
    ).toHaveLength(2);
    window.history.replaceState(null, '', '/');
  });
});
