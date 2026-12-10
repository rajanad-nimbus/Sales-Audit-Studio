import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { OnlineStoreDayCutoffCard } from './OnlineStoreDayCutoffCard';
import { calls, ME, renderAs } from '@/test/utils';

const source = {
  source_system: 'Shopify',
  enabled: true,
  in_daily_batch: false,
  manual_sync: true,
  require_day_close: false,
  expected_delivery_count: null,
  delivery_mode: 'end-of-day' as const,
  poll_interval_minutes: 15,
  pulled: true,
  configured: true,
  last_received_at: null,
  quarantined: 0,
  sync_frequency: 'weekly' as const,
  sync_time: '09:00',
  sync_weekday: 1,
  sync_timezone: 'UTC',
  store_day_cutoff_time: null,
  store_day_cutoff_timezone: null,
  schedule: 'Every Monday at 09:00 UTC',
  last_scheduled_run_at: null,
  last_scheduled_status: null,
  last_scheduled_message: null,
  next_run_at: null,
};

describe('Shopify Store Day cutoff settings', () => {
  it('saves a daily cutoff independently from the Shopify weekly sync schedule', async () => {
    const onUpdated = vi.fn();
    await renderAs(
      <OnlineStoreDayCutoffCard source={source} canManage onUpdated={onUpdated} />,
      ME('it'),
      {
        'PUT /api/ingest/sources/Shopify': {
          ...source,
          store_day_cutoff_time: '02:00',
          store_day_cutoff_timezone: 'Asia/Kathmandu',
        },
      }
    );

    fireEvent.change(screen.getByLabelText('Store Day cutoff time'), {
      target: { value: '02:00' },
    });
    fireEvent.change(screen.getByLabelText(/Store Day cutoff time zone \(IANA\)/), {
      target: { value: 'Asia/Kathmandu' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Store Day cutoff' }));

    await waitFor(() => expect(calls('put', '/api/ingest/sources/Shopify')).toHaveLength(1));
    expect(calls('put', '/api/ingest/sources/Shopify')[0][1]).toEqual({
      store_day_cutoff_time: '02:00',
      store_day_cutoff_timezone: 'Asia/Kathmandu',
    });
    expect(onUpdated).toHaveBeenCalledWith(
      expect.objectContaining({
        sync_frequency: 'weekly',
        sync_time: '09:00',
        store_day_cutoff_time: '02:00',
      })
    );
  });

  it('lets IT configure an OMS cutoff without an OMS pull schedule', async () => {
    const oms = {
      ...source,
      source_system: 'OMS',
      sync_frequency: null,
      sync_time: null,
      sync_weekday: null,
      sync_timezone: null,
    };
    await renderAs(
      <OnlineStoreDayCutoffCard source={oms} canManage onUpdated={vi.fn()} />,
      ME('it'),
      {
        'PUT /api/ingest/sources/OMS': {
          ...oms,
          store_day_cutoff_time: '23:30',
          store_day_cutoff_timezone: 'America/New_York',
        },
      }
    );

    fireEvent.change(screen.getByLabelText('Store Day cutoff time'), {
      target: { value: '23:30' },
    });
    fireEvent.change(screen.getByLabelText(/Store Day cutoff time zone \(IANA\)/), {
      target: { value: 'America/New_York' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Store Day cutoff' }));

    await waitFor(() => expect(calls('put', '/api/ingest/sources/OMS')).toHaveLength(1));
    expect(calls('put', '/api/ingest/sources/OMS')[0][1]).toEqual({
      store_day_cutoff_time: '23:30',
      store_day_cutoff_timezone: 'America/New_York',
    });
  });
});
