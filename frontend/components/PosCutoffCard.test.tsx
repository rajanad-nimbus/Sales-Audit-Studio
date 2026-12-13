import { fireEvent, screen, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { PosCutoffCard } from './PosCutoffCard';
import { calls, ME, renderAs } from '@/test/utils';

const ROW = {
  store_id: '9753',
  cutoff_time: '06:00',
  cutoff_day: 'next' as const,
  cutoff_timezone: 'America/New_York',
  updated_by: 'admin@example.test',
  updated_at: '2026-12-08T10:00:00Z',
};

describe('stores whose POS does not send Day Close', () => {
  it('lists each store with the cutoff that ends its store day', async () => {
    await renderAs(<PosCutoffCard canManage={false} />, ME('it'), {
      'GET /api/ingest/pos-cutoffs': [ROW],
      'GET /api/stores': ['9753'],
    });
    expect(
      await screen.findByText('06:00, the day after the business date (America/New_York)')
    ).toBeInTheDocument();
    expect(
      screen.getByText(/Use a cutoff only when a store's POS cannot send Day Close/)
    ).toBeInTheDocument();
    expect(screen.queryByText(/A store day ends when the store's POS sends Day Close/)).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add store' })).toBeNull();
    expect(screen.getByText(/Only an IT Admin can change this list/)).toBeInTheDocument();
  });

  it('opens the add form for IT Admin in a pop-up', async () => {
    await renderAs(<PosCutoffCard canManage />, ME('it'), {
      'GET /api/ingest/pos-cutoffs': [],
      'GET /api/stores': ['9753'],
    });
    expect(screen.queryByLabelText('Cutoff time')).toBeNull();
    fireEvent.click(await screen.findByRole('button', { name: 'Add store' }));
    expect(
      screen.getByRole('dialog', { name: 'Add a store without POS Day Close' })
    ).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save POS cutoff' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('lets IT Admin edit and remove a store cutoff', async () => {
    await renderAs(<PosCutoffCard canManage />, ME('it'), {
      'GET /api/ingest/pos-cutoffs': [ROW],
      'GET /api/stores': ['9753'],
      'PUT /api/ingest/pos-cutoffs/9753': { ...ROW, cutoff_time: '05:30' },
      'DELETE /api/ingest/pos-cutoffs/9753': { store_id: '9753', removed: true },
    });
    fireEvent.click(await screen.findByRole('button', { name: 'Edit' }));
    expect(screen.getByRole('dialog', { name: 'POS cutoff for store 9753' })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Cutoff time'), { target: { value: '05:30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save POS cutoff' }));
    await waitFor(() => expect(calls('put', '/api/ingest/pos-cutoffs/9753')).toHaveLength(1));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(calls('put', '/api/ingest/pos-cutoffs/9753')[0][1]).toEqual({
      cutoff_time: '05:30',
      cutoff_day: 'next',
      cutoff_timezone: 'America/New_York',
    });

    fireEvent.click(screen.getByRole('button', { name: 'Remove the POS cutoff for store 9753' }));
    await waitFor(() => expect(calls('delete', '/api/ingest/pos-cutoffs/9753')).toHaveLength(1));
  });
});
