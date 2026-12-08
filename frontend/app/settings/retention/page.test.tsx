import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import RetentionPage from '@/app/settings/retention/page';
import { ME, calls, renderAs } from '@/test/utils';

const preview = {
  dataset: 'canonical_transactions',
  cutoff: '2026-10-30T12:00:00+00:00',
  eligible_records: 7,
  batch_records: 7,
  more_eligible: false,
  preview_token: 'a'.repeat(64),
  archive_before_purge: true,
  retention_supported: true,
};

const routes = () => ({
  'GET /api/operations/retention': [
    {
      id: 'canonical-policy',
      dataset: 'canonical_transactions',
      retain_days: 30,
      archive_before_purge: true,
    },
  ],
  'GET /api/operations/retention/runs': { items: [], total: 0, pages: 1 },
  'GET /api/operations/retention/canonical_transactions/preview': preview,
  'POST /api/operations/retention/canonical_transactions/run': {
    run_id: 'run-1',
    eligible_records: 7,
    archived_records: 7,
    purged_records: 7,
    purge_confirmed: true,
  },
  'PUT /api/operations/retention/canonical_transactions': ({ data }: { data: unknown }) => data,
});

describe('Data retention purge review', () => {
  it('requires a typed confirmation and sends the exact preview token and cutoff', async () => {
    await renderAs(<RetentionPage />, ME('it'), routes());
    await userEvent.click(await screen.findByRole('button', { name: 'Preview' }));

    expect((await screen.findAllByText(/7 records are eligible/)).length).toBe(2);
    expect(
      screen.getByText(/archive will be written before records are removed/)
    ).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Purge expired records…' }));

    const confirm = screen.getByRole('button', { name: 'Archive and purge records' });
    expect(confirm).toBeDisabled();
    expect(calls('post', '/api/operations/retention/canonical_transactions/run')).toHaveLength(0);

    const phrase = screen.getByLabelText('Type PURGE to confirm retention purge');
    await userEvent.type(phrase, 'purge');
    expect(confirm).toBeDisabled();
    await userEvent.clear(phrase);
    await userEvent.type(phrase, 'PURGE');
    await userEvent.click(confirm);

    await waitFor(() =>
      expect(calls('post', '/api/operations/retention/canonical_transactions/run')).toHaveLength(1)
    );
    expect(calls('post', '/api/operations/retention/canonical_transactions/run')[0][1]).toEqual({
      confirm_purge: true,
      preview_token: preview.preview_token,
      preview_cutoff: preview.cutoff,
    });
    expect(
      await screen.findByText('Retention purge completed: 7 records removed.')
    ).toBeInTheDocument();
  });

  it('keeps preview available but never offers purge for append-only audit events', async () => {
    await renderAs(<RetentionPage />, ME('it'), {
      ...routes(),
      'GET /api/operations/retention': [
        {
          id: 'audit-policy',
          dataset: 'audit_events',
          retain_days: 365,
          archive_before_purge: false,
        },
      ],
      'GET /api/operations/retention/audit_events/preview': {
        ...preview,
        dataset: 'audit_events',
        retention_supported: false,
        archive_before_purge: false,
      },
    });
    await userEvent.click(await screen.findByRole('button', { name: 'Preview' }));

    expect(
      await screen.findByText(/Audit events are append-only and hash-chained/)
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Purge expired records…' })
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Archive eligible' })).not.toBeInTheDocument();
  });

  it('offers completed batch-run history as a separately configurable retention dataset', async () => {
    const configured = vi.fn(({ data }: { data: unknown }) => data);
    await renderAs(<RetentionPage />, ME('it'), {
      ...routes(),
      'PUT /api/operations/retention/batch_runs': configured,
    });

    await userEvent.selectOptions(
      await screen.findByLabelText('New retention dataset'),
      'batch_runs'
    );
    await userEvent.click(screen.getByRole('button', { name: 'Add retention policy' }));

    await waitFor(() => expect(configured).toHaveBeenCalledTimes(1));
    expect(configured.mock.calls[0][0]).toEqual({
      data: { retain_days: 365, archive_before_purge: true },
    });
  });

  it('lets IT add a policy from the page instead of requiring a direct API call', async () => {
    let savedPolicies: {
      id: string;
      dataset: string;
      retain_days: number;
      archive_before_purge: boolean;
    }[] = [];
    const createRoutes = {
      'GET /api/operations/retention': () => savedPolicies,
      'GET /api/operations/retention/runs': { items: [], total: 0, pages: 1 },
      'PUT /api/operations/retention/canonical_transactions': ({
        data,
      }: {
        data: { retain_days: number; archive_before_purge: boolean };
      }) => {
        savedPolicies = [{ id: 'canonical-policy', dataset: 'canonical_transactions', ...data }];
        return savedPolicies[0];
      },
    };
    await renderAs(<RetentionPage />, ME('it'), createRoutes);

    await userEvent.clear(await screen.findByLabelText('New retention days'));
    await userEvent.type(screen.getByLabelText('New retention days'), '90');
    await userEvent.click(screen.getByRole('button', { name: 'Add retention policy' }));

    await waitFor(() =>
      expect(calls('put', '/api/operations/retention/canonical_transactions')).toHaveLength(1)
    );
    expect(calls('put', '/api/operations/retention/canonical_transactions')[0][1]).toEqual({
      retain_days: 90,
      archive_before_purge: true,
    });
    expect(await screen.findByText('Retention policy saved.')).toBeInTheDocument();
  });

  it('lets IT change the archive-first policy for an existing dataset', async () => {
    await renderAs(<RetentionPage />, ME('it'), routes());

    await userEvent.selectOptions(
      await screen.findByLabelText('Canonical transactions archive before purge'),
      'false'
    );

    await waitFor(() =>
      expect(calls('put', '/api/operations/retention/canonical_transactions')).toHaveLength(1)
    );
    expect(calls('put', '/api/operations/retention/canonical_transactions')[0][1]).toEqual({
      retain_days: 30,
      archive_before_purge: false,
    });
  });
});
